"""Applique le résultat de l'enrichissement au blueprint rapide.

Règles :
- la DA mesurée sur le site affiché prime sur la palette extraite du CSS (elle est « collected ») ;
  sans mesure (site protégé par une vérification anti-robot), la palette rapide est conservée ;
- les publications Instagram/Facebook deviennent des actualités, en tête, avec leur image ;
- les visuels sélectionnés remplacent la galerie rapide ; les images des CDN sociaux, dont les URLs
  expirent, sont référencées par l'adresse de leur copie locale, servie par l'API (route /files/).
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path


from src.models.blueprint import AppBlueprint, AppSection, ContentItem, Provenance
from src.models.collected import CollectedBundle, CollectedSource
from src.models.enriched import EnrichmentResult, ImageCandidate, SocialPost
from src.utils.matching import tokens

EXPIRING = ("cdninstagram.com", "fbcdn.net", "fbsbx.com")
PHONE = re.compile(r"(?:\+33\s?|0)[1-9](?:[\s.-]?\d{2}){4}")


# ------------------------------------------------------------------ couleurs
from src.config import OUTPUT_DIR, PUBLIC_BASE_URL  # noqa: E402
from src.utils.colors import build_coherent_palette, contrast, distance, luminance  # noqa: E402
from src.utils.colors import vivid as _vivid  # noqa: E402


# ------------------------------------------------------------------ texte des publications
def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")  # 𝐅𝐞𝐬𝐭𝐚 → Festa
    lines = [re.sub(r"^[\W_]+(?=\w)", "", ln.strip()) for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def title_of(text: str, limit: int = 90) -> str:
    first = _plain(text).split("\n")[0] if text else ""
    first = re.sub(r"\s*\|\s*", " · ", first)
    first = "".join(ch for ch in first if unicodedata.category(ch)[0] != "S" or ch in "€$£%&+#@<>·")
    first = re.sub(r"\s{2,}", " ", first).strip(" ·")
    return first if len(first) <= limit else first[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-·") + "…"


def summary_of(text: str, limit: int = 220) -> str:
    lines = _plain(text).split("\n")
    rest = re.sub(r"\s+", " ", " ".join(lines[1:])).strip(" |-–:")
    return rest if len(rest) <= limit else rest[:limit].rsplit(" ", 1)[0] + "…"


def _similar(a: str, b: str) -> bool:
    ta, tb = tokens(a), tokens(b)
    return bool(ta and tb) and len(ta & tb) / min(len(ta), len(tb)) >= 0.8


# ------------------------------------------------------------------ images
def local_url(path: Path) -> str | None:
    """Adresse publique d'un fichier du dossier output/ (servi par la route /files/ de l'API)."""
    try:
        rel = path.resolve().relative_to(OUTPUT_DIR.resolve())
    except ValueError:
        return None
    return f"{PUBLIC_BASE_URL}/files/{rel.as_posix()}"


def image_ref(img: ImageCandidate, out_dir: Path) -> str:
    """URL publique stable ; pour les CDN sociaux, dont les URLs expirent, l'adresse de la copie locale."""
    if not any(h in img.url for h in EXPIRING) or not img.local_path:
        return img.url
    path = out_dir / img.local_path
    if not path.exists():
        return img.url
    return local_url(path) or img.url


def seed_images(bundle: CollectedBundle) -> list[ImageCandidate]:
    """Candidats visuels déjà connus après la passe rapide (site, OpenGraph, RSS, YouTube)."""
    out = [ImageCandidate(url=p.og_image, source="og", alt=p.title) for p in bundle.pages if p.og_image]
    out += [ImageCandidate(url=u, source="site") for u in bundle.images]
    out += [ImageCandidate(url=i.image_url, source="rss", alt=i.title) for i in bundle.rss_items if i.image_url]
    out += [ImageCandidate(url=v.image_url, source="youtube", alt=v.title) for v in bundle.youtube_videos if v.image_url]
    return out


