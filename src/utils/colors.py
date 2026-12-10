"""Outils couleur partagés : analyse, contraste WCAG et génération de palettes cohérentes de 5 couleurs."""

from __future__ import annotations

import colorsys
import re
from collections import Counter
from dataclasses import dataclass
from typing import Literal, Optional

HEX6_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
HEX_ANY_RE = re.compile(r"^#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$")


def normalize_hex(h: str | None) -> str | None:
    """Normalise un code couleur #RGB ou #RRGGBB en #RRGGBB majuscule, ou None si invalide."""
    if not h:
        return None
    s = h.strip()
    if not HEX_ANY_RE.fullmatch(s):
        return None
    if len(s) == 4:
        s = "#" + "".join(ch * 2 for ch in s[1:])
    return s.upper()


def _rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _rgb_to_hex(r: float, g: float, b: float) -> str:
    ri = max(0, min(255, round(r * 255)))
    gi = max(0, min(255, round(g * 255)))
    bi = max(0, min(255, round(b * 255)))
    return f"#{ri:02X}{gi:02X}{bi:02X}"


def hex_to_hls(h: str) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(*_rgb(h))


def hls_to_hex(hue: float, lightness: float, sat: float) -> str:
    r, g, b = colorsys.hls_to_rgb(hue % 1.0, max(0.0, min(1.0, lightness)), max(0.0, min(1.0, sat)))
    return _rgb_to_hex(r, g, b)


def saturation(h: str) -> float:
    return colorsys.rgb_to_hls(*_rgb(h))[2]


