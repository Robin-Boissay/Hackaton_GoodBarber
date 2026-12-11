"""Pertinence des contenus envoyés à GoodBarber : règles déterministes, sans réseau.

Constats (voir NUIT_RAPPORT.md, tâche B) et règles :
- les pages de navigation du site (accueil, contact, présentation, boutique, réservation, check-in…)
  ne sont pas des actualités → écartées (leur contenu utile est déjà dans « À propos ») ;
- une rubrique lieux réduite à un seul « Nous trouver » est creuse → supprimée (l'adresse reste dans
  « À propos ») ;
- la galerie ne répète pas les images des actualités ni des vignettes de vidéos YouTube ;
- une même image n'illustre pas deux actualités.
Utilisé par ai_app_builder.py avant le plan ; testable seul.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import unquote, urlparse

# Segment d'adresse d'une page de navigation (sans accents, en minuscules)
_NAV_SEGMENT = re.compile(
    r"^(contact|contacts|nous-contacter|contactez-nous|presentation|a-propos|apropos|qui-sommes-nous|about|about-us|"
    r"boutique|shop|store|checkin|check-in|reservation|reservations|reserver|booking|mon-compte|compte|account|"
    r"panier|cart|acces|plan-d-acces|venir|nous-trouver|mentions-legales|recrutement|faq|index)(\.html?|\.php)?$")
_HOME_PATHS = {"", "/", "/index.html", "/index.php", "/accueil", "/home"}
_LANG = re.compile(r"^(fr|en|it|co|es|de|francais|english|italiano)$")
_GENERIC_PLACE = re.compile(r"^(nous trouver|adresse|notre adresse|contact|si[eè]ge|localisation|acc[eè]s|"
                            r"plan d.acc[eè]s|o[uù] nous trouver|our location|find us)$", re.I)
_VIDEO_THUMB = re.compile(r"(ytimg\.com|i\.vimeocdn\.com|/vi/[^/]+/(hq|mq|sd|maxres)default\.jpg)", re.I)


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _host(url: str | None) -> str:
    h = urlparse(str(url or "")).netloc.lower()
    return h[4:] if h.startswith("www.") else h


def image_key(url: Any) -> str:
    """Identité d'une image : adresse sans paramètres (une data URI est comparée en entier)."""
    u = str(url or "")
    return u if u.startswith("data:") else u.split("?")[0].replace("http:", "https:")


def is_video_thumbnail(url: Any) -> bool:
    return bool(_VIDEO_THUMB.search(str(url or "")))


def is_navigation_page(item: dict[str, Any], website: str | None, brand: str = "") -> bool:
    """Page d'accueil ou page de menu du site du client (pas une publication)."""
    if item.get("provenance") == "ai_generated":
        return False
    src = str(item.get("source_url") or "")
    if not src.startswith("http") or not website or _host(src) != _host(website):
        return False  # publication Instagram, YouTube, presse… : jamais une page de navigation
    path = _plain(unquote(urlparse(src).path)).rstrip("/")
    if path in _HOME_PATHS or path + "/" in _HOME_PATHS:
        return True
    segs = [s for s in path.split("/") if s and not _LANG.match(s)]
    if not segs:
        return True  # /fr/ : accueil dans une langue
    if len(segs) == 1 and brand:  # /fr/universita/ : rubrique au nom de la marque = page de présentation
        seg_words = set(re.findall(r"[a-z]{3,}", segs[0])) - {"html", "php"}
        if seg_words and seg_words <= set(re.findall(r"[a-z]{3,}", _plain(brand))):
            return True
    return bool(_NAV_SEGMENT.match(segs[-1]))


