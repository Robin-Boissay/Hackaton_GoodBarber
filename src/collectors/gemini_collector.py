"""Collecteur IA (Appel Gemini #1) utilisant Google Search Grounding pour récupérer
les informations éditoriales, métier et d'actualité d'une entité avec sources vérifiées.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal, Optional
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field

from src.collectors.search import is_valid_official_website
from src.config import Settings
from src.models.collected import CollectedSource, EventRecord, ExtractedPage, OpenDataRecord, PlaceRecord, RSSItem
from src.models.input import EntityType, InputQuery
from src.planner.llm_client import call_gemini_grounded_json, call_gemini_strict_json

VALID_SECTORS = (
    "collectivite_tourisme",
    "restaurant",
    "ecommerce",
    "association",
    "media",
    "other_content",
)
VALID_ENTITY_TYPES: tuple[EntityType, ...] = (
    "entreprise",
    "collectivite",
    "association",
    "personnalite",
    "autre",
)
PLACEHOLDER_HOSTS = ("example.com", "example.org", "exemple.fr", "exemple.com", "localhost")

COLLECTOR_SYSTEM_PROMPT = """Tu es un agent de collecte de données web spécialisé pour créer une application mobile GoodBarber clés en main.
Utilise l'outil Google Search pour rechercher des informations RÉELLES, ACTUELLES et VÉRIFIÉES sur l'entité demandée.

RÈGLES STRICTES :
1. N'INVENTE JAMAIS d'adresse, de téléphone, d'e-mail, de date d'événement, d'URL ou de compte social. Laisse null ou [] si tu ne trouves pas.
2. CONTRAINTE GÉOGRAPHIQUE STRICTE : si la cible indique une ville ou région (ex. Corte, Corse), ÉCARTE IMPÉRATIVEMENT tout établissement homonyme situé dans une autre ville (ex. Paris), même s'il est beaucoup plus connu ou possède un site web officiel. Ne mélange jamais ses infos, son site, son adresse ou ses réseaux.
3. Pour les actualités (articles), sélectionne uniquement 3 à 6 actualités PERTINENTES et POSITIVES ou INFORMATIVES pour les utilisateurs de l'application mobile (pas de spam, pas de polémiques/faits divers, pas de sites agrégateurs douteux).
4. Ne mets PAS de jargon administratif (SIREN, code NAF, nom du dirigeant) dans `about_paragraphs` ou `activity_summary`.
5. `app_name` doit faire 30 caractères maximum.
6. Ne mets aucune balise HTML dans les résumés (`summary`).
7. Réponds UNIQUEMENT avec un objet JSON valide respectant exactement ce schéma :

