"""Tests unitaires de l'extraction de couleurs sur image (Pillow), contraste WCAG et fallback."""

from __future__ import annotations

import io
import pytest
from PIL import Image

from src.models.collected import CollectedBundle, ExtractedPage
from src.planner.branding import (
    build_visual_identity,
    extract_colors_from_image_bytes,
    wcag_contrast_ratio,
)
from src.utils.colors import build_coherent_palette, contrast, distance


def test_extract_colors_from_generated_png() -> None:
    img = Image.new("RGBA", (64, 64), (27, 73, 101, 255))  # #1B4965
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    colors = extract_colors_from_image_bytes(buf.getvalue())
    assert colors
    assert colors[0] == "#1B4965"


def test_wcag_contrast_ratio() -> None:
    assert wcag_contrast_ratio("#000000", "#FFFFFF") == 21.0
    assert wcag_contrast_ratio("#1B4965", "#FFFFFF") > 7.0


@pytest.mark.asyncio
async def test_visual_identity_fallback_marked_generated() -> None:
    empty_bundle = CollectedBundle(query_label="Association Test")
    vi = await build_visual_identity(empty_bundle, "association", client=None)
    assert vi.provenance.origin == "generated"
    assert vi.primary_color.startswith("#")
    assert vi.contrast_ratio_primary_on_bg is not None
    assert len(vi.palette) == 5
    assert vi.palette_strategy == "theme"
    assert vi.palette[0] == vi.primary_color
    assert vi.palette[1] == vi.secondary_color


@pytest.mark.asyncio
async def test_visual_identity_theme_palette_adapts_to_detected_theme() -> None:
    resto = CollectedBundle(query_label="La Trattoria — Restaurant italien")
    vi_resto = await build_visual_identity(resto, "entreprise", client=None)
    mer = CollectedBundle(query_label="Corsica Ferries — Compagnie maritime")
    vi_mer = await build_visual_identity(mer, "entreprise", client=None)

    assert len(vi_resto.palette) == 5
    assert len(vi_mer.palette) == 5
    assert vi_resto.palette_strategy == "theme"
    assert vi_mer.palette_strategy == "theme"
    assert vi_resto.palette_theme != vi_mer.palette_theme
    assert vi_resto.primary_color != vi_mer.primary_color
    assert contrast(vi_resto.text_color, vi_resto.background_color) >= 7.0
    assert contrast(vi_mer.text_color, vi_mer.background_color) >= 7.0


@pytest.mark.asyncio
async def test_visual_identity_completes_2_or_3_scraped_colors_to_5() -> None:
    # 2 couleurs extraites -> complétées harmonieusement en 5 couleurs
    b2 = CollectedBundle(
        query_label="Ville de Corte",
        primary_website="https://mairie-corte.example",
        pages=[ExtractedPage(url="https://mairie-corte.example", title="Ville de Corte")],
        css_colors=["#1E3A8A", "#D97706"],
    )
    vi2 = await build_visual_identity(b2, "collectivite", client=None)
    assert vi2.palette_strategy == "completed"
    assert len(vi2.palette) == 5
    assert vi2.palette[0] == "#1E3A8A"
    assert vi2.palette[1] == "#D97706"
    assert len(set(vi2.palette)) == 5
    assert contrast(vi2.palette[4], vi2.palette[3]) >= 7.0

    # 3 couleurs extraites -> les 3 conservées + fond & texte harmonisés
    b3 = CollectedBundle(
        query_label="Ville de Corte",
        primary_website="https://mairie-corte.example",
        pages=[ExtractedPage(url="https://mairie-corte.example", title="Ville de Corte")],
        css_colors=["#1B4965", "#D97706", "#2D6A4F"],
    )
    vi3 = await build_visual_identity(b3, "collectivite", client=None)
    assert vi3.palette_strategy == "completed"
    assert len(vi3.palette) == 5
    assert vi3.palette[:3] == ["#1B4965", "#D97706", "#2D6A4F"]
    assert contrast(vi3.palette[4], vi3.palette[3]) >= 7.0


def test_coherent_palette_1_color_and_5_colors() -> None:
    p1 = build_coherent_palette(["#EF7E01"], entity_type="entreprise", context_text="Randonnée Corse")
    assert p1.strategy == "completed"
    assert len(p1.colors) == 5
    assert p1.primary == "#EF7E01"
    assert distance(p1.primary, p1.secondary) > 0.30
    assert contrast(p1.text, p1.background) >= 7.0

    p5 = build_coherent_palette(
        ["#1B4965", "#D97706", "#2D6A4F"],
        entity_type="collectivite",
        scraped_bg="#FAFBFD",
        scraped_text="#17202E",
    )
    assert p5.strategy == "collected"
    assert p5.scraped_count == 5
    assert p5.colors == ["#1B4965", "#D97706", "#2D6A4F", "#FAFBFD", "#17202E"]
