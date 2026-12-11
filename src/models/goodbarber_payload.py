"""Contrat JSON exact attendu par le binôme GoodBarber (MCP / API, schema 1.1.0)."""

from __future__ import annotations

import json
from typing import Any, Literal, Optional, Union
from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.1.0"
HEX_PATTERN = r"^#[0-9A-Fa-f]{6}$"

DEFAULT_DESIGN_OVERRIDES_AIDE = (
    "Choix imposés (optionnel, null = automatique). "
    "Priorité : ce bloc > visual_identity (collecte) > Gemini. "
    "Valeurs : python ai_app_builder.py --list-styles"
)

SectorType = Literal[
    "collectivite_tourisme",
    "restaurant",
    "ecommerce",
    "association",
    "media",
    "other_content",
]

ProvenanceTag = Literal["collected", "ai_generated"]
SectionOverrideKey = Literal["articles", "events", "places", "photos"]


class TextBlock(BaseModel):
    """Bloc de texte d'un contenu : pas de champ provenance ici (le contrat le porte au niveau du contenu)."""

    kind: Literal["text"] = "text"
    text: str


class AboutBlock(TextBlock):
    """Bloc « À propos » : la provenance y est obligatoire (contrat de l'équipe)."""

    provenance: ProvenanceTag


class PhotoBlock(BaseModel):
    kind: Literal["photo"] = "photo"
    image: str
    caption: Optional[str] = None
    is_thumbnail: bool = False


ContentBlock = Union[PhotoBlock, TextBlock]


class GoodBarberContact(BaseModel):
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    opening_hours: Optional[str] = None


class SocialLink(BaseModel):
    """Lien vers un réseau (bloc « Suivez-nous » de la page de présentation)."""

    name: str
    url: str


class GoodBarberIdentity(BaseModel):
    app_name: str = Field(max_length=30)
    sector: SectorType
    tagline: Optional[str] = None
    website: Optional[str] = None
    contact: GoodBarberContact = Field(default_factory=GoodBarberContact)
    about_blocks: list[AboutBlock] = Field(default_factory=list)
    social_links: list[SocialLink] = Field(default_factory=list)


class VisualHeader(BaseModel):
    background_hex: Optional[str] = Field(default=None, pattern=HEX_PATTERN)
    text_hex: Optional[str] = Field(default=None, pattern=HEX_PATTERN)
    font_weight: Optional[Union[int, str]] = None


class VisualButtons(BaseModel):
    background_hex: Optional[str] = Field(default=None, pattern=HEX_PATTERN)
    text_hex: Optional[str] = Field(default=None, pattern=HEX_PATTERN)
    radius_px: Optional[int] = None


class VisualFonts(BaseModel):
    title: Optional[str] = None
    title_weight: Optional[Union[int, str]] = None
    body: Optional[str] = None


class GoodBarberVisualIdentity(BaseModel):
    source: Optional[str] = None
    logo_url: Optional[str] = None
    primary_hex: str = Field(pattern=HEX_PATTERN)
    secondary_hex: str = Field(pattern=HEX_PATTERN)
    background_hex: Optional[str] = Field(default=None, pattern=HEX_PATTERN)
    surface_hex: Optional[str] = Field(default=None, pattern=HEX_PATTERN)
    text_primary_hex: Optional[str] = Field(default=None, pattern=HEX_PATTERN)
    text_secondary_hex: Optional[str] = Field(default=None, pattern=HEX_PATTERN)
    link_hex: Optional[str] = Field(default=None, pattern=HEX_PATTERN)
    header: VisualHeader = Field(default_factory=VisualHeader)
    buttons: VisualButtons = Field(default_factory=VisualButtons)
    fonts: VisualFonts = Field(default_factory=VisualFonts)
    brand_colors: list[str] = Field(
        default_factory=list,
        description="Palette cohérente de 5 couleurs HEX : [primaire, secondaire, accent, fond, texte].",
    )


class DesignOverridesPalette(BaseModel):
    primary: Optional[str] = None
    accent: Optional[str] = None
    background: Optional[str] = None
    surface: Optional[str] = None
    text: Optional[str] = None
    text_muted: Optional[str] = None


class DesignOverridesFonts(BaseModel):
    title: Optional[str] = None
    title_weight: Optional[Union[int, str]] = None
    body: Optional[str] = None


class SectionDesignOverride(BaseModel):
    title: Optional[str] = None
    icon: Optional[str] = None
    show_on_home: Optional[bool] = None
    home_title: Optional[str] = None
    list_template: Optional[str] = None
    item_template: Optional[str] = None
    home_template: Optional[str] = None


def _default_section_overrides() -> dict[SectionOverrideKey, SectionDesignOverride]:
    return {
        "articles": SectionDesignOverride(),
        "places": SectionDesignOverride(),
        "photos": SectionDesignOverride(),
    }


