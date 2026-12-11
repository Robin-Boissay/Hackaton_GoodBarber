"""Titres lisibles pour l'app : les titres collectés sont souvent des titres d'onglet ou de publication.

« Mentions légales - Corsica Ferries » (page technique) → écartée
« Boutique ferries Corse - Corsica Ferries »            → « Boutique ferries Corse »
« Corsica Ferries - Réservez votre ferry Corse »        → « Réservez votre ferry Corse »
« COMPAREZ, EMBARQUEZ : »                                → « Comparez, embarquez »
« Une belle table… » + U+FE0F orphelin (emoji retiré)     → « Une belle table… »
« Page du site » (générique)                             → début du résumé

Sans dépendance : utilisé par ai_app_builder.py (nouveau constructeur) et testable seul.
"""
from __future__ import annotations

import re
from typing import Any

GENERIC_TITLES = {"page du site", "accueil", "home", "blog", "actualités", "actualites", "news", "page",
                  "sans titre", "untitled", "article", "publication", "post"}
# Pages utilitaires d'un site : sans intérêt comme contenu d'une app vitrine.
# Termes sans ambiguïté : reconnus n'importe où dans le titre (« Mentions légales - Corsica Ferries »).
_UTILITY_ANYWHERE = re.compile(
    r"\b(mentions l[ée]gales|politique de confidentialit[ée]|politique (des|de) cookies|gestion des cookies|"
    r"conditions g[ée]n[ée]rales|cgv|cgu|plan du site|sitemap|legal notice|privacy policy|"
    r"terms of (use|service)|page (introuvable|non trouv[ée]e)|erreur 404)\b", re.I)
# Mots courants (« Nos cookies maison », « Connexion wifi à bord ») : seulement s'ils sont tout le titre.
_UTILITY_ALONE = re.compile(
    r"^(cookies?|confidentialit[ée]|connexion|se connecter|mon compte|panier|404|login|cart|my account)$", re.I)


def is_utility_page(title: str | None) -> bool:
    """Mentions légales, panier, connexion… : page technique du site, pas un contenu pour l'app."""
    raw = re.sub(r"\s+", " ", str(title or "")).strip()
    head = _SEP.split(raw)[0].strip(" :;,.!") if raw else ""
    return bool(_UTILITY_ANYWHERE.search(raw) or _UTILITY_ALONE.match(head))


_SEP = re.compile(r"\s+[-|–—•·]\s+")
# U+FE0F (sélecteur de présentation emoji) resté seul quand l'emoji a été retiré par la collecte
_ORPHAN_VS16 = re.compile(r"(?<![\u2190-\u2BFF\u3000-\u303F\U0001F000-\U0001FAFF\u00A9\u00AE\u203C-\u3299])\ufe0f")
_MAX = 90


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w{3,}", text.lower()))


def _is_brand(part: str, brand: set[str]) -> bool:
    """Le segment n'est (presque) que le nom de l'app : « Corsica Ferries », « Corsica Ferries officiel »."""
    w = _words(part)
    return bool(w) and bool(brand) and len(w & brand) >= max(1, len(w) - 1) and len(w & brand) >= min(2, len(brand))


def _sentence_case(text: str, context: str = "") -> str:
    """Titre crié (« ESCAPADE À NICE ») → « Escapade à Nice » : les noms propres reprennent la majuscule
    qu'ils ont dans le résumé."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 6 or sum(c.isupper() for c in letters) / len(letters) < 0.7:
        return text
    proper = {w.lower(): w for w in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-ZÀ-Ý][a-zà-ÿ]{2,}\b", context or "")}
    low = re.sub(r"\b\w+\b", lambda m: proper.get(m.group(0), m.group(0)), text.lower())
    return low[:1].upper() + low[1:]


def _from_summary(summary: str | None) -> str:
    s = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", summary or "")).strip()
    first = re.split(r"(?<=[.!?])\s", s)[0]
    if len(first) > 70:
        first = first[:70].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    # trop court, ou que des coordonnées (téléphone) : inexploitable
    if len(first) < 20 or re.search(r"\d{2}[ .]?\d{2}[ .]?\d{2}[ .]?\d{2}", first):
        return ""
    return first


def tidy_title(title: str | None, app_name: str = "", summary: str | None = None) -> str:
    """Titre nettoyé, ou "" s'il n'y a rien d'exploitable."""
    t = _ORPHAN_VS16.sub("", re.sub(r"\s+", " ", str(title or ""))).strip()
    brand = _words(app_name)
    parts = [p for p in _SEP.split(t) if p.strip()]
    if len(parts) > 1:
        kept = [p for p in parts if not _is_brand(p, brand)]
        # suffixe SEO d'onglet : « Tarifs - randonnée Corse A Muvrella » (le nom de l'app y figure)
        while len(kept) > 1 and _words(kept[-1]) & brand:
            kept.pop()
        t = " - ".join(kept) if kept else parts[0]
    t = t.strip(" \t:;,|-–—•·").strip()
    t = _sentence_case(t, re.sub(r"<[^>]+>", " ", summary or ""))
    if t.lower() in GENERIC_TITLES or len(re.sub(r"\W", "", t)) < 3 or _is_brand(t, brand) and summary:
        t = _from_summary(summary) or ("" if t.lower() in GENERIC_TITLES else t)
    if len(t) > _MAX:
        t = t[:_MAX].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    t = re.sub(r" ([!?:;»])", "\u00a0\\1", t)  # espace insécable : « ! » jamais seul en début de ligne
    return t[:1].upper() + t[1:]


def tidy_contents(contents: dict[str, list[dict[str, Any]]], app_name: str) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    """Nettoie les titres de chaque rubrique ; écarte pages utilitaires, titres vides et doublons.

    Les photos gardent leur place même sans titre (le titre d'une photo est facultatif).
    """
    out: dict[str, list[dict[str, Any]]] = {}
    notes: list[str] = []
    for key, items in (contents or {}).items():
        if not isinstance(items, list):
            out[key] = items
            continue
        kept, seen, fixed, dropped = [], set(), 0, []
        for it in items:
            if not isinstance(it, dict):
                continue
            raw = str(it.get("title") or "")
            if key != "photos" and is_utility_page(raw):
                dropped.append(raw)
                continue
            t = tidy_title(raw, app_name, it.get("summary") or it.get("description"))
            if key != "photos":
                if not t or t.lower() in seen:
                    dropped.append(raw)
                    continue
                seen.add(t.lower())
            fixed += t != raw
            kept.append({**it, "title": t})
        out[key] = kept
        if fixed or dropped:
            notes.append(f"{key} : {fixed} titre(s) reformulé(s), {len(dropped)} écarté(s)"
                         + (f" ({', '.join(d[:40] for d in dropped[:4])})" if dropped else ""))
    return out, notes
