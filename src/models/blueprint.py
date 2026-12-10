"""Contrat JSON pivot AppBlueprint — sortie standardisée du binôme Data pour le binôme GoodBarber."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator

from src.models.input import EntityType


class Provenance(BaseModel):
    """Distingue explicitement les informations collectées des contenus générés."""

    origin: Literal["collected", "generated", "hybrid"]
    source_urls: list[str] = Field(default_factory=list)
    source_types: list[str] = Field(default_factory=list)
    note: Optional[str] = None

    @model_validator(mode="after")
    def validate_collected_has_sources(self) -> "Provenance":
        if self.origin == "collected" and not self.source_urls:
            raise ValueError(
                "Une donnée marquée 'collected' doit obligatoirement référencer au moins une URL source."
            )
        return self


class ContentItem(BaseModel):
    title: str
    summary: Optional[str] = None
    body: str
    image_url: Optional[str] = None
    date_iso: Optional[str] = None
    end_date_iso: Optional[str] = None
    location: Optional[dict[str, str | float]] = None
    external_url: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    provenance: Provenance


SectionType = Literal[
    "home",
    "articles",
    "events",
    "videos",
    "about",
    "map",
    "catalog",
    "social",
    "contact",
]


class AppSection(BaseModel):
    id: str
    title: str
    section_type: SectionType
    goodbarber_suggested_type: str = Field(
        default="cms_articles",
        description="Type de rubrique GoodBarber recommandé (facilite le mapping MCP/API).",
    )
    rationale: str = Field(
        description="Justification de la pertinence de cette rubrique pour l'activité et ses publics."
    )
    items: list[ContentItem] = Field(default_factory=list)
    provenance: Provenance


class VisualIdentity(BaseModel):
    primary_color: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    secondary_color: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    accent_color: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    background_color: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    text_color: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    palette: list[str] = Field(
        default_factory=list,
        description="Palette cohérente de 5 couleurs HEX : [primaire, secondaire, accent, fond, texte].",
    )
    palette_strategy: Optional[Literal["collected", "completed", "theme"]] = None
    palette_theme: Optional[str] = None
    contrast_ratio_primary_on_bg: Optional[float] = None
    logo_url: Optional[str] = None
    icon_url: Optional[str] = None
    font_suggestion: Optional[str] = None
    # Complétés par l'enrichissement (DA mesurée sur le site affiché) ; absents en mode rapide
    body_font: Optional[str] = None
    heading_font_weight: Optional[int] = None
    header_style: Optional[Literal["light", "dark", "brand"]] = None
    header_bg: Optional[str] = None
    header_text: Optional[str] = None
    header_font_weight: Optional[int] = None
    button_bg: Optional[str] = None
    button_text: Optional[str] = None
    button_radius_px: Optional[int] = None
    link_color: Optional[str] = None
    cover_image_url: Optional[str] = None
    screenshot_path: Optional[str] = None  # relatif au dossier d'enrichissement
    provenance: Provenance


class GenerationMetrics(BaseModel):
    duration_by_step_sec: dict[str, float] = Field(default_factory=dict)
    total_duration_sec: float = 0.0
    llm_provider: str = "none"
    llm_model: str = "heuristic-fallback"
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    sources_discovered: list[str] = Field(default_factory=list)
    sources_succeeded: list[str] = Field(default_factory=list)
    sources_failed: list[str] = Field(default_factory=list)
    collected_items_count: int = 0
    generated_items_count: int = 0
    hybrid_items_count: int = 0
    data_richness: Literal["rich", "partial", "empty"] = "partial"
    recommended_human_questions: list[str] = Field(default_factory=list)
    human_interventions: list[str] = Field(default_factory=list)


class VerificationAction(BaseModel):
    target: str  # article | event | place | photo | social | identity
    item_label: str
    action: Literal["removed", "updated", "flagged"]
    reason: str


class VerificationReport(BaseModel):
    ran: bool = False
    relevance_score: Optional[int] = Field(default=None, ge=0, le=100)
    summary: str = ""
    actions: list[VerificationAction] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class AppBlueprint(BaseModel):
    schema_version: str = "1.0.0"
    enrichment: Literal["none", "done", "failed"] = "none"
    app_name: str
    entity_type: EntityType
    suggested_sector: Optional[str] = None
    tagline: str
    activity_summary: str
    target_audiences: list[str]
    tone: str
    language: str = "fr"
    contact: dict[str, Optional[str]] = Field(default_factory=dict)
    social_links: dict[str, str] = Field(default_factory=dict)
    visual_identity: VisualIdentity
    sections: list[AppSection]
    metrics: GenerationMetrics
    verification: Optional[VerificationReport] = None

    def recount_provenance(self) -> None:
        """Recalcule les compteurs collecté / généré / hybride sur tous les items."""
        collected = 0
        generated = 0
        hybrid = 0
        for section in self.sections:
            for item in section.items:
                if item.provenance.origin == "collected":
                    collected += 1
                elif item.provenance.origin == "generated":
                    generated += 1
                else:
                    hybrid += 1
        self.metrics.collected_items_count = collected
        self.metrics.generated_items_count = generated
        self.metrics.hybrid_items_count = hybrid
