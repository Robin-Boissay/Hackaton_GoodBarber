"""Tests unitaires de l'extraction de couleurs sur image (Pillow), contraste WCAG et fallback."""

from __future__ import annotations

import io
import pytest
from PIL import Image

from src.models.collected import CollectedBundle
from src.planner.branding import (
    build_visual_identity,
    extract_colors_from_image_bytes,
    wcag_contrast_ratio,
)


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