class DesignOverrides(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    aide: Optional[str] = Field(default=DEFAULT_DESIGN_OVERRIDES_AIDE, alias="_aide")
    ui_preset: Optional[str] = None
    corner_radius: Optional[Union[int, str]] = None
    app_name: Optional[str] = None
    tagline: Optional[str] = None
    about_title: Optional[str] = None
    home_intro_title: Optional[str] = None
    home_intro_text: Optional[str] = None
    style_register: Optional[str] = None
    menu_type: Optional[str] = None
    menu_style: Optional[str] = None
    header_layout: Optional[str] = None
    button_shape: Optional[str] = None
    palette: DesignOverridesPalette = Field(default_factory=DesignOverridesPalette)
    fonts: DesignOverridesFonts = Field(default_factory=DesignOverridesFonts)
    sections_order: Optional[list[str]] = None
    sections: dict[SectionOverrideKey, SectionDesignOverride] = Field(default_factory=_default_section_overrides)


class GoodBarberArticle(BaseModel):
    title: str = Field(max_length=250)
    summary: str = ""
    date: Optional[str] = None
    provenance: ProvenanceTag
    source_url: Optional[str] = None
    blocks: list[ContentBlock] = Field(default_factory=list)


class GoodBarberEvent(BaseModel):
    title: str = Field(max_length=250)
    summary: str = ""
    starts_at: Optional[str] = None
    ends_at: Optional[str] = None
    all_day: bool = False
    address: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    provenance: ProvenanceTag
    source_url: Optional[str] = None
    blocks: list[ContentBlock] = Field(default_factory=list)


class GoodBarberPlace(BaseModel):
    title: str = Field(max_length=250)
    summary: str = ""
    address: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    pin_color: str = Field(default="#1E3A8A", pattern=HEX_PATTERN)
    provenance: ProvenanceTag
    source_url: Optional[str] = None
    blocks: list[ContentBlock] = Field(default_factory=list)


class GoodBarberPhoto(BaseModel):
    image: str
    title: str
    description: str = ""
    provenance: ProvenanceTag = "collected"


class GoodBarberProduct(BaseModel):
    """Produit d'une boutique en ligne (Shopify, WooCommerce, JSON-LD Product…)."""

    title: str = Field(max_length=250)
    summary: str = ""
    description: str = ""
    price: Optional[float] = None
    compare_at_price: Optional[float] = None
    currency: Optional[str] = None
    images: list[str] = Field(default_factory=list)
    url: Optional[str] = None
    brand: Optional[str] = None
    category: Optional[str] = None
    in_stock: Optional[bool] = None
    provenance: ProvenanceTag = "collected"
    source_url: Optional[str] = None


class GoodBarberContents(BaseModel):
    articles: list[GoodBarberArticle] = Field(default_factory=list)
    events: list[GoodBarberEvent] = Field(default_factory=list)
    places: list[GoodBarberPlace] = Field(default_factory=list)
    photos: list[GoodBarberPhoto] = Field(default_factory=list)
    products: list[GoodBarberProduct] = Field(default_factory=list)  # e-commerce uniquement


class SourceConsulted(BaseModel):
    type: str
    target: str
    status: Literal["success", "failed", "skipped"]
    items_extracted: int = 0


class LLMUsageTelemetry(BaseModel):
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: float = 0.0


class GoodBarberTelemetry(BaseModel):
    sources_consulted: list[SourceConsulted] = Field(default_factory=list)
    timings_seconds: dict[str, float] = Field(default_factory=dict)
    llm_usage: LLMUsageTelemetry


class GoodBarberPayload(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_version: str = SCHEMA_VERSION
    execution_id: str
    identity: GoodBarberIdentity
    visual_identity: GoodBarberVisualIdentity
    design_brief: Optional[str] = None
    design_overrides: DesignOverrides = Field(default_factory=DesignOverrides)
    contents: GoodBarberContents
    telemetry: GoodBarberTelemetry

    def _identity_dict(self) -> dict[str, Any]:
        data = self.identity.model_dump(by_alias=True, exclude_none=False)
        if not data.get("social_links"):
            data.pop("social_links", None)  # champ optionnel
        return data

    def _contents_dict(self) -> dict[str, Any]:
        data = self.contents.model_dump(by_alias=True, exclude_none=True)
        if not data.get("products"):
            data.pop("products", None)  # champ optionnel : absent pour les sites non e-commerce
        return data

    def to_mcp_dict(self) -> dict[str, Any]:
        """Sérialise au format MCP v1.1.0 exact : clés null conservées dans identity/visual_identity/design_overrides,
        champs optionnels absents omis dans contents (ex. website/caption non renseignés)."""
        return {
            "schema_version": self.schema_version,
            "execution_id": self.execution_id,
            "identity": self._identity_dict(),
            "visual_identity": self.visual_identity.model_dump(by_alias=True, exclude_none=False),
            "design_brief": self.design_brief,
            "design_overrides": self.design_overrides.model_dump(by_alias=True, exclude_none=False),
            "contents": self._contents_dict(),
            "telemetry": self.telemetry.model_dump(by_alias=True, exclude_none=True),
        }

    def to_mcp_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_mcp_dict(), ensure_ascii=False, indent=indent)
