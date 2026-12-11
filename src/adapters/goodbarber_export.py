"""Adaptateur convertissant notre AppBlueprint + CollectedBundle vers le contrat exact du binôme GoodBarber."""

from __future__ import annotations

import html
import re
import unicodedata
from pathlib import PurePosixPath
from urllib.parse import unquote, urlparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from src.models.blueprint import AppBlueprint, ContentItem
from src.models.collected import CollectedBundle
from src.utils.colors import build_coherent_palette, contrast, luminance, normalize_hex
from src.models.goodbarber_payload import (
    GoodBarberProduct,
    AboutBlock,
    ContentBlock,
    DesignOverrides,
    GoodBarberArticle,
    GoodBarberContact,
    GoodBarberContents,
    GoodBarberEvent,
    GoodBarberIdentity,
    GoodBarberPayload,
    GoodBarberPhoto,
    GoodBarberPlace,
    GoodBarberTelemetry,
    GoodBarberVisualIdentity,
    LLMUsageTelemetry,
    PhotoBlock,
    ProvenanceTag,
    SCHEMA_VERSION,
    SectionDesignOverride,
    SectionOverrideKey,
    SectorType,
    SocialLink,
    SourceConsulted,
    TextBlock,
    VisualButtons,
    VisualFonts,
    VisualHeader,
)


def _slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))  # « Randonnées » → « randonnees »
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", value.lower()).strip("_")
    return slug[:32] or "projet"


def _to_html_paragraphs(text: str) -> str:
    parts = [p.strip() for p in text.split("\n") if p.strip()]
    if not parts:
        return "<p></p>"
    return "".join(f"<p>{html.escape(p)}</p>" for p in parts)


def _map_provenance(origin: str) -> ProvenanceTag:
    return "collected" if origin == "collected" else "ai_generated"


PARIS = ZoneInfo("Europe/Paris")


def _normalize_iso_date(raw: str | None) -> str:
    """Date ISO 8601 avec fuseau horaire (exigé par le contrat : « 2026-12-10T10:00:00+01:00 »)."""
    dt = None
    if raw:
        raw = raw.strip()
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))  # ISO, avec ou sans heure
        except ValueError:
            try:
                dt = parsedate_to_datetime(raw)  # format RFC 2822 (pubDate RSS)
            except Exception:
                dt = None
    dt = dt or datetime.now(PARIS)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=PARIS)
    return dt.isoformat(timespec="seconds")


NAF_SECTOR: list[tuple[tuple[str, ...], SectorType]] = [
    (("56",), "restaurant"),
    (("47", "45", "46"), "ecommerce"),
    (("55", "79", "50.10", "50.30", "51.10", "49.39", "93.19", "93.21", "93.29", "91"), "collectivite_tourisme"),
    (("58", "59", "60", "63.1", "63.9"), "media"),
    (("94",), "association"),
    (("84",), "collectivite_tourisme"),
]
TOURISM_WORDS = ("randonn", "excursion", "visite guid", "séjour", "hôtel", "hotel", "camping", "gîte", "ferry",
                 "croisière", "plongée", "canyoning", "kayak", "musée", "patrimoine")


def _title_from_url(url: str) -> str | None:
    """Titre lisible depuis le nom de fichier (« batiment-guelfucci.jpg » → « Batiment guelfucci »)."""
    if url.startswith("data:"):
        return None
    stem = PurePosixPath(unquote(urlparse(url).path)).stem
    stem = re.sub(r"[-_]+", " ", re.sub(r"[-_]?\d+x\d+$", "", stem)).strip()
    words = [w for w in stem.split() if not re.fullmatch(r"[0-9a-f]{6,}|\d+|img|image|photo|dsc|img\d+", w.lower())]
    if len(" ".join(words)) < 4:
        return None
    text = " ".join(words)
    return text[:1].upper() + text[1:]


VALID_GB_SECTORS: tuple[SectorType, ...] = (
    "collectivite_tourisme",
    "restaurant",
    "ecommerce",
    "association",
    "media",
    "other_content",
)


