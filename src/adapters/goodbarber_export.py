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
from src.utils.colors import build_coherent_palette, normalize_hex
from src.models.goodbarber_payload import (
    ContentBlock,
    GoodBarberArticle,
    GoodBarberContents,
    GoodBarberEvent,
    GoodBarberIdentity,
    GoodBarberPayload,
    GoodBarberPhoto,
    GoodBarberPlace,
    GoodBarberTelemetry,
    GoodBarberVisualIdentity,
    AboutBlock,
    LLMUsageTelemetry,
    PhotoBlock,
    ProvenanceTag,
    SectorType,
    SourceConsulted,
    TextBlock,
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


def _infer_goodbarber_sector(blueprint: AppBlueprint, bundle: CollectedBundle) -> SectorType:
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


def blueprint_to_goodbarber_payload(
    blueprint: AppBlueprint,
    bundle: CollectedBundle,
    warnings: list[str] | None = None,
) -> GoodBarberPayload:
    """Transforme AppBlueprint + CollectedBundle en GoodBarberPayload 100% conforme au contrat binôme 2."""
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

    # 2. Visual identity (avec palette cohérente de 5 couleurs par défaut)
    raw_pal = [c for c in (normalize_hex(x) for x in blueprint.visual_identity.palette) if c]
    if len(raw_pal) == 5:
        palette_5 = [
            blueprint.visual_identity.primary_color.upper(),
            blueprint.visual_identity.secondary_color.upper(),
            raw_pal[2],
            raw_pal[3],
            raw_pal[4],
        ]
    else:
        pal = build_coherent_palette(
            bundle.css_colors,
            entity_type=blueprint.entity_type,
            context_text=f"{blueprint.app_name} {sector} {blueprint.tagline}",
            scraped_bg=blueprint.visual_identity.background_color,
            scraped_text=blueprint.visual_identity.text_color,
            primary_override=blueprint.visual_identity.primary_color,
            secondary_override=blueprint.visual_identity.secondary_color,
        )
        palette_5 = pal.colors

    vi = GoodBarberVisualIdentity(
        primary_hex=palette_5[0],
        secondary_hex=palette_5[1],
        palette=palette_5,
        logo_url=blueprint.visual_identity.logo_url or blueprint.visual_identity.icon_url,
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

    return GoodBarberPayload(
        schema_version="1.0.0",
        execution_id=execution_id,
        identity=GoodBarberIdentity(
            app_name=app_name_30,
            sector=sector,
            about_blocks=about_blocks,
        ),
        visual_identity=vi,
        contents=GoodBarberContents(
            articles=articles[:15],
            events=events[:10],
            places=places[:10],
            photos=photos[:12],
        ),
        telemetry=telemetry,
    )


def validate_against_contract(payload: GoodBarberPayload) -> dict:
    """Contrôle strict contre le contrat de l'équipe (contracts/mcp_example.json) : erreurs + avertissements."""
    from pydantic import ValidationError

    from src.models.mcp_contract import McpPayload, quality_warnings

    data = payload.model_dump(exclude_none=True)
    try:
        model = McpPayload.model_validate(data)
    except ValidationError as exc:
        return {"ok": False, "errors": [f"{'.'.join(map(str, e['loc']))} : {e['msg']}" for e in exc.errors()],
                "warnings": []}
    return {"ok": True, "errors": [], "warnings": quality_warnings(model)}
