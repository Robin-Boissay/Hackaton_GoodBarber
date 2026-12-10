"""Contrat JSON exact attendu par le binôme GoodBarber (MCP / API)."""

from __future__ import annotations

from typing import Literal, Optional, Union
from pydantic import BaseModel, Field

SectorType = Literal[
    "collectivite_tourisme",
    "restaurant",
    "ecommerce",
    "association",
    "media",
    "other_content",
]

ProvenanceTag = Literal["collected", "ai_generated"]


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


class GoodBarberIdentity(BaseModel):
    app_name: str = Field(max_length=30)
    sector: SectorType
    about_blocks: list[AboutBlock] = Field(default_factory=list)


class GoodBarberVisualIdentity(BaseModel):
    primary_hex: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    secondary_hex: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    palette: list[str] = Field(
        default_factory=list,
        description="Palette cohérente de 5 couleurs HEX : [primaire, secondaire, accent, fond, texte].",
    )
    logo_url: Optional[str] = None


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
    pin_color: str = Field(default="#1E3A8A", pattern=r"^#[0-9A-Fa-f]{6}$")
    provenance: ProvenanceTag
    source_url: Optional[str] = None
    blocks: list[ContentBlock] = Field(default_factory=list)


class GoodBarberPhoto(BaseModel):
    image: str
    title: str
    description: str = ""
    provenance: ProvenanceTag = "collected"


class GoodBarberContents(BaseModel):
    articles: list[GoodBarberArticle] = Field(default_factory=list)
    events: list[GoodBarberEvent] = Field(default_factory=list)
    places: list[GoodBarberPlace] = Field(default_factory=list)
    photos: list[GoodBarberPhoto] = Field(default_factory=list)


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
    schema_version: str = "1.0.0"
    execution_id: str
    identity: GoodBarberIdentity
    visual_identity: GoodBarberVisualIdentity
    contents: GoodBarberContents
    telemetry: GoodBarberTelemetry
