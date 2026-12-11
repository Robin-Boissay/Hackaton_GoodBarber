"""Contrat d'échange avec la création GoodBarber par MCP (format fourni par l'équipe, schema 1.1.0).

Référence : contracts/mcp_example.json (fourni par l'équipe). Les contraintes du modèle valident chaque export : un champ manquant,
trop long ou mal formé fait échouer la validation avant d'atteindre GoodBarber.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "1.1.0"
Sector = Literal["collectivite_tourisme", "restaurant", "ecommerce", "association", "media", "other_content"]
Provenance = Literal["collected", "ai_generated"]
SectionKey = Literal["articles", "events", "places", "photos"]
HEX = r"^#[0-9A-Fa-f]{6}$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)  # aucun champ hors contrat


def _aware(v: datetime) -> datetime:
    if v.tzinfo is None:
        raise ValueError("la date doit porter un fuseau horaire (ex. +01:00)")
    return v


def _image_ref(v: str) -> str:
    if not (v.startswith(("http://", "https://")) or v.startswith("data:image/")):
        raise ValueError("image : URL http(s) publique ou data URI attendue")
    return v


def _opt_hex(v: str | None, field_name: str) -> str | None:
    if v is not None and not re.fullmatch(HEX, v):
        raise ValueError(f"{field_name} : couleur HEX invalide ({v})")
    return v


class TextBlock(Strict):
    kind: Literal["text"]
    text: str = Field(min_length=1)


class AboutBlock(TextBlock):
    provenance: Provenance


class PhotoBlock(Strict):
    kind: Literal["photo"]
    image: str
    caption: str | None = None
    is_thumbnail: bool = False

    @field_validator("image")
    @classmethod
    def _img(cls, v: str) -> str:
        return _image_ref(v)


Block = TextBlock | PhotoBlock


class Contact(Strict):
    address: str | None = None
    phone: str | None = None
    email: str | None = None
    opening_hours: str | None = None


class SocialLink(Strict):
    """Réseau du client (extension optionnelle du contrat : bloc « Suivez-nous » du constructeur)."""

    name: str = Field(min_length=1)
    url: str = Field(pattern=r"^https?://")


class Identity(Strict):
    app_name: str = Field(min_length=1, max_length=30)
    sector: Sector
    tagline: str | None = None
    website: str | None = None
    contact: Contact = Field(default_factory=Contact)
    about_blocks: list[AboutBlock] = Field(min_length=1)
    social_links: list[SocialLink] = Field(default_factory=list)


class VisualHeader(Strict):
    background_hex: str | None = None
    text_hex: str | None = None
    font_weight: int | str | None = None

    @field_validator("background_hex", "text_hex")
    @classmethod
    def _hex(cls, v: str | None, info) -> str | None:
        return _opt_hex(v, f"header.{info.field_name}")


class VisualButtons(Strict):
    background_hex: str | None = None
    text_hex: str | None = None
    radius_px: int | None = Field(default=None, ge=0)

    @field_validator("background_hex", "text_hex")
    @classmethod
    def _hex(cls, v: str | None, info) -> str | None:
        return _opt_hex(v, f"buttons.{info.field_name}")


class VisualFonts(Strict):
    title: str | None = None
    title_weight: int | str | None = None
    body: str | None = None


class VisualIdentity(Strict):
    source: str | None = None
    logo_url: str | None = None
    primary_hex: str = Field(pattern=HEX)
    secondary_hex: str = Field(pattern=HEX)
    background_hex: str | None = None
    surface_hex: str | None = None
    text_primary_hex: str | None = None
    text_secondary_hex: str | None = None
    link_hex: str | None = None
    header: VisualHeader = Field(default_factory=VisualHeader)
    buttons: VisualButtons = Field(default_factory=VisualButtons)
    fonts: VisualFonts = Field(default_factory=VisualFonts)
    brand_colors: list[str] = Field(default_factory=list)

    @field_validator("background_hex", "surface_hex", "text_primary_hex", "text_secondary_hex", "link_hex")
    @classmethod
    def _hex(cls, v: str | None, info) -> str | None:
        return _opt_hex(v, info.field_name)

    @field_validator("brand_colors")
    @classmethod
    def _brand_colors(cls, v: list[str]) -> list[str]:
        for c in v:
            if not re.fullmatch(HEX, c):
                raise ValueError(f"brand_colors : couleur HEX invalide ({c})")
        return v

    @field_validator("logo_url")
    @classmethod
    def _logo(cls, v: str | None) -> str | None:
        if v is not None and not (v.startswith(("http://", "https://")) or v.startswith("data:image/")):
            raise ValueError("logo_url : URL http(s) publique ou data URI attendue")
        return v


class DesignOverridesPalette(Strict):
    primary: str | None = None
    accent: str | None = None
    background: str | None = None
    surface: str | None = None
    text: str | None = None
    text_muted: str | None = None

    @field_validator("primary", "accent", "background", "surface", "text", "text_muted")
    @classmethod
    def _hex(cls, v: str | None, info) -> str | None:
        return _opt_hex(v, f"design_overrides.palette.{info.field_name}")


class DesignOverridesFonts(Strict):
    title: str | None = None
    title_weight: int | str | None = None
    body: str | None = None


class SectionDesignOverride(Strict):
    title: str | None = None
    icon: str | None = None
    show_on_home: bool | None = None
    home_title: str | None = None
    list_template: str | None = None
    item_template: str | None = None
    home_template: str | None = None


class DesignOverrides(Strict):
    aide: str | None = Field(default=None, alias="_aide")
    ui_preset: str | None = None
    corner_radius: int | str | None = None
    app_name: str | None = None
    tagline: str | None = None
    about_title: str | None = None
    home_intro_title: str | None = None
    home_intro_text: str | None = None
    style_register: str | None = None
    menu_type: str | None = None
    menu_style: str | None = None
    header_layout: str | None = None
    button_shape: str | None = None
    palette: DesignOverridesPalette = Field(default_factory=DesignOverridesPalette)
    fonts: DesignOverridesFonts = Field(default_factory=DesignOverridesFonts)
    sections_order: list[str] | None = None
    sections: dict[SectionKey, SectionDesignOverride] = Field(default_factory=dict)


class _Content(Strict):
    title: str = Field(min_length=1, max_length=250)
    summary: str
    provenance: Provenance
    source_url: str = Field(min_length=1)
    blocks: list[Block] = Field(min_length=1)

    @field_validator("summary")
    @classmethod
    def _plain(cls, v: str) -> str:
        if re.search(r"<[a-zA-Z/][^>]*>", v):
            raise ValueError("summary : texte brut attendu (pas de HTML)")
        return v

    @model_validator(mode="after")
    def _one_thumbnail(self):
        if sum(1 for b in self.blocks if isinstance(b, PhotoBlock) and b.is_thumbnail) > 1:
            raise ValueError("une seule photo peut être is_thumbnail")
        return self


class Article(_Content):
    date: datetime

    @field_validator("date")
    @classmethod
    def _tz(cls, v: datetime) -> datetime:
        return _aware(v)


class Event(_Content):
    starts_at: datetime
    ends_at: datetime
    all_day: bool
    address: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _tz(cls, v: datetime) -> datetime:
        return _aware(v)

    @model_validator(mode="after")
    def _order(self):
        if self.ends_at < self.starts_at:
            raise ValueError("ends_at est avant starts_at")
        return self


class Place(_Content):
    address: str = Field(min_length=1)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    phone: str | None = None
    website: str | None = None
    pin_color: str = Field(pattern=HEX)


class Photo(Strict):
    image: str
    title: str = Field(min_length=1)
    description: str
    provenance: Provenance

    @field_validator("image")
    @classmethod
    def _img(cls, v: str) -> str:
        return _image_ref(v)


class Product(Strict):
    """Produit d'une boutique en ligne (optionnel : présent seulement pour les sites e-commerce)."""

    title: str = Field(min_length=1, max_length=250)
    summary: str = ""
    description: str = ""
    price: float | None = None
    compare_at_price: float | None = None
    currency: str | None = None
    images: list[str] = Field(default_factory=list)
    url: str | None = None
    brand: str | None = None
    category: str | None = None
    in_stock: bool | None = None
    provenance: Provenance
    source_url: str = Field(min_length=1)

    @field_validator("images")
    @classmethod
    def _imgs(cls, v: list[str]) -> list[str]:
        return [_image_ref(i) for i in v]


