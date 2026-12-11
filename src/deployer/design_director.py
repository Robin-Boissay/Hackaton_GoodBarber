"""Directeur artistique : transforme le JSON collecté en plan de conception d'application.

1. Gemini lit le payload (activité, contenus, couleurs trouvées) et propose un plan structuré
   (sortie JSON contrainte par schéma Pydantic) : nom, accroche, palette, polices, rubriques,
   icônes, gabarits, textes de présentation et justification des choix.
2. Une couche déterministe valide le plan (hex, longueurs, rubriques réellement alimentées)
   et dérive des jetons de couleur conformes WCAG AA (contraste ≥ 4.5:1 pour le texte).
Sans clé Gemini (ou en cas d'échec), un plan de repli déterministe est produit.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- schéma du plan
Register = Literal["neutral", "editorial", "elegant", "warm", "handcrafted", "playful", "tech", "natural", "institutional", "expressive"]
SectionKey = Literal["articles", "events", "places", "photos", "videos", "products"]
ListStyle = Literal["visual", "editorial", "compact"]


class Palette(BaseModel):
    primary: str = Field(description="Couleur de marque principale #RRGGBB (header, aplats).")
    accent: str = Field(description="Couleur d'accent #RRGGBB (boutons, liens, onglet actif), distincte de primary.")
    background: str = Field(description="Fond de l'app #RRGGBB, très clair et légèrement teinté (jamais blanc pur ni gris terne).")
    surface: str = Field(description="Fond des cartes #RRGGBB, généralement #FFFFFF.")
    text: str = Field(description="Texte principal #RRGGBB, quasi noir teinté de la marque.")
    text_muted: str = Field(description="Texte secondaire #RRGGBB.")
    header_bg: str | None = Field(default=None, description="Fond du header #RRGGBB si différent de primary (ex. header jaune du site), sinon null.")
    header_fg: str | None = Field(default=None, description="Texte du header #RRGGBB, sinon null.")


class Fonts(BaseModel):
    title: str = Field(description="Famille Google Fonts pour les titres (ex. Playfair Display, Montserrat, DM Serif Display).")
    title_weight: int = Field(description="Graisse des titres : 600, 700 ou 800.")
    body: str = Field(description="Famille Google Fonts lisible pour le texte (ex. Inter, Open Sans, Lato, Source Sans 3).")
    header_weight: int | None = Field(default=None, description="Graisse du titre du header (ex. 700 pour du gras), sinon null.")


class SectionPlan(BaseModel):
    key: SectionKey
    title: str = Field(description="Nom de la page ET libellé de son onglet, en français, 4 à 18 caractères, adapté au métier (ex. 'Nos actus', 'Nous trouver').")
    menu_label: str = Field(description="Libellé court de l'onglet, 12 caractères max.")
    icon: str = Field(description="Mot-clé ANGLAIS d'icône (ex. newspaper, calendar, map, photo, restaurant).")
    list_style: ListStyle
    show_on_home: bool
    home_title: str = Field(description="Titre du bloc sur l'accueil, 28 caractères max.")


class DesignPlan(BaseModel):
    app_name: str = Field(description="Nom affiché, 30 caractères max, celui de l'organisation.")
    tagline: str = Field(description="Accroche courte et concrète, 70 caractères max, sans emoji.")
    style_register: Register
    rationale_identity: str = Field(description="1 à 2 phrases : pourquoi cette palette et ces polices pour cette activité/ce public.")
    rationale_structure: str = Field(description="1 à 2 phrases : pourquoi ces rubriques et cet ordre.")
    audiences: list[str] = Field(description="2 à 4 publics cibles.")
    palette: Palette
    fonts: Fonts
    menu_style: Literal["light", "brand"] = Field(description="light : barre d'onglets claire ; brand : barre couleur primary.")
    button_shape: Literal["Square", "Rounded", "Round"]
    home_intro_title: str = Field(description="Titre du bloc d'introduction de l'accueil, 40 caractères max.")
    home_intro_text: str = Field(description="2 phrases d'accueil, 260 caractères max, uniquement à partir des faits fournis.")
    about_title: str = Field(description="Nom de la page de présentation (aussi libellé d'onglet), 18 caractères max (ex. 'À propos', 'Notre maison').")
    about_html: str = Field(description="Présentation 2 à 3 paragraphes HTML (<p>, <strong>), sans inventer de faits absents des données.")
    practical_info_html: str = Field(description="Infos pratiques HTML (<p>, <ul><li>) : adresse, téléphone, horaires, services, UNIQUEMENT ceux présents dans les données ; chaîne vide si aucun.")
    sections: list[SectionPlan]
    ui_preset: Literal["modern_cards", "classic"] = Field(
        default="modern_cards",
        description="modern_cards : cartes blanches flottantes arrondies, ombre légère, marges ; classic : listes pleine largeur.")
    corner_radius: int = Field(default=16, description="Arrondi des cartes et vignettes en px, entre 0 et 28 (12-20 = moderne).")


# --------------------------------------------------------------------------- couleurs
_HEX = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def norm_hex(value: Any, default: str) -> str:
    if isinstance(value, str):
        m = _HEX.match(value.strip())
        if m:
            h = m.group(1)
            if len(h) == 3:
                h = "".join(c * 2 for c in h)
            return "#" + h.upper()
    return default


def _rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02X}" for c in rgb)


def luminance(h: str) -> float:
    def ch(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb(h)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def mix(a: str, b: str, t: float) -> str:
    ra, rb = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * t for x, y in zip(ra, rb)))  # type: ignore[arg-type]


def readable_on(bg: str, preferred: str | None = None, minimum: float = 4.5,
                alternatives: list[str | None] | None = None) -> str:
    """Couleur de texte lisible sur ``bg`` : ``preferred`` si lisible, sinon la 1re couleur de marque lisible parmi
    ``alternatives`` (ex. texte de la charte), sinon ``preferred`` assombrie/éclaircie, sinon blanc/noir."""
    if preferred and contrast(preferred, bg) >= minimum:
        return preferred
    for alt in alternatives or []:
        if alt and _HEX.match(alt) and contrast(norm_hex(alt, "#000000"), bg) >= minimum:
            return norm_hex(alt, "#000000")
    if preferred and contrast(preferred, bg) > 1.6:  # une teinte proche du fond (blanc sur blanc) ne se « corrige » pas
        target = "#000000" if luminance(bg) > 0.4 else "#FFFFFF"
        for step in range(1, 11):
            cand = mix(preferred, target, step / 10)
            if contrast(cand, bg) >= minimum:
                return cand
    return "#FFFFFF" if contrast("#FFFFFF", bg) >= contrast("#111111", bg) else "#111111"


def build_tokens(p: Palette, menu_style: str) -> dict[str, str]:
    """Jetons de design dérivés et corrigés pour le contraste."""
    primary = norm_hex(p.primary, "#1F2937")
    accent = norm_hex(p.accent, "#C2410C")
    background = norm_hex(p.background, "#F7F6F3")
    surface = norm_hex(p.surface, "#FFFFFF")
    if luminance(background) < 0.75:  # l'app reste claire et lisible
        background = mix(background, "#FFFFFF", 0.85)
    if luminance(surface) < 0.85:
        surface = "#FFFFFF"
    text = readable_on(surface, norm_hex(p.text, "#111827"), 7.0)
    text_muted = readable_on(surface, norm_hex(p.text_muted, "#4B5563"), 4.5)
    accent_text = readable_on(surface, accent, 4.5)  # accent utilisé comme texte (liens)
    t = {
        "primary": primary,
        "on_primary": readable_on(primary, "#FFFFFF"),
        "accent": accent,
        "on_accent": readable_on(accent, "#FFFFFF", 3.0),  # texte de bouton (gros caractères)
        "accent_text": accent_text,
        "background": background,
        "surface": surface,
        "text": text,
        "text_muted": text_muted,
        "title": readable_on(surface, primary, 4.5),
        "border": mix(surface, text, 0.12),
        "header_bg": norm_hex(p.header_bg, primary),
        "header_fg": readable_on(norm_hex(p.header_bg, primary), norm_hex(p.header_fg, "#FFFFFF"),
                                 alternatives=[p.text, primary, "#111111", "#FFFFFF"]),
    }
    if menu_style == "brand":
        t["menu_bg"] = primary
        t["menu_active"] = readable_on(primary, accent, 3.0) if contrast(accent, primary) >= 3 else t["on_primary"]
        t["menu_inactive"] = mix(t["on_primary"], primary, 0.35)
    else:
        t["menu_bg"] = surface
        t["menu_active"] = readable_on(surface, primary, 3.0)
        t["menu_inactive"] = mix(text_muted, surface, 0.2)
    return t


# --------------------------------------------------------------------------- payload -> résumé
def _strip_media(obj: Any) -> Any:
    if isinstance(obj, str):
        if obj.startswith("data:"):
            return "<image intégrée>"
        return obj if len(obj) < 700 else obj[:700] + "…"
    if isinstance(obj, list):
        return [_strip_media(x) for x in obj[:12]]
    if isinstance(obj, dict):
        return {k: _strip_media(v) for k, v in obj.items() if k != "telemetry" and not k.startswith("_")}
    return obj


def available_sections(payload: dict[str, Any]) -> list[str]:
    c = payload.get("contents", {}) or {}
    def usable(k: str) -> list[Any]:
        items = c.get(k) or []
        if k == "places":  # un lieu sans coordonnées n'est pas publiable : pas de page carte vide
            items = [x for x in items if isinstance(x, dict) and x.get("latitude") is not None and x.get("longitude") is not None]
        return items
    return [k for k in ("products", "articles", "events", "places", "photos", "videos") if usable(k)]


_PROMPT = """Tu es directeur artistique et UX senior chez un éditeur d'applications mobiles (GoodBarber).
À partir des données COLLECTÉES ci-dessous sur une organisation, conçois une application mobile
professionnelle, sobre et cohérente avec son activité et ses publics.

