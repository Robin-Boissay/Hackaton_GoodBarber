"""Garde-fous contre les homonymes et faux positifs des sources ouvertes.

Exemples réels évités :
- « A Muvrella Randonnées » → Wikipedia « Lac du Ceppu », API Adresse « La Randonnée 53970 Montigné-le-Brillant »
- « Corsica Ferries »       → API Adresse « La Feerie 37150 La Croix-en-Touraine »
- Google News « A Muvrella Randonnées » → articles généraux sur le GR20, sans rapport avec le client
"""

from __future__ import annotations

import re
from itertools import takewhile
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


# Adresse postale française : « 6 Cr Paoli, 20250 Corte », « 12 rue de la République 71300 Montceau-les-Mines »
FR_ADDRESS = re.compile(
    r"\b(\d{1,4}(?:\s?(?:bis|ter|b))?,?\s+[A-Za-zÀ-ÿ'’][A-Za-zÀ-ÿ0-9'’. -]{2,60}?),?\s+((?:0[1-9]|[1-8]\d|9[0-8]|2[AB])\d{3})"
    r"\s+([A-ZÀ-Ýa-zà-ÿ][A-Za-zÀ-ÿ'’ -]{1,40}[A-Za-zÀ-ÿ])\b"
)
POSTCODE = re.compile(r"\b((?:0[1-9]|[1-8]\d|9[0-8])\d{3})\b")

# Mots qui désignent un TYPE de commerce : un nom fait seulement de ces mots (« La Trattoria », « Le Café ») est
# porté par des centaines d'établissements. Il faut alors un indice de lieu pour reconnaître le bon.
GENERIC_BUSINESS_WORDS = {
    "restaurant", "trattoria", "pizzeria", "brasserie", "bistrot", "bistro", "cafe", "bar", "creperie", "auberge",
    "hotel", "boulangerie", "patisserie", "boucherie", "charcuterie", "epicerie", "fromagerie", "traiteur", "cave",
    "pharmacie", "garage", "salon", "coiffure", "coiffeur", "institut", "beaute", "spa", "fleuriste", "librairie",
    "boutique", "atelier", "cabinet", "camping", "gite", "chambre", "hote", "taverne", "osteria", "cantina",
    "snack", "kebab", "sushi", "burger", "grill", "comptoir", "marche", "pressing", "taxi", "ecole", "club",
    "plage", "paillote", "glacier", "tabac", "presse", "opticien", "immobilier", "agence", "residence",
}


def is_generic_name(name: str | None) -> bool:
    """« La trattoria », « Le Bistrot », « Pizzeria » : nom de catégorie plutôt que nom propre."""
    t = tokens(name)
    return bool(t) and t <= GENERIC_BUSINESS_WORDS


def find_addresses(text: str | None, limit: int = 3) -> list[str]:
    """Adresses postales françaises complètes (numéro, voie, code postal, commune) trouvées dans un texte."""
    out: list[str] = []
    for m in FR_ADDRESS.finditer(text or ""):
        street, cp, city = (" ".join(g.split()) for g in m.groups())
        words = city.split()  # « MONTCEAU-LES-MINES Site » : la commune s'arrête quand la casse change
        upper = words[0].isupper()
        city = " ".join([words[0], *[w for w in takewhile(
            lambda w: w.isupper() == upper and (upper or w[:1].isupper() or w in ("de", "la", "sur", "en", "les")),
            words[1:3])]])
        if re.search(r"\d{5}", street) or len(street.split()) > 9:
            continue
        addr = f"{street}, {cp} {city}"
        if addr not in out:
            out.append(addr)
        if len(out) >= limit:
            break
    return out


def postcode_of(text: str | None) -> str | None:
    m = POSTCODE.search(text or "")
    return m.group(1) if m else None


def same_place(addr_a: str | None, addr_b: str | None) -> bool | None:
    """Même département (2 premiers chiffres du code postal) ? None si l'un des deux n'a pas de code postal."""
    a, b = postcode_of(addr_a), postcode_of(addr_b)
    if not a or not b:
        return None
    return a[:2] == b[:2]
