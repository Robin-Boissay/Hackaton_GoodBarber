"""Garde-fous contre les homonymes et faux positifs des sources ouvertes.

Exemples réels évités :
- « A Muvrella Randonnées » → Wikipedia « Lac du Ceppu », API Adresse « La Randonnée 53970 Montigné-le-Brillant »
- « Corsica Ferries »       → API Adresse « La Feerie 37150 La Croix-en-Touraine »
- Google News « A Muvrella Randonnées » → articles généraux sur le GR20, sans rapport avec le client
"""

from __future__ import annotations

import re
import unicodedata

STOP = {
    "a", "u", "i", "di", "de", "la", "le", "les", "l", "du", "des", "et", "en", "d", "the", "of",
    "sarl", "sas", "sasu", "eurl", "sa", "sci", "association", "ville", "commune", "mairie",
}
SIRET = re.compile(r"\b(?:SIRET|SIREN|RCS)[^0-9]{0,15}(\d{3}\s?\d{3}\s?\d{3}(?:\s?\d{5})?)", re.I)


def tokens(text: str | None) -> set[str]:
    """Mots significatifs, sans accents ni pluriel simple (« Randonnées » → « randonnee »)."""
    s = unicodedata.normalize("NFKD", (text or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    out = set()
    for w in re.findall(r"[a-z0-9]+", s):
        if w in STOP or len(w) < 2:
            continue
        out.add(w[:-1] if len(w) > 4 and w.endswith("s") else w)
    return out


def same_entity(name: str | None, other: str | None, threshold: float = 0.6) -> bool:
    """Part des mots significatifs du nom recherché retrouvés dans l'autre libellé (plus de la moitié :
    pour un nom de deux mots, les deux ; « Randonnée » seul ne désigne pas « A Muvrella Randonnées »)."""
    a, b = tokens(name), tokens(other)
    return bool(a and b) and len(a & b) / len(a) >= threshold


def mentions_entity(name: str | None, text: str | None) -> bool:
    """Un article parle-t-il vraiment de l'entité ? Tous ses mots significatifs (2 sur 3 au-delà de 3 mots)."""
    a, b = tokens(name), tokens(text)
    if not a or not b:
        return False
    need = len(a) if len(a) <= 3 else max(2, round(len(a) * 0.67))
    return len(a & b) >= need


def siren_in_text(*texts: str) -> str | None:
    """Numéro SIREN (9 chiffres) tiré d'un SIRET/SIREN publié dans les mentions légales."""
    for t in texts:
        if t and (m := SIRET.search(t)):
            return re.sub(r"\s", "", m.group(1))[:9]
    return None


def sirens_in_text(text: str | None) -> list[str]:
    """Tous les SIREN cités (le site du client peut aussi citer celui de son agence web)."""
    return list(dict.fromkeys(re.sub(r"\s", "", m.group(1))[:9] for m in SIRET.finditer(text or "")))


def decode_cfemail(hexstr: str) -> str:
    """Adresse masquée par Cloudflare (data-cfemail) : 1er octet = clé XOR, comme le fait le navigateur."""
    try:
        key = int(hexstr[:2], 16)
        return "".join(chr(int(hexstr[i:i + 2], 16) ^ key) for i in range(2, len(hexstr), 2))
    except ValueError:
        return ""