def luminance(h: str) -> float:
    def ch(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in _rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = sorted([luminance(a), luminance(b)], reverse=True)
    return (la + 0.05) / (lb + 0.05)


def distance(a: str, b: str) -> float:
    return sum((x - y) ** 2 for x, y in zip(_rgb(a), _rgb(b))) ** 0.5


def vivid(h: str) -> bool:
    """Couleur de marque possible : ni blanc, ni noir, ni gris."""
    return saturation(h) > 0.18 and 0.01 < luminance(h) < 0.9


def brand_pair(candidates: list[str]) -> tuple[str | None, str | None]:
    """Principale = 1re couleur vive ; accent = 1re couleur vive nettement différente."""
    vivid_ = [c.upper() for c in candidates if c and len(c) == 7 and vivid(c)]
    if not vivid_:
        return None, None
    primary = vivid_[0]
    accent = next((c for c in vivid_[1:] if distance(c, primary) > 0.3), None)  # deux bleus voisins ≠ accent
    return primary, accent


_SVG_HEX = re.compile(r"""(?:fill|stroke|stop-color|color)\s*[:=]\s*["']?\s*(#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3})\b""")


def svg_colors(data: bytes | str, n: int = 4) -> list[str]:
    """Couleurs d'un logo SVG (Pillow ne lit pas le SVG) : fill/stroke/stop-color, les plus fréquentes
    d'abord, sans les blancs, gris et noirs. Ex. logo EDF : orange #FF5E11 puis bleu #001A70."""
    text = data.decode("utf-8", "ignore") if isinstance(data, bytes) else data
    if "<svg" not in text[:2000]:
        return []
    found = []
    for h in _SVG_HEX.findall(text):
        h = h.upper()
        if len(h) == 4:
            h = "#" + "".join(ch * 2 for ch in h[1:])
        found.append(h)
    ranked = [c for c, _ in Counter(found).most_common() if saturation(c) > 0.18 and 0.01 < luminance(c) < 0.9]
    return ranked[:n]


# ------------------------------------------------------------------ Palettes de 5 couleurs par thème

# Ordre des 5 couleurs : (primaire, secondaire, accent, fond/surface, texte)
THEME_PALETTES: dict[str, tuple[str, tuple[str, str, str, str, str], str]] = {
    # clé: (libellé lisible, (primary, secondary, accent, background, text), police suggérée)
    "collectivite": (
        "Collectivité & Institution",
        ("#1B4965", "#5FA8D3", "#D97706", "#F4F8FB", "#0F1E2E"),
        "Marianne / Inter",
    ),
    "tourisme_mer": (
        "Maritime & Littoral",
        ("#0B4F6C", "#F26419", "#20A4F3", "#F3F8FB", "#0D1F2D"),
        "Plus Jakarta Sans",
    ),
    "tourisme_nature": (
        "Nature & Tourisme",
        ("#1E5631", "#D97706", "#3A7CA5", "#F6F8F5", "#16261C"),
        "Plus Jakarta Sans",
    ),
    "restaurant": (
        "Gastronomie & Restauration",
        ("#8C2F39", "#D97706", "#4F6D52", "#FDF8F5", "#23191B"),
        "Playfair Display",
    ),
    "brasserie_artisanat": (
        "Terroir & Artisanat",
        ("#6B3A24", "#D97706", "#2D6A4F", "#FBF7F2", "#1F1612"),
        "Plus Jakarta Sans",
    ),
    "ecommerce": (
        "Commerce & Boutique",
        ("#0F4C5C", "#E36414", "#2A9D8F", "#F8FAFC", "#17202E"),
        "Plus Jakarta Sans",
    ),
    "association": (
        "Association & Culture",
        ("#2D6A4F", "#E76F51", "#457B9D", "#F5FAF7", "#16241E"),
        "Nunito",
    ),
    "media": (
        "Média & Édition",
        ("#1D3557", "#E63946", "#457B9D", "#F8FAFC", "#111827"),
        "Merriweather",
    ),
    "personnalite": (
        "Créateur & Personnalité",
        ("#1E293B", "#D97706", "#64748B", "#FAF9F6", "#0F172A"),
        "Playfair Display",
    ),
    "entreprise": (
        "Entreprise & Services",
        ("#0F4C5C", "#E36414", "#3B82F6", "#F5F7FB", "#17202E"),
        "Plus Jakarta Sans",
    ),
    "autre": (
        "Moderne & Polyvalent",
        ("#2563EB", "#0D9488", "#F59E0B", "#F8FAFC", "#0F172A"),
        "Inter",
    ),
}

_THEME_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("restaurant", (
        "restaurant", "bistrot", "pizzeria", "trattoria", "brasserie-restaurant", "café", "caffe",
        "boulangerie", "pâtisserie", "patisserie", "gastronomie", "cuisine", "traiteur", "glacier",
        "table d'hôte", "naf:56", "naf:10.71",
    )),
    ("brasserie_artisanat", (
        "brasserie", "bière", "biere", "vignoble", "domaine viticole", "charcuterie", "fromagerie",
        "producteur", "miel", "huile d'olive", "artisanal", "artisanat", "terroir", "cave à vin",
    )),
    ("tourisme_mer", (
        "ferry", "ferries", "maritime", "bateau", "croisière", "croisiere", "plongée", "plongee",
        "nautique", "voile", "kayak", "plage", "port de plaisance", "naf:50.10", "naf:50.30",
    )),
    ("tourisme_nature", (
        "randonn", "montagne", "canyoning", "excursion", "sentier", "parc naturel", "camping",
        "gîte", "gite", "hôtel", "hotel", "séjour", "sejour", "office de tourisme", "tourisme",
        "patrimoine", "musée", "musee", "visite guid", "naf:55", "naf:79", "naf:93.19", "naf:91",
    )),
    ("media", (
        "journal", "média", "media", "radio", "presse", "magazine", "podcast", "blog",
        "télévision", "naf:58", "naf:59", "naf:60",
    )),
    ("ecommerce", (
        "boutique", "e-commerce", "ecommerce", "magasin", "shop", "vente en ligne",
        "prêt-à-porter", "naf:47", "naf:46",
    )),
    ("collectivite", (
        "mairie", "commune", "ville de", "collectivité", "collectivite", "communauté de communes",
        "préfecture", "université", "universite", "naf:84",
    )),
    ("association", (
        "association", "festival", "club ", "fondation", "collectif", "bénévole", "naf:94",
    )),
]


def detect_theme(entity_type: str = "autre", context_text: str = "") -> str:
    """Détermine la clé de thème visuel la plus pertinente d'après le contexte et le type d'entité."""
    blob = (context_text or "").lower()
    if entity_type == "collectivite":
        # Une collectivité reste sur la palette institutionnelle sauf si purement maritime/nature
        if any(k in blob for k in ("mairie", "commune", "ville de", "collectivité", "préfecture", "université")):
            return "collectivite"
    for theme_key, keywords in _THEME_RULES:
        if any(k in blob for k in keywords):
            return theme_key
    if entity_type in THEME_PALETTES:
        return entity_type
    return "autre"


def _hue_diff(h1: float, h2: float) -> float:
    d = abs((h1 % 1.0) - (h2 % 1.0))
    return min(d, 1.0 - d)


def _is_distinct(a: str, b: str, min_rgb_dist: float = 0.22) -> bool:
    """Deux couleurs sont visuellement distinctes si leur distance RGB suffit ou si leur teinte diffère nettement."""
    d = distance(a, b)
    if d >= min_rgb_dist:
        return True
    if d >= 0.14:
        ha, _, _ = hex_to_hls(a)
        hb, _, _ = hex_to_hls(b)
        return _hue_diff(ha, hb) >= 0.10  # >= 36° d'écart de teinte (ex. bleu marine vs vert forêt)
    return False