def _is_online_shop(bundle: CollectedBundle) -> bool:
    """Vraie boutique en ligne : plateforme e-commerce reconnue + catalogue réel (src/collectors/shop.py)."""
    n = len(bundle.products)
    if not bundle.shop_platform:
        return False
    return n >= (6 if bundle.shop_platform == "generic_shop" else 3)


def _infer_goodbarber_sector(blueprint: AppBlueprint, bundle: CollectedBundle) -> SectorType:
    # -1. Un catalogue produits publié par une plateforme e-commerce est le signal le plus fiable
    if _is_online_shop(bundle):
        return "ecommerce"
    # 0. Si le vérificateur Gemini a validé explicitement un secteur, on lui fait confiance en priorité
    if (
        blueprint.verification
        and blueprint.verification.ran
        and blueprint.suggested_sector in VALID_GB_SECTORS
    ):
        return blueprint.suggested_sector  # type: ignore[return-value]
    # 1. code NAF de la fiche SIRENE (très fiable pour les entreprises françaises)
    for rec in bundle.open_data:
        naf = str(rec.structured_data.get("activite_principale") or "") if rec.category == "open_data_sirene" else ""
        for prefixes, sector in NAF_SECTOR:
            if naf.startswith(prefixes):
                return sector
    # 2. Secteur proposé par le collecteur Gemini
    if blueprint.suggested_sector in VALID_GB_SECTORS:
        return blueprint.suggested_sector  # type: ignore[return-value]
    sector = _infer_sector_from_words(blueprint, bundle)
    if sector == "other_content":
        blob = " ".join([blueprint.activity_summary, blueprint.tagline, *(p.meta_description for p in bundle.pages[:3])]).lower()
        if any(w in blob for w in TOURISM_WORDS):
            return "collectivite_tourisme"
    return sector


def _infer_sector_from_words(blueprint: AppBlueprint, bundle: CollectedBundle) -> SectorType:
    blob = " ".join(
        [
            blueprint.app_name,
            blueprint.activity_summary,
            blueprint.tagline,
            *(r.summary for r in bundle.open_data),
        ]
    ).lower()

    if blueprint.entity_type == "collectivite" or any(
        k in blob for k in ("mairie", "commune", "ville de", "collectivité", "office de tourisme", "tourisme")
    ):
        return "collectivite_tourisme"
    if any(k in blob for k in ("restaurant", "bistrot", "pizzeria", "café", "bar ", "gastronomie", "cuisine", "table")):
        return "restaurant"
    if any(k in blob for k in ("boutique", "e-commerce", "ecommerce", "magasin", "shop", "brasserie", "vente en ligne", "produits")):
        return "ecommerce"
    if blueprint.entity_type == "association" or any(k in blob for k in ("association", "festival", "club", "fondation")):
        return "association"
    if any(k in blob for k in ("journal", "média", "radio", "presse", "magazine", "podcast", "blog")):
        return "media"
    return "other_content"


def _item_to_blocks(item: ContentItem) -> list[ContentBlock]:
    blocks: list[ContentBlock] = []
    if item.image_url:
        blocks.append(
            PhotoBlock(
                image=item.image_url,
                caption=item.title[:120],
                is_thumbnail=True,
            )
        )
    blocks.append(TextBlock(text=_to_html_paragraphs(item.body)))
    return blocks


def _visual_source_label(blueprint: AppBlueprint, bundle: CollectedBundle, logo_url: str | None) -> str:
    """Description lisible de la provenance du logo et des couleurs (champ visual_identity.source v1.1.0)."""
    lu = (logo_url or "").lower()
    if any(h in lu for h in ("fbcdn.net", "facebook.com", "fbsbx.com")):
        logo_part = "logo : page Facebook"
    elif any(h in lu for h in ("cdninstagram.com", "instagram.com")):
        logo_part = "logo : page Instagram"
    elif "ui-avatars.com" in lu:
        logo_part = "logo : monogramme généré"
    elif logo_url and bundle.primary_website:
        logo_part = "logo : site officiel"
    elif logo_url:
        logo_part = "logo : fourni"
    else:
        logo_part = "logo : absent"

    bvi = blueprint.visual_identity
    source_types = set(bvi.provenance.source_types)
    if "website_rendered" in source_types:
        color_part = "couleurs : mesurées sur le site affiché"
    elif bvi.palette_strategy == "collected":
        color_part = "couleurs : extraites du site web"
    elif bvi.palette_strategy == "completed":
        color_part = "couleurs : extraites et complétées (5 couleurs)"
    elif not bundle.primary_website:
        color_part = "couleurs : proposées (pas de site web)"
    else:
        color_part = "couleurs : proposées (thème)"
    return f"{logo_part} ; {color_part}"


