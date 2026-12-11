"""Modèles intermédiaires pour les données brutes collectées sur plusieurs sources."""

from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


SourceCategory = Literal[
    "website",
    "manifest",
    "rss",
    "social",
    "gemini_search",
    "open_data_sirene",
    "open_data_adresse",
    "open_data_osm",
    "open_data_service_public",
    "wikipedia",
    "wikidata",
    "press",
    "directory",
    "web_search",
    "user_input",
]


class CollectedSource(BaseModel):
    url: str
    category: SourceCategory
    title: Optional[str] = None
    status: Literal["ok", "failed", "skipped"] = "ok"
    error: Optional[str] = None
    snippet: Optional[str] = None
    label: Optional[str] = None  # type affiché dans la télémétrie (ex. « instagram », « page_affichee »)
    items: Optional[int] = None  # nombre d'éléments extraits, quand il est connu


class RSSItem(BaseModel):
    title: str
    summary: str = ""
    link: Optional[str] = None
    published_iso: Optional[str] = None
    image_url: Optional[str] = None
    source_url: str


class EventRecord(BaseModel):
    name: str
    description: str = ""
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    location_name: Optional[str] = None
    address: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    url: Optional[str] = None
    image_url: Optional[str] = None
    source_url: str


class PlaceRecord(BaseModel):
    name: str
    description: str = ""
    address: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    source_url: str


class ExtractedPage(BaseModel):
    url: str
    title: str = ""
    meta_description: str = ""
    og_title: Optional[str] = None
    og_description: Optional[str] = None
    og_image: Optional[str] = None
    og_site_name: Optional[str] = None
    theme_color: Optional[str] = None
    manifest_url: Optional[str] = None
    favicon_urls: list[str] = Field(default_factory=list)
    logo_candidates: list[str] = Field(default_factory=list)
    css_colors: list[str] = Field(default_factory=list)
    fonts: list[str] = Field(default_factory=list)
    headings: list[str] = Field(default_factory=list)
    paragraphs: list[str] = Field(default_factory=list)
    images: list[str] = Field(default_factory=list)
    image_titles: dict[str, str] = Field(default_factory=dict)  # visuel → titre (légende, texte alternatif)
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    addresses: list[str] = Field(default_factory=list)  # adresses postales publiées par le site
    social_links: dict[str, str] = Field(default_factory=dict)
    rss_feeds: list[str] = Field(default_factory=list)
    stylesheet_urls: list[str] = Field(default_factory=list)
    json_ld: list[dict[str, Any]] = Field(default_factory=list)
    internal_links: list[str] = Field(default_factory=list)
    legal_ids: list[str] = Field(default_factory=list)  # SIREN trouvés (SIRET/SIREN/RCS des mentions légales)


class OpenDataRecord(BaseModel):
    source_name: str
    source_url: str
    category: SourceCategory
    summary: str = ""
    structured_data: dict[str, Any] = Field(default_factory=dict)


class CollectedBundle(BaseModel):
    query_label: str
    primary_website: Optional[str] = None
    sources: list[CollectedSource] = Field(default_factory=list)
    pages: list[ExtractedPage] = Field(default_factory=list)
    rss_items: list[RSSItem] = Field(default_factory=list)
    youtube_videos: list[RSSItem] = Field(default_factory=list)
    events: list[EventRecord] = Field(default_factory=list)
    places: list[PlaceRecord] = Field(default_factory=list)
    open_data: list[OpenDataRecord] = Field(default_factory=list)
    press_articles: list[CollectedSource] = Field(default_factory=list)
    social_links: dict[str, str] = Field(default_factory=dict)
    contact_emails: list[str] = Field(default_factory=list)
    contact_phones: list[str] = Field(default_factory=list)
    addresses: list[str] = Field(default_factory=list)
    coordinates: Optional[dict[str, float]] = None  # {"lat": ..., "lng": ...}
    logo_candidates: list[str] = Field(default_factory=list)
    css_colors: list[str] = Field(default_factory=list)
    fonts: list[str] = Field(default_factory=list)
    images: list[str] = Field(default_factory=list)
    image_titles: dict[str, str] = Field(default_factory=dict)  # visuel → titre (légende, texte alternatif)
    products: list[dict[str, Any]] = Field(default_factory=list)  # catalogue e-commerce (src/collectors/shop.py)
    shop_platform: Optional[str] = None  # shopify, woocommerce, prestashop… (None = pas une boutique)
    shop_hints: list[str] = Field(default_factory=list)  # indices e-commerce relevés sur le site
    gemini_profile: Optional[dict[str, Any]] = None  # synthèse & métadonnées issues du collecteur Gemini