{
  "official_website": "https://... ou null",
  "app_name": "Nom court (max 30 car.)",
  "entity_type": "entreprise | collectivite | association | personnalite | autre",
  "sector": "collectivite_tourisme | restaurant | ecommerce | association | media | other_content",
  "tagline": "Accroche courte (max 90 car.)",
  "activity_summary": "Présentation claire de l'activité en 2-3 phrases.",
  "about_paragraphs": ["Paragraphe 1 de présentation", "Paragraphe 2 (histoire, offres, valeurs)"],
  "target_audiences": ["Public 1", "Public 2", "Public 3"],
  "tone": "Ton éditorial recommandé",
  "welcome_title": "Titre de bienvenue pour l'accueil mobile",
  "welcome_body": "Texte d'accueil court et engageant (2 phrases).",
  "contact": {
    "address": "Adresse postale complète vérifiée ou null",
    "phone": "Numéro de téléphone officiel ou null",
    "email": "Email officiel ou null",
    "opening_hours": "Horaires d'ouverture résumés ou null"
  },
  "social_links": {
    "instagram": "https://... (optionnel)",
    "facebook": "https://... (optionnel)",
    "youtube": "https://... (optionnel)",
    "x": "https://... (optionnel)",
    "linkedin": "https://... (optionnel)",
    "tiktok": "https://... (optionnel)",
    "tripadvisor": "https://... (optionnel)"
  },
  "articles": [
    {
      "title": "Titre factuel (max 200 car.)",
      "summary": "Résumé court en texte brut",
      "body": "Contenu détaillé factuel de l'actualité (2-4 phrases)",
      "date_iso": "YYYY-MM-DD ou YYYY-MM-DDTHH:MM:SS+01:00 ou null",
      "source_url": "URL réelle de la source"
    }
  ],
  "events": [
    {
      "name": "Nom réel de l'événement",
      "description": "Description factuelle",
      "start_date": "YYYY-MM-DD ou ISO 8601 avec fuseau",
      "end_date": "YYYY-MM-DD ou ISO 8601 avec fuseau ou null",
      "location_name": "Nom du lieu ou null",
      "address": "Adresse postale complète ou ville",
      "source_url": "URL réelle de la source"
    }
  ],
  "places": [
    {
      "name": "Nom du lieu / établissement / point d'intérêt",
      "description": "Description courte",
      "address": "Adresse postale complète",
      "phone": "Téléphone ou null",
      "website": "URL ou null",
      "source_url": "URL réelle de la source"
    }
  ]
}"""


def _clean_url(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    u = raw.strip()
    if not u.startswith(("http://", "https://")):
        return None
    host = urlparse(u).netloc.lower()
    if not host or any(h in host for h in PLACEHOLDER_HOSTS):
        return None
    return u


def _clean_str(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s.lower() in ("null", "none", "n/a", "inconnu"):
        return None
    return s


class GeminiContact(BaseModel):
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    opening_hours: Optional[str] = None


class GeminiArticle(BaseModel):
    title: str
    summary: str = ""
    body: str = ""
    date_iso: Optional[str] = None
    source_url: Optional[str] = None


class GeminiEvent(BaseModel):
    name: str
    description: str = ""
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    location_name: Optional[str] = None
    address: Optional[str] = None
    source_url: Optional[str] = None


class GeminiPlace(BaseModel):
    name: str
    description: str = ""
    address: str
    phone: Optional[str] = None
    website: Optional[str] = None
    source_url: Optional[str] = None


class GeminiCollectedData(BaseModel):
    official_website: Optional[str] = None
    app_name: Optional[str] = None
    entity_type: Optional[EntityType] = None
    sector: Optional[str] = None
    tagline: Optional[str] = None
    activity_summary: Optional[str] = None
    about_paragraphs: list[str] = Field(default_factory=list)
    target_audiences: list[str] = Field(default_factory=list)
    tone: Optional[str] = None
    welcome_title: Optional[str] = None
    welcome_body: Optional[str] = None
    contact: GeminiContact = Field(default_factory=GeminiContact)
    social_links: dict[str, str] = Field(default_factory=dict)
    articles: list[GeminiArticle] = Field(default_factory=list)
    events: list[GeminiEvent] = Field(default_factory=list)
    places: list[GeminiPlace] = Field(default_factory=list)


@dataclass
class GeminiCollectResult:
    data: Optional[GeminiCollectedData] = None
    sources: list[CollectedSource] = field(default_factory=list)
    grounding_urls: list[dict[str, str]] = field(default_factory=list)
    search_queries: list[str] = field(default_factory=list)
    llm_usage: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    quota_exceeded: bool = False

    @property
    def ok(self) -> bool:
        return self.data is not None and self.error is None


def _build_user_prompt(query: InputQuery) -> str:
    payload = {
        "nom": query.name,
        "description": query.description,
        "urls_fournies": query.urls,
        "references": query.references,
        "indice_type": query.entity_type_hint,
        "langue": query.language,
    }
    return (
        "Recherche sur le web toutes les informations publiques fiables concernant cette cible :\n"
        + json.dumps({k: v for k, v in payload.items() if v}, ensure_ascii=False, indent=2)
    )


def _normalize_raw_data(raw: dict[str, Any], grounding_urls: list[dict[str, str]], query_label: str = "") -> GeminiCollectedData:
    fallback_url = grounding_urls[0]["url"] if grounding_urls else None

    raw_site = _clean_url(raw.get("official_website"))
    official_website = raw_site if is_valid_official_website(raw_site, query_label) else None
    entity_type_raw = _clean_str(raw.get("entity_type"))
    entity_type: Optional[EntityType] = (
        entity_type_raw if entity_type_raw in VALID_ENTITY_TYPES else None  # type: ignore[assignment]
    )
    sector_raw = _clean_str(raw.get("sector"))
    sector = sector_raw if sector_raw in VALID_SECTORS else None

    c_raw = raw.get("contact") if isinstance(raw.get("contact"), dict) else {}
    contact = GeminiContact(
        address=_clean_str(c_raw.get("address")),
        phone=_clean_str(c_raw.get("phone")),
        email=_clean_str(c_raw.get("email")),
        opening_hours=_clean_str(c_raw.get("opening_hours")),
    )

    social_links: dict[str, str] = {}
    if isinstance(raw.get("social_links"), dict):
        for k, v in raw["social_links"].items():
            clean = _clean_url(v)
            if clean:
                plat = str(k).strip().lower()
                plat = {"twitter": "x", "fb": "facebook"}.get(plat, plat)
                social_links[plat] = clean

    articles: list[GeminiArticle] = []
    for a in raw.get("articles") or []:
        if not isinstance(a, dict):
            continue
        title = _clean_str(a.get("title"))
        if not title:
            continue
        src_url = _clean_url(a.get("source_url")) or official_website or fallback_url
        summary = _clean_str(a.get("summary")) or ""
        body = _clean_str(a.get("body")) or summary or title
        articles.append(
            GeminiArticle(
                title=title[:220],
                summary=summary[:240],
                body=body,
                date_iso=_clean_str(a.get("date_iso")),
                source_url=src_url,
            )
        )

    events: list[GeminiEvent] = []
    for e in raw.get("events") or []:
        if not isinstance(e, dict):
            continue
        name = _clean_str(e.get("name"))
        if not name:
            continue
        src_url = _clean_url(e.get("source_url")) or official_website or fallback_url
        events.append(
            GeminiEvent(
                name=name[:220],
                description=_clean_str(e.get("description")) or "",
                start_date=_clean_str(e.get("start_date")),
                end_date=_clean_str(e.get("end_date")),
                location_name=_clean_str(e.get("location_name")),
                address=_clean_str(e.get("address")),
                source_url=src_url,
            )
        )

    places: list[GeminiPlace] = []
    for p in raw.get("places") or []:
        if not isinstance(p, dict):
            continue
        name = _clean_str(p.get("name"))
        address = _clean_str(p.get("address"))
        if not name or not address:
            continue
        src_url = _clean_url(p.get("source_url")) or official_website or fallback_url
        places.append(
            GeminiPlace(
                name=name[:220],
                description=_clean_str(p.get("description")) or "",
                address=address,
                phone=_clean_str(p.get("phone")),
                website=_clean_url(p.get("website")) or official_website,
                source_url=src_url,
            )
        )

    about_paragraphs = [
        s for item in (raw.get("about_paragraphs") or []) if (s := _clean_str(item)) is not None
    ][:4]
    target_audiences = [
        s for item in (raw.get("target_audiences") or []) if (s := _clean_str(item)) is not None
    ][:5]

    app_name = _clean_str(raw.get("app_name"))
    if app_name:
        app_name = app_name[:30]

    return GeminiCollectedData(
        official_website=official_website,
        app_name=app_name,
        entity_type=entity_type,
        sector=sector,
        tagline=_clean_str(raw.get("tagline")),
        activity_summary=_clean_str(raw.get("activity_summary")),
        about_paragraphs=about_paragraphs,
        target_audiences=target_audiences,
        tone=_clean_str(raw.get("tone")),
        welcome_title=_clean_str(raw.get("welcome_title")),
        welcome_body=_clean_str(raw.get("welcome_body")),
        contact=contact,
        social_links=social_links,
        articles=articles[:6],
        events=events[:8],
        places=places[:8],
    )


async def fetch_with_gemini(query: InputQuery, settings: Settings) -> GeminiCollectResult:
    """Appel Gemini #1 avec Google Search Grounding pour collecter les données web sourcées."""
    if not (settings.gemini_active and settings.gemini_enable_search_collector):
        return GeminiCollectResult(error="gemini_disabled")

    try:
        resp = await call_gemini_grounded_json(
            COLLECTOR_SYSTEM_PROMPT,
            _build_user_prompt(query),
            settings,
            temperature=0.2,
            timeout_sec=30.0,
        )
        if resp is None:
            return GeminiCollectResult(error="gemini_no_response")

        parsed = _normalize_raw_data(resp.data, resp.grounding_urls, query.name or query.display_label())
        items_count = (
            len(parsed.articles)
            + len(parsed.events)
            + len(parsed.places)
            + len(parsed.social_links)
            + (1 if parsed.official_website else 0)
            + (1 if parsed.about_paragraphs else 0)
        )
        sources: list[CollectedSource] = [
            CollectedSource(
                url=f"gemini://google_search/{settings.gemini_model}",
                category="gemini_search",
                label="gemini_google_search",
                title=f"Gemini Search ({settings.gemini_model})",
                status="ok",
                items=items_count,
                snippet=(
                    f"{len(resp.grounding_urls)} source(s) web vérifiées · "
                    f"{len(parsed.articles)} actu(s), {len(parsed.events)} événement(s), {len(parsed.places)} lieu(x)"
                ),
            )
        ]
        for g in resp.grounding_urls[:8]:
            sources.append(
                CollectedSource(
                    url=g["url"],
                    category="gemini_search",
                    label="gemini_grounding_source",
                    title=g.get("title") or g["url"],
                    status="ok",
                    items=1,
                )
            )

        return GeminiCollectResult(
            data=parsed,
            sources=sources,
            grounding_urls=resp.grounding_urls,
            search_queries=resp.search_queries,
            llm_usage={
                "provider": resp.provider,
                "model": resp.model,
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
                "estimated_cost_usd": resp.estimated_cost_usd,
            },
        )
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        is_429 = code == 429
        detail = (
            "HTTP 429 (quota Google Search Grounding = 0 sur clé Free Tier ; activez la facturation AI Studio pour les 5 000 requêtes/mois gratuites, ou ajoutez TAVILY_API_KEY gratuit)"
            if is_429
            else f"HTTP {code}: {exc.response.text[:160]}"
        )
        return GeminiCollectResult(
            sources=[
                CollectedSource(
                    url=f"gemini://google_search/{settings.gemini_model}",
                    category="gemini_search",
                    label="gemini_google_search",
                    status="failed",
                    error=detail,
                    snippet=detail,
                )
            ],
            error=detail,
            quota_exceeded=is_429,
        )
    except Exception as exc:  # noqa: BLE001 - fallback automatique
        detail = f"{exc.__class__.__name__}: {str(exc)[:180]}"
        return GeminiCollectResult(
            sources=[
                CollectedSource(
                    url=f"gemini://google_search/{settings.gemini_model}",
                    category="gemini_search",
                    label="gemini_google_search",
                    status="failed",
                    error=detail,
                    snippet=detail,
                )
            ],
            error=detail,
        )