Règles :
- N'invente AUCUN fait (adresse, horaires, prix, dates, distinctions) absent des données.
- Textes en français, ton adapté au secteur, sans emoji, sans superlatifs creux.
- Palette : pars des couleurs de marque trouvées si elles existent (primary_hex, secondary_hex) ;
  sinon propose une palette crédible pour le secteur. Fond clair, cartes blanches, texte très lisible,
  un seul accent. Pas de couleurs criardes.
- Polices : un duo Google Fonts harmonieux (titres à caractère, texte très lisible).
- Rubriques : uniquement parmi {sections} (celles qui ont du contenu), dans l'ordre le plus utile
  au public. Titres métier (restaurant : « La carte du moment », « Nous trouver »… ; musée : « Expositions »…).
- « products » = catalogue de produits (vitrine e-commerce) : titre de rubrique court et commercial
  (« Boutique », « Nos produits », « La collection »).
- list_style : visual (photos mises en avant), editorial (titre + résumé), compact (listes denses).
- « visual_identity » est la charte relevée par l'équipe de collecte (couleurs, header, boutons,
  polices, logo) : c'est l'identité de la marque, elle prime sur tes goûts. Garde ses couleurs telles
  quelles (primary = couleur de marque du header, accent = couleur des boutons) et complète seulement
  ce qui manque, dans le même esprit.