# ------------------------------------------------------------------ fusion
def apply_enrichment(blueprint: AppBlueprint, bundle: CollectedBundle, result: EnrichmentResult) -> list[str]:
    """Modifie blueprint et bundle en place. Renvoie la liste lisible des changements."""
    out_dir = Path(result.out_dir or ".")
    changes: list[str] = []
    vi = blueprint.visual_identity
    d = result.design
    # La passe rapide n'avait-elle qu'une favicon / un monogramme alors que la page affichée montre le vrai logo ?
    weak_logo = not vi.logo_url or any(k in (vi.logo_url or "").lower() for k in ("ui-avatars", "favicon", ".ico"))
    real_logo = bool(result.logo_candidates) and weak_logo

    # 1. DA mesurée
    if d is not None:
        vivid = [c for c in d.colors if _vivid(c.hex)]
        # une couleur vue sur l'en-tête ou les boutons porte la marque ; vue seulement sur les titres ou
        # les liens, elle ne remplace pas la couleur du logo (ex. titres ambrés vs logo orange)
        strong_s = [c for c in vivid if c.role in ("header", "button") or c.weight >= 4]
        # La couleur du logo, retrouvée sur la page, porte la marque mieux qu'un bouton d'abonnement ou de sondage
        # (ex. Corse Matin : logo rouge repris sur la page, boutons jaune « S'abonner » et bleu d'un sondage).
        logo_vivid = [lc for lc in result.logo_colors if _vivid(lc)]
        logo_seen = next((c for c in vivid if c.weight >= 1.5
                          and any(distance(c.hex, lc) < 0.12 for lc in logo_vivid)), None)
        if logo_seen:
            strong_s = [logo_seen] + [c for c in strong_s if c is not logo_seen]
        # Une teinte pastel (illisible en fond de barre avec texte blanc) cède la place à une couleur lisible
        # au moins à moitié aussi présente. Ex. La Trattoria : bouton rose pâle #F8D8C9 vs bouton bordeaux #7A1C1C.
        if strong_s and contrast(strong_s[0].hex, "#FFFFFF") < 2:
            readable = next((c for c in strong_s[1:] if contrast(c.hex, "#FFFFFF") >= 3
                             and c.weight >= strong_s[0].weight / 2), None)
            if readable:
                strong_s.remove(readable)
                strong_s.insert(0, readable)
        strong = [c.hex for c in strong_s]
        before = vi.primary_color
        if strong:
            vi.primary_color = strong[0].upper()
            if vi.primary_color != before:
                changes.append(f"couleur principale mesurée sur le site : {before} → {vi.primary_color}")
        # accent : une 2e couleur forte mesurée l'emporte ; sinon on garde l'accent de la passe rapide s'il est
        # valable (vif et distinct) ; sinon on le cherche parmi les couleurs mesurées, du logo et du CSS
        strong_accent = next((c.upper() for c in strong[1:] if distance(c, vi.primary_color) > 0.3), None)
        current_ok = _vivid(vi.secondary_color) and distance(vi.secondary_color, vi.primary_color) > 0.3
        logo_accent = next((c.upper() for c in result.logo_colors if _vivid(c) and distance(c, vi.primary_color) > 0.3),
                           None) if real_logo else None
        promoted = before.upper() if vi.primary_color != before.upper() and _vivid(before) \
            and distance(before, vi.primary_color) > 0.3 else None
        # 2e couleur mesurée assez présente (titres, liens…) : vue sur la page, donc avant le CSS ou le logo
        # les titres portent davantage la marque que les liens (souvent ceux du pied de page)
        role_rank = {"header": 0, "button": 1, "heading": 2, "accent": 3, "link": 4}
        ranked = sorted((c for c in vivid if c.weight >= 2), key=lambda c: (role_rank.get(c.role, 5), -c.weight))
        measured_accent = next((c.hex.upper() for c in ranked
                                if distance(c.hex, vi.primary_color) > 0.3), None) if strong else None
        if strong_accent:
            vi.secondary_color = strong_accent
        elif measured_accent:
            vi.secondary_color = measured_accent
        elif promoted:  # la couleur de marque de la passe rapide (logo, thème) devient l'accent
            vi.secondary_color = promoted
        elif logo_accent:  # couleurs du vrai logo (ex. olive des montagnes du bandeau) plutôt que du CSS
            if logo_accent != vi.secondary_color:
                changes.append(f"accent repris du logo de l'en-tête : {vi.secondary_color} → {logo_accent}")
            vi.secondary_color = logo_accent
        elif not current_ok:
            pool = [c.hex for c in vivid] + [*result.logo_colors, before, *bundle.css_colors]
            vi.secondary_color = next((c.upper() for c in pool if _vivid(c) and distance(c, vi.primary_color) > 0.3),
                                      vi.secondary_color)
        if d.body_bg:
            vi.background_color = d.body_bg.upper()
            text = d.text_color if d.text_color and contrast(d.text_color, d.body_bg) >= 4.5 else (
                "#1A1A1A" if luminance(d.body_bg) > 0.4 else "#F5F5F5")
            vi.text_color = text.upper()
        vi.contrast_ratio_primary_on_bg = round(contrast(vi.primary_color, vi.background_color), 2)
        if d.heading_font:
            vi.font_suggestion = d.heading_font
        vi.heading_font_weight = d.heading_font_weight
        vi.body_font = d.body_font
        vi.button_bg = d.button_bg.upper() if d.button_bg else None
        vi.button_text = d.button_text.upper() if d.button_text else None
        vi.button_radius_px = d.button_radius_px
        vi.link_color = d.link_color.upper() if d.link_color else None
        if d.header_bg:
            vi.header_bg = d.header_bg.upper()
            vi.header_style = ("brand" if _vivid(d.header_bg) else "dark" if luminance(d.header_bg) < 0.25 else "light")
        if d.header_text:
            vi.header_text = d.header_text.upper()
        vi.header_font_weight = d.header_font_weight
        vi.screenshot_path = d.screenshot
        vi.provenance = Provenance(
            origin="collected", source_urls=[d.url], source_types=["website_rendered"],
            note="Couleurs, polices et forme des boutons mesurées sur la page d'accueil affichée dans un navigateur.")
    if real_logo:
        vi.logo_url = result.logo_candidates[0]
        changes.append("logo repris de l'en-tête du site (au lieu du favicon ou d'un monogramme)")
    elif weak_logo:
        social_avatar = next(
            (prof.avatar for prof in result.social if prof.avatar and prof.avatar.startswith(("http://", "https://"))),
            None,
        )
        if social_avatar:
            vi.logo_url = social_avatar
            changes.append("logo repris de la photo de profil Instagram/Facebook (commerce sans site web)")

    if d is None and result.logo_colors and (real_logo or not (_vivid(vi.secondary_color)
                                                               and distance(vi.secondary_color, vi.primary_color) > 0.3)):
        # pas de DA mesurée et accent inutilisable : on le cherche dans le logo
        accent = next((c.upper() for c in result.logo_colors if _vivid(c) and distance(c, vi.primary_color) > 0.3), None)
        if accent:
            changes.append(f"accent repris du logo : {vi.secondary_color} → {accent}")
            vi.secondary_color = accent
    if distance(vi.secondary_color, vi.primary_color) < 0.15:  # deux fois la même couleur : accent à revoir
        alt = next((c.upper() for c in bundle.css_colors if _vivid(c) and distance(c, vi.primary_color) > 0.25), None)
        if alt:
            vi.secondary_color = alt

    # Compléter / harmoniser la palette cohérente de 5 couleurs après enrichissement
    color_pool = (
        [c.hex for c in (d.colors if d else [])]
        + list(result.logo_colors)
        + list(bundle.css_colors)
    )
    ctx_blob = " ".join(filter(None, [
        blueprint.app_name, blueprint.tagline, blueprint.activity_summary, blueprint.suggested_sector or "",
    ]))
    pal = build_coherent_palette(
        color_pool,
        entity_type=blueprint.entity_type,
        context_text=ctx_blob,
        scraped_bg=(d.body_bg if d and d.body_bg else vi.background_color),
        scraped_text=(d.text_color if d and d.text_color else vi.text_color),
        primary_override=vi.primary_color,
        secondary_override=vi.secondary_color,
    )
    vi.accent_color = pal.accent
    vi.palette = pal.colors
    # rien de mesuré (ni site affiché, ni CSS, ni vrai logo) : les couleurs « reprises » ne sont que celles du
    # thème proposé par la passe rapide → la palette reste « proposée », pas « extraite »
    measured = bool(d and d.colors) or bool(bundle.css_colors) or (bool(result.logo_colors) and not weak_logo) or real_logo
    if vi.palette_strategy == "theme" and not measured:
        changes.append("aucune couleur mesurée : la palette reste une proposition (thème)")
    else:
        vi.palette_strategy = pal.strategy
        vi.palette_theme = pal.theme_label

    # 2. Visuels
    logos = set(result.logo_candidates)
    photos = [im for im in result.images if im.url not in logos]
    if photos:
        cover = next((im for im in photos if im.width >= 600 and 0.95 <= im.width / max(im.height, 1) <= 2.4), photos[0])
        vi.cover_image_url = image_ref(cover, out_dir)
        bundle.images = []
        for im in photos:
            ref = image_ref(im, out_dir)
            bundle.images.append(ref)
            if im.alt and len(im.alt.strip()) > 3:
                alt = im.alt
                if im.source == "og":  # texte = titre SEO de la page : « Contact randonnée Corse - A Muvrella »
                    alt = re.split(r"\s+[-|–]\s+", alt)[0]
                bundle.image_titles[ref] = title_of(alt, 80)
        changes.append(f"{len(photos)} visuels sélectionnés (logos, icônes et doublons écartés)")

    # 3. Réseaux sociaux : publications → actualités ; profils → À propos
    posts: list[SocialPost] = [p for prof in result.social for p in prof.posts if p.text.strip()]
    if posts:
        news = next((s for s in blueprint.sections if s.section_type == "articles"), None)
        if news is None:
            news = AppSection(id="actualites", title="Actualités", section_type="articles",
                              goodbarber_suggested_type="cms_articles",
                              rationale="Les dernières publications du client sur ses réseaux sociaux.",
                              provenance=Provenance(origin="collected", source_urls=[p.url for p in posts[:3]],
                                                    source_types=["social"]))
            pos = next((i for i, s in enumerate(blueprint.sections) if s.section_type not in ("home", "about")),
                       len(blueprint.sections))
            blueprint.sections.insert(pos, news)
        by_url = {im.url: im for im in result.images}
        added = []
        for p in sorted(posts, key=lambda p: (p.date is None, p.network != "instagram")):
            t = title_of(p.text)
            if not t or any(_similar(t, it.title) for it in added + news.items):
                continue  # même annonce publiée sur Instagram et Facebook
            img = by_url.get(p.image or "")
            added.append(ContentItem(
                title=t, summary=summary_of(p.text) or t, body=_plain(p.text),
                image_url=image_ref(img, out_dir) if img else None,
                date_iso=p.date.isoformat() if p.date else None, external_url=p.url, tags=[p.network],
                provenance=Provenance(origin="collected", source_urls=[p.url], source_types=["social"])))
        news.items = added + news.items
        changes.append(f"{len(added)} publications Instagram/Facebook ajoutées aux actualités")

    about = next((s for s in blueprint.sections if s.section_type == "about"), None)
    for prof in result.social:
        if prof.network in ("instagram", "facebook"):
            blueprint.social_links.setdefault(prof.network, prof.url)
        if about is not None and (prof.bio or prof.details):
            body = "\n".join(dict.fromkeys(filter(None, [prof.bio, *prof.details])))
            about.items.append(ContentItem(
                title=f"{prof.network.capitalize()} : {prof.followers or '?'} abonnés", body=body,
                external_url=prof.url,
                provenance=Provenance(origin="collected", source_urls=[prof.url], source_types=["social"])))
        if not blueprint.contact.get("phone"):
            phone = next((m.group(0) for line in prof.details if (m := PHONE.search(line))), None)
            if phone:
                blueprint.contact["phone"] = phone
                changes.append(f"téléphone repris de l'encadré Facebook : {phone}")

    # 4. Traçabilité (aussi dans la télémétrie du payload MCP)
    if result.website:
        blocked = any("anti-robot" in e for e in result.errors)
        bundle.sources.append(CollectedSource(
            url=result.website, category="website", label="page_affichee",
            title="Page d'accueil affichée dans un navigateur (DA mesurée)",
            status="ok" if d is not None else "failed",
            error="vérification anti-robot" if blocked else (None if d else "page non affichée"),
            items=len(d.colors) + (1 if d.screenshot else 0) if d else 0))
    for prof in result.social:
        bundle.sources.append(CollectedSource(
            url=prof.url, category="social", label=prof.network, title=prof.name,
            status="ok" if (prof.posts or prof.bio) else "failed", error=prof.error,
            items=len(prof.posts) + (1 if prof.bio else 0)))
    m = blueprint.metrics
    for k, v in result.timings.items():
        m.duration_by_step_sec[f"4_enrich_{k}"] = v
    if result.design:
        m.sources_succeeded.append(f"{result.design.url} (page affichée)")
    for prof in result.social:
        (m.sources_failed if prof.error and not prof.posts else m.sources_succeeded).append(prof.url)
    for err in result.errors:
        if "anti-robot" in err:
            m.recommended_human_questions.append(
                "Le site bloque les navigateurs automatisés : vérifier les couleurs et fournir une capture si besoin.")
    blueprint.enrichment = "done"
    blueprint.recount_provenance()
    return changes