def _readable_titles(articles: list[GoodBarberArticle], places: list[GoodBarberPlace], photos: list[GoodBarberPhoto],
                     app_name: str, warnings: list[str] | None) -> list[GoodBarberArticle]:
    """Mêmes règles que le constructeur (deployer/titles.py), dès l'export : l'interface, le JSON et les
    deux chaînes d'envoi montrent les mêmes titres. Pages utilitaires et doublons d'articles écartés."""
    from src.deployer.titles import is_utility_page, tidy_title

    kept: list[GoodBarberArticle] = []
    seen: set[str] = set()
    dropped = 0
    for a in articles:
        t = tidy_title(a.title, app_name, a.summary)
        if is_utility_page(a.title) or not t or t.lower() in seen:
            dropped += 1
            continue
        seen.add(t.lower())
        kept.append(a.model_copy(update={"title": t[:250]}))
    for p in places:
        p.title = tidy_title(p.title, app_name, getattr(p, "summary", None)) or p.title
    for ph in photos:
        ph.title = tidy_title(ph.title, app_name) or ph.title
    if dropped and warnings is not None:
        warnings.append(f"{dropped} article(s) écarté(s) : page utilitaire (mentions légales…) ou doublon")
    return kept


def blueprint_to_goodbarber_payload(
    blueprint: AppBlueprint,
    bundle: CollectedBundle,
    warnings: list[str] | None = None,
) -> GoodBarberPayload:
    """Transforme AppBlueprint + CollectedBundle en GoodBarberPayload 100% conforme au contrat binôme 2 (v1.1.0)."""
    date_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
    execution_id = f"run_{date_tag}_{_slugify(blueprint.app_name)}"
    app_name_30 = blueprint.app_name.strip()[:30]
    sector = _infer_goodbarber_sector(blueprint, bundle)

    # 1. About blocks : textes de présentation pour l'app. Les fiches techniques des données ouvertes
    #    (SIRENE, Wikidata…) restent dans la télémétrie : nom du dirigeant, code NAF ou SIREN n'ont rien à
    #    faire dans la page « À propos » d'une app vitrine.
    technical = [r.summary.strip() for r in bundle.open_data if r.summary]

    def _is_technical(text: str) -> bool:
        t = text.strip()
        return not t or any(t == x or t in x or x in t for x in technical) or bool(re.search(r"\bSIREN\b|code NAF", t))

    candidates: list[tuple[str, ProvenanceTag]] = []
    summary_tag: ProvenanceTag = ("ai_generated" if blueprint.metrics.llm_provider != "none"
                                  else "collected" if (bundle.open_data or bundle.pages) else "ai_generated")
    candidates.append((blueprint.activity_summary, summary_tag))
    for sec in blueprint.sections:
        if sec.section_type == "about":
            for item in sec.items:
                if item.title.startswith("Données publiques") or "open_data" in " ".join(item.provenance.source_types):
                    continue
                candidates.append((item.body, _map_provenance(item.provenance.origin)))
    about_blocks: list[AboutBlock] = []
    seen_texts: set[str] = set()
    for text, tag in candidates:
        key = re.sub(r"\W+", " ", text.lower()).strip()[:120]
        if _is_technical(text) or key in seen_texts:
            continue
        seen_texts.add(key)
        about_blocks.append(AboutBlock(text=_to_html_paragraphs(text), provenance=tag))
        if len(about_blocks) >= 4:
            break
    if not about_blocks:  # le contrat exige au moins un bloc
        about_blocks.append(AboutBlock(text=_to_html_paragraphs(blueprint.tagline or blueprint.app_name),
                                       provenance="ai_generated"))

    # 2. Visual identity v1.1.0 (avec palette cohérente de 5 couleurs dans brand_colors + rôles détaillés)
    bvi = blueprint.visual_identity
    raw_pal = [c for c in (normalize_hex(x) for x in bvi.palette) if c]
    if len(raw_pal) == 5:
        palette_5 = [
            bvi.primary_color.upper(),
            bvi.secondary_color.upper(),
            raw_pal[2],
            raw_pal[3],
            raw_pal[4],
        ]
    else:
        pal = build_coherent_palette(
            bundle.css_colors,
            entity_type=blueprint.entity_type,
            context_text=f"{blueprint.app_name} {sector} {blueprint.tagline}",
            scraped_bg=bvi.background_color,
            scraped_text=bvi.text_color,
            primary_override=bvi.primary_color,
            secondary_override=bvi.secondary_color,
        )
        palette_5 = pal.colors

    logo_url = bvi.logo_url or bvi.icon_url
    bg_hex = palette_5[3]
    is_light_bg = luminance(bg_hex) > 0.4
    surface_hex = "#FFFFFF" if is_light_bg else "#1F2937"
    text_primary_hex = palette_5[4]
    text_secondary_hex = "#4B5563" if is_light_bg else "#CBD5E1"
    link_hex = normalize_hex(bvi.link_color) or (
        palette_5[2] if contrast(palette_5[2], bg_hex) >= 3.0 else palette_5[0]
    )

    site_fonts_detected = bool(bundle.fonts) or ("website_rendered" in bvi.provenance.source_types)
    font_title = bvi.font_suggestion if site_fonts_detected else None
    font_body = bvi.body_font or (bundle.fonts[1] if len(bundle.fonts) > 1 else None)

    vi = GoodBarberVisualIdentity(
        source=_visual_source_label(blueprint, bundle, logo_url),
        logo_url=logo_url,
        primary_hex=palette_5[0],
        secondary_hex=palette_5[1],
        background_hex=bg_hex,
        surface_hex=surface_hex,
        text_primary_hex=text_primary_hex,
        text_secondary_hex=text_secondary_hex,
        link_hex=link_hex,
        header=VisualHeader(
            background_hex=normalize_hex(bvi.header_bg),
            text_hex=normalize_hex(bvi.header_text),
            font_weight=bvi.header_font_weight,
        ),
        buttons=VisualButtons(
            background_hex=normalize_hex(bvi.button_bg),
            text_hex=normalize_hex(bvi.button_text),
            radius_px=bvi.button_radius_px,
        ),
        fonts=VisualFonts(
            title=font_title,
            title_weight=bvi.heading_font_weight,
            body=font_body,
        ),
        brand_colors=palette_5,
    )
    fallback_source = bundle.primary_website or "saisie utilisateur"
    skipped_places: list[str] = []

    # 3. Contents: articles, events, places, photos
    articles: list[GoodBarberArticle] = []
    events: list[GoodBarberEvent] = []
    places: list[GoodBarberPlace] = []
    photos: list[GoodBarberPhoto] = []

    for sec in blueprint.sections:
        if sec.section_type in ("articles", "home", "videos"):
            for item in sec.items:
                articles.append(
                    GoodBarberArticle(
                        title=item.title[:250],
                        summary=(item.summary or item.body[:180]).replace("\n", " ").strip(),
                        date=_normalize_iso_date(item.date_iso),
                        provenance=_map_provenance(item.provenance.origin),
                        source_url=item.external_url
                        or (item.provenance.source_urls[0] if item.provenance.source_urls else fallback_source),
                        blocks=_item_to_blocks(item),
                    )
                )
        elif sec.section_type == "events":
            for item in sec.items:
                loc = item.location or {}
                starts = _normalize_iso_date(item.date_iso)
                ends = _normalize_iso_date(item.end_date_iso) if item.end_date_iso else starts
                if datetime.fromisoformat(ends) < datetime.fromisoformat(starts):
                    ends = starts
                ev_lat = loc.get("lat") if isinstance(loc.get("lat"), (int, float)) else (bundle.coordinates or {}).get("lat")
                ev_addr = str(loc.get("address")) if loc.get("address") else blueprint.contact.get("address")
                if ev_lat is None or not ev_addr:
                    if warnings is not None:
                        warnings.append(f"événement « {item.title[:50]} » écarté : lieu ou coordonnées inconnus")
                    continue
                events.append(
                    GoodBarberEvent(
                        title=item.title[:250],
                        summary=(item.summary or item.body[:180]).replace("\n", " ").strip(),
                        starts_at=starts,
                        ends_at=ends,
                        all_day=False,
                        address=str(loc.get("address")) if loc.get("address") else blueprint.contact.get("address"),
                        latitude=float(loc["lat"]) if isinstance(loc.get("lat"), (int, float)) else (bundle.coordinates["lat"] if bundle.coordinates else None),
                        longitude=float(loc["lng"]) if isinstance(loc.get("lng"), (int, float)) else (bundle.coordinates["lng"] if bundle.coordinates else None),
                        provenance=_map_provenance(item.provenance.origin),
                        source_url=item.external_url
                        or (item.provenance.source_urls[0] if item.provenance.source_urls else fallback_source),
                        blocks=[b for b in _item_to_blocks(item) if isinstance(b, TextBlock)],
                    )
                )
        elif sec.section_type in ("map", "contact"):
            for item in sec.items:
                loc = item.location or {}
                addr = str(loc.get("address")) if loc.get("address") else blueprint.contact.get("address")
                lat = loc.get("lat") if isinstance(loc.get("lat"), (int, float)) else (bundle.coordinates or {}).get("lat")
                if not addr or lat is None:  # le contrat exige adresse et coordonnées : on n'en invente pas
                    skipped_places.append(item.title)
                    continue
                places.append(
                    GoodBarberPlace(
                        title=item.title[:250],
                        summary=(item.summary or blueprint.tagline)[:180],
                        address=str(loc.get("address")) if loc.get("address") else blueprint.contact.get("address"),
                        latitude=float(loc["lat"]) if isinstance(loc.get("lat"), (int, float)) else (bundle.coordinates["lat"] if bundle.coordinates else None),
                        longitude=float(loc["lng"]) if isinstance(loc.get("lng"), (int, float)) else (bundle.coordinates["lng"] if bundle.coordinates else None),
                        phone=blueprint.contact.get("phone"),
                        website=blueprint.contact.get("website"),
                        pin_color=vi.primary_hex,
                        provenance=_map_provenance(item.provenance.origin),
                        source_url=item.provenance.source_urls[0] if item.provenance.source_urls else "OpenStreetMap / Site officiel",
                        blocks=[TextBlock(text=_to_html_paragraphs(item.body))],
                    )
                )

    # Galerie photos depuis les images collectées (site + Wikipedia). Les photos des publications Instagram/
    # Facebook sont déjà dans leur article : on ne les répète pas dans la galerie.
    seen_imgs: set[str] = {b.image for a in articles[:15] if any(k in a.source_url for k in ("instagram.com", "facebook.com"))
                           for b in a.blocks if isinstance(b, PhotoBlock)}
    for idx, img_url in enumerate(bundle.images[:12], start=1):
        if img_url and img_url not in seen_imgs and img_url.startswith(("http://", "https://", "data:image/")):
            seen_imgs.add(img_url)
            title = bundle.image_titles.get(img_url) or _title_from_url(img_url) or f"{app_name_30} — Photo {idx}"
            photos.append(
                GoodBarberPhoto(
                    image=img_url,
                    title=title[:120],
                    description=f"Visuel collecté pour {app_name_30}.",
                    provenance="collected",
                )
            )

    if warnings is not None:
        warnings.extend(f"lieu « {t[:50]} » écarté : pas d'adresse ou de coordonnées (on n'en invente pas)"
                        for t in skipped_places)

    # 4. Telemetry
    status_map = {"ok": "success", "failed": "failed", "skipped": "skipped"}
    sources_consulted: list[SourceConsulted] = []
    for src in bundle.sources:
        items_count = 1 if src.status == "ok" else 0
        if src.category == "rss" and src.status == "ok":
            items_count = max(1, len(bundle.rss_items))
        if src.items is not None:
            items_count = src.items
        sources_consulted.append(
            SourceConsulted(
                type=src.label or src.category,
                target=src.url,
                status=status_map.get(src.status, "failed"),
                items_extracted=items_count,
            )
        )

    step_durs = blueprint.metrics.duration_by_step_sec
    timings = {
        "collection": step_durs.get("1_collect_multi_sources", 0.0),
        "visual_identity": step_durs.get("2_visual_identity", 0.0),
        "llm_synthesis": step_durs.get("3_synthesize_blueprint", 0.0),
    }
    if "4_enrichment" in step_durs:
        timings["enrichment"] = step_durs["4_enrichment"]
    if "5_verify_relevance" in step_durs:
        timings["verification"] = step_durs["5_verify_relevance"]

    telemetry = GoodBarberTelemetry(
        sources_consulted=sources_consulted,
        timings_seconds=timings,
        llm_usage=LLMUsageTelemetry(
            model=blueprint.metrics.llm_model,
            prompt_tokens=blueprint.metrics.llm_input_tokens,
            completion_tokens=blueprint.metrics.llm_output_tokens,
            estimated_cost_usd=blueprint.metrics.estimated_cost_usd,
        ),
    )

    articles = _dedup_articles(articles)
    articles = _readable_titles(articles, places, photos, app_name_30, warnings)
    products = _products_from_bundle(bundle) if _is_online_shop(bundle) else []
    contents = GoodBarberContents(
        articles=articles[:15],
        events=events[:10],
        places=places[:10],
        photos=photos[:12],
        products=products,
    )
    section_overrides: dict[SectionOverrideKey, SectionDesignOverride] = {}
    for key, items in (
        ("articles", contents.articles),
        ("events", contents.events),
        ("places", contents.places),
        ("photos", contents.photos),
    ):
        if items:
            section_overrides[key] = SectionDesignOverride()
    if not section_overrides:
        section_overrides = {
            "articles": SectionDesignOverride(),
            "places": SectionDesignOverride(),
            "photos": SectionDesignOverride(),
        }

    tagline = (blueprint.tagline or "").strip() or None
    website = bundle.primary_website or blueprint.contact.get("website") or None
    contact = GoodBarberContact(
        address=(blueprint.contact.get("address") or "").strip() or None,
        phone=(blueprint.contact.get("phone") or "").strip() or None,
        email=_real_email(blueprint.contact.get("email")),
        opening_hours=(blueprint.contact.get("opening_hours") or "").strip() or None,
    )

    return GoodBarberPayload(
        schema_version=SCHEMA_VERSION,
        execution_id=execution_id,
        identity=GoodBarberIdentity(
            app_name=app_name_30,
            sector=sector,
            tagline=tagline,
            website=website,
            contact=contact,
            about_blocks=about_blocks,
            social_links=_social_links(blueprint, bundle),
        ),
        visual_identity=vi,
        design_brief=None,
        design_overrides=DesignOverrides(sections=section_overrides),
        contents=contents,
        telemetry=telemetry,
    )


