"""Extraction et proposition d'identité visuelle (logo, palette, contraste WCAG, typo)."""

from __future__ import annotations

import io
from typing import Optional
from urllib.parse import quote_plus

import httpx
from PIL import Image

from src.models.blueprint import Provenance, VisualIdentity
from src.models.collected import CollectedBundle
from src.models.input import EntityType

SECTOR_FALLBACK_PALETTES: dict[EntityType, tuple[str, str, str, str]] = {
    # (primary, secondary, background, font)
    "collectivite": ("#1B4965", "#5FA8D3", "#FFFFFF", "Marianne / Inter"),
    "entreprise": ("#0F4C5C", "#E36414", "#FFFFFF", "Plus Jakarta Sans"),
    "association": ("#2D6A4F", "#F4A261", "#FFFFFF", "Nunito"),
    "personnalite": ("#1E293B", "#D97706", "#FFFFFF", "Playfair Display"),
    "autre": ("#2563EB", "#0EA5E9", "#FFFFFF", "Inter"),
}


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}".upper()


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def wcag_contrast_ratio(hex1: str, hex2: str) -> float:
    """Calcule le ratio de contraste WCAG 2.1 entre deux couleurs hexadécimales."""
    l1 = _relative_luminance(hex_to_rgb(hex1))
    l2 = _relative_luminance(hex_to_rgb(hex2))
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def _is_neutral(rgb: tuple[int, int, int]) -> bool:
    r, g, b = rgb
    if max(r, g, b) < 28 or min(r, g, b) > 230:
        return True
    if max(r, g, b) - min(r, g, b) < 18:
        return True
    return False


def extract_colors_from_image_bytes(image_bytes: bytes, max_colors: int = 4) -> list[str]:
    """Extrait les couleurs dominantes non neutres d'une image (logo) via Pillow."""
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            rgba = img.convert("RGBA")
            rgba.thumbnail((128, 128))
            # Filtrer les pixels transparents
            pixel_iter = rgba.get_flattened_data() if hasattr(rgba, "get_flattened_data") else rgba.getdata()
            opaque_pixels = [
                (r, g, b)
                for (r, g, b, a) in pixel_iter
                if a > 128 and not _is_neutral((r, g, b))
            ]
            if not opaque_pixels:
                return []
            rgb_img = Image.new("RGB", (len(opaque_pixels), 1))
            rgb_img.putdata(opaque_pixels)
            quantized = rgb_img.quantize(colors=min(max_colors + 2, 8))
            palette = quantized.getpalette() or []
            counts = sorted(quantized.getcolors() or [], reverse=True)
            colors: list[str] = []
            for _, idx in counts:
                r, g, b = palette[idx * 3 : idx * 3 + 3]
                if not _is_neutral((r, g, b)):
                    hx = rgb_to_hex((r, g, b))
                    if hx not in colors:
                        colors.append(hx)
                if len(colors) >= max_colors:
                    break
            return colors
    except Exception:
        return []


async def _fetch_valid_logo(
    candidates: list[str], client: Optional[httpx.AsyncClient]
) -> tuple[Optional[str], Optional[bytes]]:
    if not candidates or client is None:
        return (candidates[0] if candidates else None), None
    for url in candidates[:4]:
        try:
            resp = await client.get(url, follow_redirects=True)
            if resp.status_code == 200 and "image" in resp.headers.get("content-type", "").lower():
                return url, resp.content
        except Exception:
            continue
    return None, None


async def build_visual_identity(
    bundle: CollectedBundle,
    entity_type: EntityType,
    client: Optional[httpx.AsyncClient] = None,
) -> VisualIdentity:
    """Construit l'identité visuelle (extraite si possible, sinon générée et taggée explicitement)."""
    logo_url, logo_bytes = await _fetch_valid_logo(bundle.logo_candidates, client)
    icon_url = logo_url or (bundle.images[0] if bundle.images else None)

    extracted_colors: list[str] = []
    color_sources: list[str] = []

    # 1. Priorité au logo officiel (couleurs dominantes extraites via Pillow)
    if logo_bytes:
        logo_colors = extract_colors_from_image_bytes(logo_bytes)
        for lc in logo_colors:
            if lc not in extracted_colors:
                extracted_colors.append(lc)
        if logo_colors and logo_url:
            color_sources.append(logo_url)

    # 2. Complément via manifest.json / theme-color / CSS du site
    for c in bundle.css_colors:
        cu = c.upper()
        if cu not in extracted_colors:
            extracted_colors.append(cu)
    if bundle.css_colors and bundle.primary_website and bundle.primary_website not in color_sources:
        color_sources.append(bundle.primary_website)

    fb_primary, fb_secondary, fb_bg, fb_font = SECTOR_FALLBACK_PALETTES[entity_type]
    font = bundle.fonts[0] if bundle.fonts else fb_font

    if extracted_colors:
        primary = extracted_colors[0]
        secondary = extracted_colors[1] if len(extracted_colors) > 1 else fb_secondary
        origin = "collected" if color_sources else "hybrid"
        note = "Palette extraite automatiquement depuis les feuilles CSS et/ou le logo officiel."
    else:
        primary = fb_primary
        secondary = fb_secondary
        origin = "generated"
        note = f"Aucune palette exploitable détectée : palette harmonieuse générée pour le profil '{entity_type}'."

    bg = fb_bg
    text_color = "#111827"
    contrast = wcag_contrast_ratio(primary, bg)

    # Si aucun logo officiel n'a été trouvé, proposer un monogramme PNG propre aux couleurs de la marque
    if not logo_url:
        bg_hex_clean = primary.lstrip("#")
        monogram_url = (
            f"https://ui-avatars.com/api/?name={quote_plus(bundle.query_label[:30])}"
            f"&background={bg_hex_clean}&color=ffffff&size=512&bold=true&format=png"
        )
        logo_url = monogram_url
        if not icon_url:
            icon_url = monogram_url
        note = f"{note} Logo monogramme provisoire généré automatiquement (remplaçable par le logo officiel)."

    return VisualIdentity(
        primary_color=primary,
        secondary_color=secondary,
        background_color=bg,
        text_color=text_color,
        contrast_ratio_primary_on_bg=contrast,
        logo_url=logo_url,
        icon_url=icon_url,
        font_suggestion=font,
        provenance=Provenance(
            origin=origin,
            source_urls=color_sources,
            source_types=["website", "logo"] if color_sources else ["branding_generator"],
            note=note,
        ),
    )