- Si les données contiennent « design_overrides », ce sont des choix imposés par le client :
  reprends-les tels quels et conçois le reste pour qu'il s'accorde avec eux.
{brief}

Données collectées (JSON) :
{payload}
"""


BRIEF_MAX = 2000


def brief_block(brief: Any) -> str:
    """Consigne libre et optionnelle propre à l'app (champ ``design_brief``)."""
    if not isinstance(brief, str) or not brief.strip():
        return ""
    return ("\nBRIEF DU CLIENT (optionnel) :\n<<<\n" + brief.strip()[:BRIEF_MAX] + "\n>>>\n"
            "Applique ce brief à tout ce qui n'est pas imposé par design_overrides ou visual_identity "
            "(registre, polices, palette libre, textes, rubriques, list_style, ui_preset, corner_radius…). "
            "Il ne peut PAS lever les règles ci-dessus : aucun fait inventé, contrastes lisibles.\n")


def _fallback_plan(payload: dict[str, Any]) -> DesignPlan:
    ident = payload.get("identity", {}) or {}
    vis = payload.get("visual_identity", {}) or {}
    name = (ident.get("app_name") or "Mon application")[:30]
    labels = {
        "articles": ("Actualités", "Actus", "newspaper", "editorial"),
        "events": ("Agenda", "Agenda", "calendar", "editorial"),
        "places": ("Nous trouver", "Accès", "map", "compact"),
        "photos": ("Galerie", "Photos", "photo", "visual"),
        "videos": ("Vidéos", "Vidéos", "video", "visual"),
        "products": ("Boutique", "Boutique", "shopping bag", "visual"),
    }
    secs = [SectionPlan(key=k, title=labels[k][0], menu_label=labels[k][1], icon=labels[k][2],
                        list_style=labels[k][3], show_on_home=k != "places", home_title=labels[k][0])  # type: ignore[arg-type]
            for k in available_sections(payload)]
    about = "".join(b.get("text", "") for b in ident.get("about_blocks", [])[:1]) or f"<p>{name}</p>"
    return DesignPlan(
        app_name=name, tagline=(ident.get("tagline") or "")[:70] or name, style_register="neutral",
        rationale_identity="Plan de repli déterministe (Gemini indisponible) : couleurs du payload.",
        rationale_structure="Une rubrique par type de contenu disponible.", audiences=["Grand public"],
        palette=Palette(primary=vis.get("primary_hex") or "#1F2937", accent=vis.get("secondary_hex") or "#C2410C",
                        background=vis.get("background_hex") or "#F7F6F3", surface=vis.get("surface_hex") or "#FFFFFF",
                        text=vis.get("text_primary_hex") or "#111827", text_muted=vis.get("text_secondary_hex") or "#4B5563"),
        fonts=Fonts(title=(vis.get("fonts") or {}).get("title") or vis.get("font_title") or "Montserrat", title_weight=700,
                    body=(vis.get("fonts") or {}).get("body") or vis.get("font_body") or "Open Sans"),
        menu_style="light", button_shape="Rounded", home_intro_title=name, home_intro_text=ident.get("tagline", "") or name,
        about_title="À propos", about_html=about, practical_info_html="", sections=secs,
    )