_FAKE_EMAIL = re.compile(r"(^(unknown|user|test|email|name|nom|votre|your|example|no-?reply)@|@(user\.lp|example\.|domain\.|email\.|"
                         r"sentry|wixpress\.com|test\.)|\.(png|jpe?g|gif|webp|svg)$)", re.I)


def _real_email(v: str | None) -> str | None:
    """Écarte les adresses fictives relevées dans le code des pages (unknown@user.lp, exemples, traceurs)."""
    v = (v or "").strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", v, re.I) or _FAKE_EMAIL.search(v):
        return None
    return v


# Pages utilitaires du site prises à tort pour des articles (newsletter, contact, accueil « en direct »…)
_UTILITY_TITLE = re.compile(r"(newsletter|contactez|nous contacter|^contact\b|mentions l[ée]gales|politique de confidentialit|"
                            r"conditions g[ée]n[ée]rales|cookies|abonnez|abonnement|connexion|se connecter|mon compte|"
                            r"plan du site|actualit[ée]s? du jour|en direct sur|toute l'actualit[ée]|page d'accueil)", re.I)
_INDEX_TITLE = re.compile(r"^(news|blog|le blog|actualit[ée]s?|nos actualit[ée]s|journal|articles?|home|accueil)$", re.I)
_INDEX_PATH = re.compile(r"/(blogs?/[^/]+|blog|news|actualites?|journal)/?$", re.I)