EXTRACTOR_SYSTEM_PROMPT = """Tu es un extracteur de données strict pour créer une application mobile GoodBarber.
On te fournit UNIQUEMENT des données réellement collectées (pages web crawlées, extraits de recherche web, fiche SIRENE).

RÈGLES ABSOLUES :
1. Extrais UNIQUEMENT ce qui est présent dans les textes fournis. N'INVENTE JAMAIS un fait, une adresse, un téléphone, un e-mail, une date, un événement, un article ou une URL.
2. CONTRAINTE GÉOGRAPHIQUE STRICTE : si la cible indique une ville ou région (dans `name` ou `description`), IGNORE IMPÉRATIVEMENT tout résultat, site web, adresse, avis ou réseau social concernant un établissement homonyme situé dans une autre ville (ex. Paris vs Corte), même s'il est beaucoup plus connu. Si l'entité n'a pas de site web officiel dans sa ville, laisse `official_website: null`.
2 bis. SITE OFFICIEL UNIQUEMENT : ne mets JAMAIS dans `official_website` un annuaire, agrégateur, moteur ou réseau social (`tavily.com`, `pappers.fr`, `societe.com`, `pagesjaunes`, `tripadvisor`, `crunchbase`, `facebook`, `instagram`, etc.). S'il n'y a pas de vrai site officiel, mets `null`.
3. Si une information n'est pas dans les sources fournies, laisse `null` ou `[]`.
4. Ne mets PAS de jargon administratif (SIREN, code NAF, nom personnel du dirigeant) dans `about_paragraphs` ou `activity_summary`.
5. `app_name` <= 30 caractères. `summary` en texte brut sans HTML.
6. Réponds UNIQUEMENT en JSON valide suivant exactement le même schéma que le collecteur :
{
  "official_website": "URL réelle ou null",
  "app_name": "Nom court (max 30 car.)",
  "entity_type": "entreprise | collectivite | association | personnalite | autre",
  "sector": "collectivite_tourisme | restaurant | ecommerce | association | media | other_content",
  "tagline": "Accroche courte (max 90 car.) ou null",
  "activity_summary": "Résumé factuel en 2-3 phrases basé sur les sources",
  "about_paragraphs": ["Paragraphe 1", "Paragraphe 2"],
  "target_audiences": ["Public 1", "Public 2"],
  "tone": "Ton éditorial",
  "welcome_title": "Titre de bienvenue",
  "welcome_body": "Texte d'accueil court (2 phrases)",
  "contact": {"address": null, "phone": null, "email": null, "opening_hours": null},
  "social_links": {},
  "articles": [{"title": "", "summary": "", "body": "", "date_iso": null, "source_url": ""}],
  "events": [{"name": "", "description": "", "start_date": "", "end_date": null, "location_name": null, "address": "", "source_url": ""}],
  "places": [{"name": "", "description": "", "address": "", "phone": null, "website": null, "source_url": ""}]
}"""