def _sanitize(plan: DesignPlan, payload: dict[str, Any]) -> DesignPlan:
    avail = available_sections(payload)
    seen: set[str] = set()
    secs = []
    for s in plan.sections:
        if s.key in avail and s.key not in seen:
            seen.add(s.key)
            s.title = s.title.strip()[:20] or s.key
            s.menu_label = s.menu_label.strip()[:14] or s.title[:14]
            s.home_title = s.home_title.strip()[:40] or s.title
            secs.append(s)
    for k in avail:  # rubrique oubliée par le LLM mais alimentée
        if k not in seen:
            secs.extend(s for s in _fallback_plan(payload).sections if s.key == k)
    plan.sections = secs
    plan.app_name = (plan.app_name or payload.get("identity", {}).get("app_name", "App")).strip()[:30]
    plan.tagline = plan.tagline.strip()[:120]
    plan.home_intro_title = plan.home_intro_title.strip()[:60] or plan.app_name
    plan.about_title = plan.about_title.strip()[:20] or "À propos"
    return plan


def make_plan(payload: dict[str, Any]) -> tuple[DesignPlan, dict[str, Any]]:
    """Retourne (plan, usage) ; usage contient modèle, tokens, durée, coût estimé et mode."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash").strip()
    usage: dict[str, Any] = {"model": model, "mode": "fallback", "prompt_tokens": 0, "completion_tokens": 0}
    if not key:
        usage["error"] = "GEMINI_API_KEY absente"
        return _sanitize(_fallback_plan(payload), payload), usage

    from google import genai
    from google.genai import types

    data = {k: v for k, v in payload.items() if k != "design_brief"}
    prompt = (_PROMPT.replace("{sections}", json.dumps(available_sections(payload)))
              .replace("{brief}", brief_block(payload.get("design_brief")))
              .replace("{payload}", json.dumps(_strip_media(data), ensure_ascii=False, indent=1)))
    timeout_ms = int(float(os.getenv("GEMINI_TIMEOUT_S", "90")) * 1000)
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=timeout_ms))
    t0 = time.perf_counter()
    fallback = os.getenv("GEMINI_FALLBACK_MODEL", "").strip()
    # 3 essais sur le modèle principal (surcharge 503 / 429 souvent passagère), puis le modèle de secours éventuel
    attempts = [model, model, model] + ([fallback] if fallback and fallback != model else [])
    for i, attempt_model in enumerate(attempts):
        if i and attempt_model == model:
            time.sleep(5 * i)
        try:
            resp = client.models.generate_content(
                model=attempt_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=DesignPlan,
                    temperature=0.5,
                ),
            )
            plan = resp.parsed if isinstance(resp.parsed, DesignPlan) else DesignPlan.model_validate_json(resp.text)
            um = resp.usage_metadata
            usage.update({
                "model": attempt_model, "mode": "gemini",
                "prompt_tokens": getattr(um, "prompt_token_count", 0) or 0,
                "completion_tokens": (getattr(um, "candidates_token_count", 0) or 0) + (getattr(um, "thoughts_token_count", 0) or 0),
                "seconds": round(time.perf_counter() - t0, 2),
            })
            usage["estimated_cost_usd"] = estimate_cost(usage["prompt_tokens"], usage["completion_tokens"])
            return _sanitize(plan, payload), usage
        except Exception as exc:  # modèle indisponible, quota, JSON invalide…
            usage["error"] = f"{attempt_model}: {exc}"[:300]
            print(f"  ⚠ Gemini ({attempt_model}) : {str(exc)[:160]}")
    return _sanitize(_fallback_plan(payload), payload), usage


def estimate_cost(prompt_tokens: int, completion_tokens: int) -> float:
    """Estimation : tarifs par million de tokens configurables (défaut : ordre de grandeur Gemini Flash)."""
    p_in = float(os.getenv("GEMINI_PRICE_IN_PER_M", "0.30"))
    p_out = float(os.getenv("GEMINI_PRICE_OUT_PER_M", "2.50"))
    return round(prompt_tokens / 1e6 * p_in + completion_tokens / 1e6 * p_out, 5)


# --------------------------------------------------------------------------- surcharges du JSON
APP_TEMPLATES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_templates.json")


def load_app_templates() -> dict[str, Any]:
    try:
        with open(APP_TEMPLATES_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"templates": {}}


def choose_app_template(payload: dict[str, Any]) -> tuple[str | None, str]:
    """(nom du template, raison). Ordre : choix explicite du JSON > produits présents > secteur détecté
    par la collecte (table ``sector_templates`` de app_templates.json) > template par défaut."""
    cat = load_app_templates()
    explicit = payload.get("app_template") or (payload.get("design_overrides") or {}).get("app_template")
    if explicit:
        return explicit, "imposé par le JSON (app_template)"
    by_sector = cat.get("sector_templates") or {}
    if (payload.get("contents") or {}).get("products") and by_sector.get("ecommerce"):
        return by_sector["ecommerce"], "produits présents dans le JSON"
    ident = payload.get("identity") or {}
    sector = str(ident.get("sector") or payload.get("suggested_sector") or "").strip().lower()
    if sector in by_sector:
        return by_sector[sector], f"secteur détecté par la collecte : {sector}"
    return cat.get("default"), "template par défaut" + (f" (secteur « {sector} » sans template dédié)" if sector else "")


def app_template(payload: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Template d'application retenu pour ce JSON (voir ``choose_app_template``)."""
    name, _ = choose_app_template(payload)
    return name, (load_app_templates().get("templates") or {}).get(name or "", {})