def _dedup_articles(articles: list) -> list:
    """Un article = une URL : supprime doublons (titre tronqué, même lien) et pages d'index (« News »)."""
    out, seen_urls, seen_titles = [], set(), []
    for a in articles:
        title = re.sub(r"\W+", " ", (a.title or "").lower()).strip()
        url = (a.source_url or "").rstrip("/").lower()
        if _UTILITY_TITLE.search(a.title or "") and a.provenance == "collected":
            continue
        if _INDEX_TITLE.match(title) or (a.provenance == "collected" and _INDEX_PATH.search(url) and len(title.split()) <= 3):
            continue
        if url and url.startswith("http") and url in seen_urls and urlparse(url).path.strip("/"):
            continue
        if any(t.startswith(title[:40]) or title.startswith(t[:40]) for t in seen_titles if t and title):
            continue
        seen_urls.add(url)
        seen_titles.append(title)
        out.append(a)
    return out


_SOCIAL_NAMES = {"instagram": "Instagram", "facebook": "Facebook", "tiktok": "TikTok", "youtube": "YouTube",
                 "x": "X", "twitter": "X", "linkedin": "LinkedIn", "pinterest": "Pinterest", "twitch": "Twitch",
                 "discord": "Discord", "threads": "Threads", "snapchat": "Snapchat"}


