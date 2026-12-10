"""Données de l'enrichissement (passe lente, navigateur) : DA mesurée, réseaux sociaux, visuels sélectionnés."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class ColorSample(BaseModel):
    hex: str
    role: Literal["header", "button", "link", "heading", "accent"]
    weight: float  # importance cumulée (fréquence × poids du rôle)


class DesignSample(BaseModel):
    """Styles réellement appliqués, mesurés sur la page d'accueil rendue dans un navigateur."""

    url: str
    colors: list[ColorSample] = Field(default_factory=list)  # triées par poids décroissant
    header_bg: Optional[str] = None
    header_text: Optional[str] = None
    header_font_weight: Optional[int] = None
    body_bg: Optional[str] = None
    text_color: Optional[str] = None
    link_color: Optional[str] = None
    heading_font: Optional[str] = None
    heading_font_weight: Optional[int] = None
    body_font: Optional[str] = None
    button_bg: Optional[str] = None
    button_text: Optional[str] = None
    button_radius_px: Optional[int] = None
    screenshot: Optional[str] = None  # chemin relatif au dossier d'enrichissement
    screenshot_mobile: Optional[str] = None


class ImageCandidate(BaseModel):
    url: str
    source: Literal["site", "og", "hero", "instagram", "facebook", "rss", "wikipedia", "youtube"]
    width: int = 0
    height: int = 0
    alt: str = ""
    context: str = ""  # balise / classe englobante (header, footer, partenaires...)
    top: Optional[float] = None  # position verticale sur la page (px)
    local_path: Optional[str] = None  # copie locale : les URLs des CDN Instagram/Facebook expirent
    score: float = 0.0


class SocialPost(BaseModel):
    network: str
    url: str
    text: str = ""
    date: Optional[datetime] = None
    image: Optional[str] = None
    likes: Optional[int] = None


class SocialProfile(BaseModel):
    network: str
    url: str
    name: Optional[str] = None
    bio: Optional[str] = None
    followers: Optional[str] = None
    avatar: Optional[str] = None
    details: list[str] = Field(default_factory=list)  # encadré « Intro » Facebook : ville, tél., site…
    posts: list[SocialPost] = Field(default_factory=list)
    error: Optional[str] = None


class EnrichmentResult(BaseModel):
    website: Optional[str] = None
    design: Optional[DesignSample] = None
    logo_candidates: list[str] = Field(default_factory=list)  # logos vus sur la page affichée
    logo_colors: list[str] = Field(default_factory=list)  # couleurs dominantes vives du logo
    images: list[ImageCandidate] = Field(default_factory=list)  # sélectionnées, triées par score
    social: list[SocialProfile] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    timings: dict[str, float] = Field(default_factory=dict)
    out_dir: Optional[str] = None