async def extract_with_gemini_from_sources(
    query: InputQuery,
    pages: list[ExtractedPage],
    search_hits: list[CollectedSource],
    open_data: list[OpenDataRecord],
    settings: Settings,
) -> GeminiCollectResult:
    """Extraction structurée compatible Gemini Free Tier (sans google_search) à partir des vraies sources collectées."""
    if not settings.gemini_active:
        return GeminiCollectResult(error="gemini_disabled")
    if not pages and not search_hits and not open_data:
        return GeminiCollectResult(error="no_source_content")

    digest = {
        "cible": {
            "name": query.name,
            "description": query.description,
            "urls": query.urls,
            "entity_type_hint": query.entity_type_hint,
        },
        "pages_web": [
            {
                "url": p.url,
                "title": p.title,
                "meta_description": p.meta_description,
                "headings": p.headings[:10],
                "paragraphs": p.paragraphs[:8],
                "emails": p.emails[:3],
                "phones": p.phones[:3],
                "addresses": p.addresses[:3],
                "social_links": p.social_links,
            }
            for p in pages[:4]
        ],
        "resultats_recherche": [
            {"url": s.url, "title": s.title, "snippet": s.snippet, "category": s.category}
            for s in search_hits[:8]
            if s.status == "ok"
        ],
        "open_data": [{"source": r.source_name, "summary": r.summary, "data": r.structured_data} for r in open_data[:3]],
    }
    grounding = [{"url": p.url, "title": p.title or p.url} for p in pages[:4]] + [
        {"url": s.url, "title": s.title or s.url} for s in search_hits[:6] if s.status == "ok"
    ]
    try:
        resp = await call_gemini_strict_json(
            EXTRACTOR_SYSTEM_PROMPT,
            json.dumps(digest, ensure_ascii=False, indent=2)[:15000],
            settings,
            temperature=0.1,
            timeout_sec=25.0,
        )
        if resp is None:
            return GeminiCollectResult(error="gemini_no_response")
        parsed = _normalize_raw_data(resp.data, grounding, query.name or query.display_label())
        return GeminiCollectResult(
            data=parsed,
            sources=[
                CollectedSource(
                    url=f"gemini://extract/{settings.gemini_model}",
                    category="gemini_search",
                    label="gemini_extract",
                    title=f"Extraction IA Gemini ({settings.gemini_model})",
                    status="ok",
                    items=len(parsed.articles) + len(parsed.events) + len(parsed.places) + len(parsed.about_paragraphs),
                    snippet=f"Extraction structurée sur {len(pages)} page(s) et {len(search_hits)} résultat(s) web.",
                )
            ],
            grounding_urls=grounding,
            llm_usage={
                "provider": resp.provider,
                "model": resp.model,
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
                "estimated_cost_usd": resp.estimated_cost_usd,
            },
        )
    except Exception as exc:  # noqa: BLE001
        return GeminiCollectResult(error=f"{exc.__class__.__name__}: {str(exc)[:180]}")


def gemini_articles_to_rss(data: GeminiCollectedData, fallback_url: str) -> list[RSSItem]:
    return [
        RSSItem(
            title=a.title,
            summary=a.body or a.summary or a.title,
            link=a.source_url,
            published_iso=a.date_iso,
            source_url=a.source_url or fallback_url,
        )
        for a in data.articles
    ]


def gemini_events_to_records(data: GeminiCollectedData, fallback_url: str) -> list[EventRecord]:
    return [
        EventRecord(
            name=e.name,
            description=e.description,
            start_date=e.start_date,
            end_date=e.end_date,
            location_name=e.location_name,
            address=e.address,
            url=e.source_url,
            source_url=e.source_url or fallback_url,
        )
        for e in data.events
    ]


def gemini_places_to_records(data: GeminiCollectedData, fallback_url: str) -> list[PlaceRecord]:
    return [
        PlaceRecord(
            name=p.name,
            description=p.description,
            address=p.address,
            phone=p.phone,
            website=p.website,
            source_url=p.source_url or fallback_url,
        )
        for p in data.places
    ]