def _social_links(blueprint: AppBlueprint, bundle: CollectedBundle) -> list[dict[str, str]]:
    """Réseaux sociaux officiels (un par réseau, X et Twitter fusionnés) pour le bloc « Suivez-nous »."""
    merged = {**(bundle.social_links or {}), **(getattr(blueprint, "social_links", None) or {})}
    out, seen = [], set()
    for key, url in merged.items():
        if not (isinstance(url, str) and url.startswith("https://")):
            continue
        name = _SOCIAL_NAMES.get(str(key).lower())
        if not name:
            host = urlparse(url).netloc.lower().removeprefix("www.")
            name = next((v for k, v in _SOCIAL_NAMES.items() if host.startswith(k + ".")), None)
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "url": url})
    return out


def _products_from_bundle(bundle: CollectedBundle) -> list[GoodBarberProduct]:
    out: list[GoodBarberProduct] = []
    for p in bundle.products:
        images = [i for i in p.get("images") or [] if isinstance(i, str) and i.startswith(("https://", "data:"))]
        try:
            out.append(GoodBarberProduct(
                title=str(p.get("title") or "")[:250],
                summary=str(p.get("summary") or ""),
                description=str(p.get("description") or ""),
                price=p.get("price"),
                compare_at_price=p.get("compare_at_price"),
                currency=p.get("currency"),
                images=images,
                url=p.get("url"),
                brand=p.get("brand"),
                category=p.get("category"),
                in_stock=p.get("in_stock"),
                provenance="collected",
                source_url=p.get("source_url") or bundle.primary_website,
            ))
        except Exception:
            continue
    return [p for p in out if p.title]


def validate_against_contract(payload: GoodBarberPayload) -> dict:
    """Contrôle strict contre le contrat de l'équipe (contracts/mcp_example.json, v1.1.0) : erreurs + avertissements."""
    from pydantic import ValidationError

    from src.models.mcp_contract import McpPayload, quality_warnings

    data = payload.to_mcp_dict()
    try:
        model = McpPayload.model_validate(data)
    except ValidationError as exc:
        return {"ok": False, "errors": [f"{'.'.join(map(str, e['loc']))} : {e['msg']}" for e in exc.errors()],
                "warnings": []}
    return {"ok": True, "errors": [], "warnings": quality_warnings(model)}