def _with_template(layout: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Ajoute les gabarits du template d'app ; ceux imposés par design_overrides.sections restent prioritaires."""
    name, tpl = app_template(payload)
    if not tpl:
        return layout
    merged: dict[str, dict[str, Any]] = {}
    for key, vals in (tpl.get("sections") or {}).items():
        merged[key] = {k: v for k, v in vals.items() if v}
    # valeurs venues du seul template (pas du JSON) : de simples préférences, que les règles du builder
    # peuvent écarter (carte toujours visible, pas de grande zone d'image pour des contenus sans image)
    layout["template_only"] = {k: sorted(set(v) - set((layout.get("templates") or {}).get(k) or {}))
                               for k, v in merged.items()}
    for key, vals in (layout.get("templates") or {}).items():
        merged.setdefault(key, {}).update(vals)
    layout["templates"] = merged
    layout["app_template"] = name
    if tpl.get("home_order"):
        layout["home_order"] = list(tpl["home_order"])
    return layout


def apply_overrides(plan: DesignPlan, payload: dict[str, Any]) -> tuple[DesignPlan, dict[str, Any]]:
    """Applique ``payload["design_overrides"]`` (prioritaire sur Gemini).

    Retourne (plan, layout) où ``layout`` contient les réglages de mise en page purement GoodBarber
    (menu_type, header_layout, gabarits par rubrique) appliqués par le builder.
    """
    ov = dict(payload.get("design_overrides") or {})
    _, tpl = app_template(payload)
    if tpl.get("sections_order") and not ov.get("sections_order"):  # ordre du menu fixé par le template d'app
        ov["sections_order"] = tpl["sections_order"]
    if not any(v is not None for k, v in ov.items() if not k.startswith("_")):
        return plan, _with_template({"ui_preset": plan.ui_preset, "corner_radius": max(0, min(28, plan.corner_radius))}, payload)
    data = plan.model_dump()
    for k in ("app_name", "tagline", "style_register", "menu_style", "button_shape", "home_intro_title",
              "home_intro_text", "about_title"):
        if ov.get(k):
            data[k] = ov[k]
    for group in ("palette", "fonts"):
        if isinstance(ov.get(group), dict):
            data[group].update({k: v for k, v in ov[group].items() if v not in (None, "")})
    sec_ov = ov.get("sections") or {}
    for s in data["sections"]:
        for k in ("title", "menu_label", "icon", "list_style", "show_on_home", "home_title"):
            if (sec_ov.get(s["key"]) or {}).get(k) is not None:  # null = choix automatique
                s[k] = sec_ov[s["key"]][k]
    order = ov.get("sections_order")
    if isinstance(order, list):
        rank = {k: i for i, k in enumerate(order)}
        data["sections"].sort(key=lambda s: rank.get(s["key"], len(rank)))
    plan = _sanitize(DesignPlan.model_validate(data), payload)
    layout = {
        "menu_type": ov.get("menu_type"),
        "header_layout": ov.get("header_layout"),
        "ui_preset": ov.get("ui_preset") or plan.ui_preset,            # JSON > Gemini (brief)
        "corner_radius": ov.get("corner_radius") if ov.get("corner_radius") is not None
        else max(0, min(28, plan.corner_radius)),
        "templates": {k: {t: v[t] for t in ("list_template", "item_template", "home_template", "page_template") if v.get(t)}
                      for k, v in sec_ov.items() if isinstance(v, dict)},
    }
    return plan, _with_template(layout, payload)