def curate(contents: dict[str, Any], website: str | None, brand: str = "") -> tuple[dict[str, Any], list[str]]:
    out = dict(contents or {})
    notes: list[str] = []

    arts = list(out.get("articles") or [])
    nav = [a for a in arts if isinstance(a, dict) and is_navigation_page(a, website, brand)]
    if nav and len(nav) < len(arts):  # jamais vider la rubrique entière
        out["articles"] = [a for a in arts if a not in nav]
        notes.append(f"actualités : {len(nav)} page(s) de navigation du site écartée(s) "
                     f"({', '.join(str(a.get('title', ''))[:30] for a in nav[:4])})")

    # texte de bienvenue rédigé par l'IA : son image est prise au hasard à la collecte (1re image du site :
    # badge, affiche avec texte recadrée…) → la 1re photo de la galerie, choisie par l'enrichissement
    # (graphismes et logos écartés), si elle existe
    arts = list(out.get("articles") or [])
    taken = {image_key(b.get("image")) for a in arts if a.get("provenance") != "ai_generated"
             for b in a.get("blocks") or [] if isinstance(b, dict) and b.get("kind") == "photo" and b.get("image")}
    gallery = [p.get("image") for p in out.get("photos") or [] if p.get("image") and not is_video_thumbnail(p.get("image"))
               and image_key(p.get("image")) not in taken]  # jamais la photo propre d'une actualité
    gallery.sort(key=lambda u: bool(re.search(r"(\.png|format=png)", str(u).split("?")[0], re.I)))  # PNG (badges) en dernier
    for i, a in enumerate(arts):
        if a.get("provenance") != "ai_generated" or not gallery:
            continue
        blocks = a.get("blocks") or []
        ph = next((b for b in blocks if isinstance(b, dict) and b.get("kind") == "photo" and b.get("image")), None)
        if ph and image_key(ph["image"]) != image_key(gallery[0]):
            arts[i] = {**a, "blocks": [{**b, "image": gallery[0]} if b is ph else b for b in blocks]}
            notes.append("bienvenue : image prise au hasard sur le site remplacée par la 1re photo de la galerie")
    if arts:
        out["articles"] = arts

    # une image n'illustre qu'une actualité (la première, la plus récente en tête du JSON)
    seen: set[str] = set()
    repeated = 0
    for key in ("articles", "events"):
        fixed = []
        for it in out.get(key) or []:
            blocks = it.get("blocks") or []
            imgs = [b for b in blocks if isinstance(b, dict) and b.get("kind") == "photo" and b.get("image")]
            dup = [b for b in imgs if image_key(b["image"]) in seen]
            seen |= {image_key(b["image"]) for b in imgs}
            if dup:
                repeated += 1
                it = {**it, "blocks": [b for b in blocks if b not in dup]}
            fixed.append(it)
        if fixed:
            out[key] = fixed
    if repeated:
        notes.append(f"{repeated} image(s) répétée(s) retirée(s) des actualités")

    places = out.get("places") or []
    generic = [p for p in places if _GENERIC_PLACE.match(str(p.get("title") or "").strip())]
    if generic and len(generic) == len(places) == 1:
        out["places"] = []
        notes.append("rubrique lieux à un seul « Nous trouver » supprimée (adresse dans « À propos »)")
    elif generic and len(generic) < len(places):  # « Nous trouver » au milieu de vrais lieux : redondant
        out["places"] = [p for p in places if p not in generic]
        notes.append("lieux : « Nous trouver » retiré (de vrais lieux sont présents ; adresse dans « À propos »)")

    # titre de galerie hérité d'une page de menu (« Contact randonnée Corse » sur une photo de mouflons) :
    # trompeur → pas de titre
    photos = out.get("photos") or []
    blanked = 0
    for ph in photos:
        words = set(re.findall(r"[a-z]+", _plain(str(ph.get("title") or ""))))
        if words & {"contact", "contacts", "accueil", "tarifs", "presentation", "boutique", "mentions", "home"}:
            ph["title"] = ""
            blanked += 1
    if blanked:
        notes.append(f"galerie : {blanked} titre(s) hérité(s) d'une page de menu retiré(s)")
    keep = [p for p in photos if not is_video_thumbnail(p.get("image")) and image_key(p.get("image")) not in seen]
    if len(keep) < 3:  # galerie trop maigre sans les doublons : on les garde, mais jamais de vignette vidéo
        keep = [p for p in photos if not is_video_thumbnail(p.get("image"))] or photos
    if len(keep) < len(photos):
        out["photos"] = keep
        notes.append(f"galerie : {len(photos) - len(keep)} photo(s) écartée(s) (déjà en actualité ou vignette vidéo)")
    return out, notes