class Contents(Strict):
    articles: list[Article]
    events: list[Event]
    places: list[Place]
    photos: list[Photo]
    products: list[Product] = Field(default_factory=list)  # optionnel : omis du JSON quand vide


class SourceConsulted(Strict):
    type: str
    target: str
    status: Literal["success", "failed", "skipped"]  # skipped : source écartée volontairement (homonyme…)
    items_extracted: int = Field(ge=0)


class LLMUsage(Strict):
    model: str
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    estimated_cost_usd: float = Field(ge=0)


class Telemetry(Strict):
    sources_consulted: list[SourceConsulted]
    timings_seconds: dict[str, float]
    llm_usage: LLMUsage


class McpPayload(Strict):
    schema_version: Literal["1.1.0"]
    execution_id: str = Field(pattern=r"^run_\d{8}_[a-z0-9_]+$")
    identity: Identity
    visual_identity: VisualIdentity
    design_brief: str | None = None
    design_overrides: DesignOverrides | None = None
    contents: Contents
    telemetry: Telemetry


def _image_urls(p: McpPayload) -> list[str]:
    urls = [p.visual_identity.logo_url] if p.visual_identity.logo_url else []
    for a in p.contents.articles:
        urls += [b.image for b in a.blocks if isinstance(b, PhotoBlock)]
    urls += [ph.image for ph in p.contents.photos]
    return urls


def quality_warnings(p: McpPayload) -> list[str]:
    """Points valides au sens du contrat mais à signaler (l'app serait moins convaincante)."""
    w = []
    c = p.contents
    for name, items in (("articles", c.articles), ("events", c.events), ("places", c.places), ("photos", c.photos)):
        if not items:
            w.append(f"contents.{name} est vide : la rubrique correspondante sera vide ou absente")
    local = sorted({u for u in _image_urls(p) if "://localhost" in u or "://127.0.0.1" in u})
    if local:
        w.append(f"{len(local)} image(s) servies par ce poste ({local[0].split('/files/')[0]}) : GoodBarber ne pourra "
                 "pas les télécharger. Définir PUBLIC_BASE_URL avec l'adresse publique du serveur (tunnel, hébergement)")
    for i, a in enumerate(c.articles):
        if not any(isinstance(b, PhotoBlock) for b in a.blocks):
            w.append(f"articles[{i}] « {a.title[:40]} » n'a pas d'image")
        if len(a.blocks) > 10:
            w.append(f"articles[{i}] a {len(a.blocks)} blocs : content_add en accepte 10 par appel")
    for i, e in enumerate(c.events):
        if e.latitude == 0 and e.longitude == 0:
            w.append(f"events[{i}] « {e.title[:40]} » n'a pas de coordonnées (0,0)")
    gen = sum(1 for x in (*c.articles, *c.events, *c.places, *c.photos) if x.provenance == "ai_generated")
    if gen:
        w.append(f"{gen} contenu(s) marqué(s) ai_generated")
    return w