def _is_muddy_olive(h: float, l: float, s: float) -> bool:
    """Évite les jaunes-olives ternes peu flatteurs dans les palettes UI générées."""
    return 0.15 <= (h % 1.0) <= 0.26 and l < 0.56 and s > 0.30


def _harmonious_secondary(primary: str) -> str:
    """Génère une couleur secondaire complémentaire/split-complémentaire équilibrée pour `primary`."""
    h, l, s = hex_to_hls(primary)
    target_s = min(max(s, 0.48), 0.70)
    target_l = 0.46 if l < 0.44 else 0.36
    # Split-complémentaire (+150°, -150°) puis triadique (+120°) puis complémentaire (+180°)
    for shift in (150 / 360, -150 / 360, 120 / 360, -120 / 360, 180 / 360):
        cand_h = (h + shift) % 1.0
        if _is_muddy_olive(cand_h, target_l, target_s):
            continue
        cand = hls_to_hex(cand_h, target_l, target_s)
        if vivid(cand) and distance(cand, primary) > 0.32:
            return cand
    return hls_to_hex((h + 0.5) % 1.0, target_l, target_s)


def _harmonious_accent(primary: str, secondary: str) -> str:
    """Génère une 3e couleur (accent/tertiaire) harmonieuse et distincte de `primary` et `secondary`."""
    h1, l1, s1 = hex_to_hls(primary)
    h2, l2, s2 = hex_to_hls(secondary)
    dh = _hue_diff(h1, h2)
    soft_s = min(max((s1 + s2) * 0.42, 0.38), 0.62)

    candidates: list[tuple[float, float, float]] = []
    if dh >= 0.28:
        # Paire déjà contrastée : nuance analogue harmonieuse de la primaire (plus douce/claire ou plus profonde)
        bridge_l = 0.56 if l1 < 0.45 else 0.34
        candidates.extend([
            (h1 - 24 / 360, bridge_l, soft_s),
            (h1 + 24 / 360, bridge_l, soft_s),
            (h2 - 24 / 360, 0.52 if l2 < 0.45 else 0.35, soft_s),
            (h2 + 24 / 360, 0.52 if l2 < 0.45 else 0.35, soft_s),
            (h1, 0.62 if l1 < 0.45 else 0.28, soft_s),
        ])
    else:
        # Paire analogue : apporter un accent split-complémentaire / triadique équilibré
        diff = ((h2 - h1 + 0.5) % 1.0) - 0.5
        mid_h = (h1 + diff / 2.0) % 1.0
        pop_s = min(max(soft_s, 0.50), 0.68)
        candidates.extend([
            (mid_h + 150 / 360, 0.48, pop_s),
            (mid_h - 150 / 360, 0.48, pop_s),
            (mid_h + 120 / 360, 0.46, pop_s),
            (mid_h - 120 / 360, 0.46, pop_s),
            (mid_h + 180 / 360, 0.48, pop_s),
        ])

    for ch, cl, cs in candidates:
        if _is_muddy_olive(ch, cl, cs):
            continue
        cand = hls_to_hex(ch, cl, cs)
        if vivid(cand) and _is_distinct(cand, primary) and _is_distinct(cand, secondary):
            return cand
    # Dernier recours : teinte triadique équilibrée
    return hls_to_hex((h1 + 0.33) % 1.0, 0.50 if (l1 + l2) / 2 < 0.5 else 0.34, 0.52)


def _harmonious_background(primary: str, scraped_bg: str | None = None) -> str:
    """Fond cohérent : conserve `scraped_bg` si mesuré, sinon teinte très claire dérivée de `primary`."""
    norm = normalize_hex(scraped_bg)
    if norm:
        return norm
    h, _, s = hex_to_hls(primary)
    return hls_to_hex(h, 0.97, min(max(s * 0.30, 0.12), 0.26))


def _harmonious_text(primary: str, background: str, scraped_text: str | None = None) -> str:
    """Texte contrasté (WCAG >= 4.5) : conserve `scraped_text` s'il est lisible, sinon encre teintée."""
    norm = normalize_hex(scraped_text)
    if norm and contrast(norm, background) >= 4.5:
        return norm
    h, _, s = hex_to_hls(primary)
    if luminance(background) > 0.4:
        cand = hls_to_hex(h, 0.11, min(s * 0.32, 0.26))
        return cand if contrast(cand, background) >= 7.0 else "#111827"
    cand = hls_to_hex(h, 0.95, min(s * 0.18, 0.14))
    return cand if contrast(cand, background) >= 7.0 else "#F5F5F5"


