"""Outils couleur partagés (identité rapide et enrichissement)."""

from __future__ import annotations

import colorsys


def _rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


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
