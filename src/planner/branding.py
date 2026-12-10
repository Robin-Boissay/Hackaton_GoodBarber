"""Extraction et proposition d'identité visuelle (logo, palette, contraste WCAG, typo)."""

from __future__ import annotations

import re

import io
from typing import Optional
from urllib.parse import quote_plus

import httpx

from src.utils.colors import build_coherent_palette, svg_colors
from PIL import Image

from src.models.blueprint import Provenance, VisualIdentity
from src.models.collected import CollectedBundle
from src.models.input import EntityType

SECTOR_FALLBACK_PALETTES: dict[EntityType, tuple[str, str, str, str]] = {
    # (primary, secondary, background, font)
    "collectivite": ("#1B4965", "#5FA8D3", "#F4F8FB", "Marianne / Inter"),
    "entreprise": ("#0F4C5C", "#E36414", "#F5F7FB", "Plus Jakarta Sans"),
    "association": ("#2D6A4F", "#E76F51", "#F5FAF7", "Nunito"),
    "personnalite": ("#1E293B", "#D97706", "#FAF9F6", "Playfair Display"),
    "autre": ("#2563EB", "#0D9488", "#F8FAFC", "Inter"),
}


def _branding_context_text(bundle: CollectedBundle) -> str:
    """Assemble le contexte textuel + NAF pour détecter le thème visuel le plus cohérent."""
    parts: list[str] = [bundle.query_label]
    for p in bundle.pages[:2]:
        if p.title:
            parts.append(p.title)
        if p.meta_description:
            parts.append(p.meta_description)
    for rec in bundle.open_data[:3]:
        naf = rec.structured_data.get("activite_principale")
        if naf:
            parts.append(f"naf:{naf}")
        if rec.summary:
            parts.append(rec.summary[:160])
    return " ".join(parts)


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
    """Extrait les couleurs dominantes non neutres d'une image (logo) via Pillow ; les SVG sont lus comme du texte."""
    if image_bytes.lstrip()[:5] in (b"<?xml", b"<svg ") or b"<svg" in image_bytes[:2000]:
        return svg_colors(image_bytes, max_colors)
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


ICON_HINTS = ("android-chrome", "apple-touch", "favicon", "mstile", "/icon", "icon-", "-icon", "manifest")
PARTNER_HINTS = ("partenaire", "partner", "sponsor", "label", "badge", "award", "tripadvisor", "lonely")


def rank_logo_candidates(candidates: list[str]) -> tuple[list[str], list[str]]:
    """(logos, icônes) : le logo de l'en-tête passe avant les icônes d'application et les logos partenaires.
    Ex. Corsica Ferries : « corsica-logo_fr.png » (logo bleu marine) avant « android-chrome-512x512.png »."""
    icons = [c for c in candidates if any(h in c.lower() for h in ICON_HINTS)]
    others = [c for c in candidates if c not in icons]

    def score(url: str) -> int:
        u = url.lower()
        return (2 if "logo" in u else 1) - (2 if any(h in u for h in PARTNER_HINTS) else 0)
    logos = sorted(others, key=score, reverse=True)  # tri stable : l'ordre de la page est conservé à score égal
    return logos + icons, icons


async def build_visual_identity(
    bundle: CollectedBundle,
    entity_type: EntityType,
    client: Optional[httpx.AsyncClient] = None,
) -> VisualIdentity:
    """Construit l'identité visuelle (extraite si possible, sinon générée et taggée explicitement)."""
    ranked, icons = rank_logo_candidates(bundle.logo_candidates)
    logo_url, logo_bytes = await _fetch_valid_logo(ranked, client)
    icon_url = (icons[0] if icons else None) or logo_url or (bundle.images[0] if bundle.images else None)

    extracted_colors: list[str] = []
    color_sources: list[str] = []

    # 0. Couleur de thème déclarée par le site (<meta name="theme-color">) : choix explicite de la marque
    for p in bundle.pages:
        if p.theme_color and re.fullmatch(r"#[0-9a-fA-F]{6}", p.theme_color.strip()):
            tc = p.theme_color.strip().upper()
            if tc not in extracted_colors:
                extracted_colors.append(tc)
                color_sources.append(p.url)

    # 1. Puis le logo officiel (couleurs dominantes extraites via Pillow)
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

    context_text = _branding_context_text(bundle)
    pal = build_coherent_palette(
        extracted_colors,
        entity_type=entity_type,
        context_text=context_text,
    )
    font = bundle.fonts[0] if bundle.fonts else pal.font_suggestion

    primary = pal.primary
    secondary = pal.secondary
    accent = pal.accent
    bg = pal.background
    text_color = pal.text

    if pal.strategy == "theme":
        origin = "generated"
        note = (
            f"Aucune couleur exploitable détectée : palette cohérente de 5 couleurs générée "
            f"pour le thème « {pal.theme_label} »."
        )
    elif pal.strategy == "completed":
        origin = "collected" if color_sources else "hybrid"
        note = (
            f"{pal.scraped_count} couleur(s) extraite(s) (CSS/logo) et complétée(s) harmonieusement "
            f"en palette cohérente de 5 couleurs."
        )
    else:
        origin = "collected" if color_sources else "hybrid"
        note = "Palette complète de 5 couleurs extraite automatiquement depuis le site et/ou le logo officiel."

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
        accent_color=accent,
        background_color=bg,
        text_color=text_color,
        palette=pal.colors,
        palette_strategy=pal.strategy,
        palette_theme=pal.theme_label,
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