@dataclass(frozen=True)
class CoherentPalette:
    """Palette cohérente de 5 couleurs prêtes à exporter et appliquer dans l'app."""

    primary: str
    secondary: str
    accent: str
    background: str
    text: str
    strategy: Literal["collected", "completed", "theme"]
    theme_key: str
    theme_label: str
    font_suggestion: str
    scraped_count: int

    @property
    def colors(self) -> list[str]:
        return [self.primary, self.secondary, self.accent, self.background, self.text]


def build_coherent_palette(
    scraped_colors: list[str] | None = None,
    *,
    entity_type: str = "autre",
    context_text: str = "",
    scraped_bg: Optional[str] = None,
    scraped_text: Optional[str] = None,
    primary_override: Optional[str] = None,
    secondary_override: Optional[str] = None,
) -> CoherentPalette:
    """Construit toujours une palette cohérente de 5 couleurs : [primaire, secondaire, accent, fond, texte].

    - 0 couleur collectée : propose la palette de 5 couleurs du thème détecté.
    - 1, 2 ou 3 couleurs collectées : conserve les couleurs de marque extraites et complète
      harmonieusement les emplacements manquants (théorie des couleurs HSL + contraste WCAG).
    - 3 couleurs de marque + fond + texte mesurés : conserve l'ensemble collecté (strategy='collected').
    """
    theme_key = detect_theme(entity_type, context_text)
    theme_label, theme_5, theme_font = THEME_PALETTES[theme_key]

    # Dédupliquer les couleurs vives collectées en préservant leur ordre de priorité
    vivid_pool: list[str] = []
    for raw in scraped_colors or []:
        c = normalize_hex(raw)
        if c and vivid(c) and c not in vivid_pool:
            vivid_pool.append(c)

    p_ovr = normalize_hex(primary_override)
    s_ovr = normalize_hex(secondary_override)

    # Cas 0 : aucune couleur vive collectée et aucun override -> palette complète du thème
    if not p_ovr and not vivid_pool:
        bg = normalize_hex(scraped_bg) or theme_5[3]
        txt = _harmonious_text(theme_5[0], bg, scraped_text) if scraped_bg else theme_5[4]
        return CoherentPalette(
            primary=theme_5[0],
            secondary=theme_5[1],
            accent=theme_5[2],
            background=bg,
            text=txt,
            strategy="theme",
            theme_key=theme_key,
            theme_label=theme_label,
            font_suggestion=theme_font,
            scraped_count=0,
        )

    used_scraped = 0

    # 1. Primaire
    if p_ovr:
        primary = p_ovr
        used_scraped += 1
    else:
        primary = vivid_pool[0]
        used_scraped += 1

    # 2. Secondaire (nettement distincte de la primaire : distance > 0.30)
    if s_ovr and distance(s_ovr, primary) > 0.15:
        secondary = s_ovr
        used_scraped += 1
    else:
        found_sec = next((c for c in vivid_pool if distance(c, primary) > 0.30), None)
        if found_sec:
            secondary = found_sec
            used_scraped += 1
        else:
            secondary = _harmonious_secondary(primary)

    # 3. Accent / Tertiaire (distincte de primary et secondary)
    found_acc = next(
        (c for c in vivid_pool if _is_distinct(c, primary) and _is_distinct(c, secondary)),
        None,
    )
    if found_acc:
        accent = found_acc
        used_scraped += 1
    else:
        accent = _harmonious_accent(primary, secondary)

    # 4. Fond / Surface
    norm_bg = normalize_hex(scraped_bg)
    if norm_bg:
        background = norm_bg
        used_scraped += 1
    else:
        background = _harmonious_background(primary)

    # 5. Texte / Neutre contrasté
    norm_txt = normalize_hex(scraped_text)
    if norm_txt and contrast(norm_txt, background) >= 4.5:
        text = norm_txt
        used_scraped += 1
    else:
        text = _harmonious_text(primary, background)

    strategy: Literal["collected", "completed", "theme"] = "collected" if used_scraped >= 5 else "completed"
    return CoherentPalette(
        primary=primary,
        secondary=secondary,
        accent=accent,
        background=background,
        text=text,
        strategy=strategy,
        theme_key=theme_key,
        theme_label=theme_label,
        font_suggestion=theme_font,
        scraped_count=used_scraped,
    )
