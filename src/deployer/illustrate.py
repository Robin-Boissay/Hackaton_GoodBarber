"""Photo d'un contenu qui n'en a pas : seulement une photo du client **plausiblement liée**, sinon rien.

Première version (nuit, 1re partie) : n'importe quelle photo inutilisée → hors sujet (un badge
« Lonely Planet » illustrait « Tarifs »). Désormais, une photo de la galerie n'est donnée que si son
titre (ou son nom de fichier) partage un mot significatif avec le titre ou le résumé du contenu — mots
de la marque et mots présents dans la plupart des contenus exclus. Jamais le logo, jamais une vignette
de vidéo, jamais deux fois la même photo. Sans photo liée : pas de photo ; le constructeur choisit
alors des gabarits sans grande zone d'image (pas de case grise).
Sans dépendance : utilisé par ai_app_builder.py et testable seul.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Any
from urllib.parse import unquote, urlparse

try:  # lancé depuis src/deployer (constructeur) ou importé comme paquet (tests)
    from relevance import is_video_thumbnail
except ImportError:  # pragma: no cover
    from src.deployer.relevance import is_video_thumbnail

ILLUSTRATED = ("articles", "events")
_STOP = set("""avec dans pour sans plus vous nous notre votre leur leurs elle elles sont cette ceux celle tout tous
toute toutes mais donc comme quand entre vers chez depuis apres avant encore aussi tres bien faire fait image photo
photos jpeg jpg png webp version transf dimension format path none page site accueil home""".split())


def _norm(url: str | None) -> str:
    return (url or "").split("?")[0].replace("http:", "https:")


def _words(text: str) -> set[str]:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    # singulier/pluriel confondus (« randonnées » = « randonnée »)
    return {re.sub(r"(?<=[a-z]{3})[sx]$", "", w) for w in re.findall(r"[a-z]{4,}", t) if w not in _STOP}


def _file_words(url: str) -> set[str]:
    if not url or url.startswith("data:"):
        return set()
    return _words(re.sub(r"[-_.]", " ", unquote(urlparse(url).path.rsplit("/", 1)[-1])))


def item_image(it: dict[str, Any], logo: str | None = None) -> str | None:
    """Première image d'un contenu (champ image ou bloc photo), le logo ne comptant pas comme photo."""
    cands = [it.get("image"), it.get("thumbnail")] + [b.get("image") for b in it.get("blocks") or []
                                                      if isinstance(b, dict) and b.get("kind") == "photo"]
    return next((c for c in cands if isinstance(c, str) and c and _norm(c) != _norm(logo)), None)


def illustrate(contents: dict[str, list[dict[str, Any]]], logo: str | None = None,
               brand: str = "") -> tuple[dict[str, Any], list[str]]:
    out = dict(contents or {})
    items = [it for key in ILLUSTRATED for it in out.get(key) or []]
    used = {_norm(item_image(it, logo)) for it in items if item_image(it, logo)}
    pool = []
    for p in out.get("photos") or []:
        img = p.get("image")
        if (isinstance(img, str) and img and _norm(img) not in used and _norm(img) != _norm(logo)
                and not is_video_thumbnail(img)):
            pool.append({"image": img, "words": _words(p.get("title") or "") | _file_words(img)})
    # mots non discriminants : marque + mots présents dans plus de la moitié des contenus et photos
    docs = [_words(f"{it.get('title', '')} {it.get('summary', '')}") for it in items] + [p["words"] for p in pool]
    freq = Counter(w for d in docs for w in d)
    common = {w for w, n in freq.items() if n > max(2, len(docs) // 2)} | _words(brand)

    notes = []
    for key in ILLUSTRATED:
        lst = out.get(key) or []
        bare = [i for i, it in enumerate(lst) if not item_image(it, logo)]
        if not bare or len(bare) == len(lst) or not pool:  # aucune image dans la rubrique : gabarits texte
            continue
        lst = [dict(it) for it in lst]
        given = 0
        for i in bare:
            want = _words(f"{lst[i].get('title', '')} {lst[i].get('summary', '')}") - common
            best = max(pool, key=lambda p: len(p["words"] & want), default=None)
            if not best or not (best["words"] & want):
                continue  # rien de lié : pas d'image plutôt qu'une image au hasard
            pool.remove(best)
            blocks = [b for b in lst[i].get("blocks") or [] if not (isinstance(b, dict) and b.get("kind") == "photo")]
            lst[i]["blocks"] = [{"kind": "photo", "image": best["image"], "is_thumbnail": True}] + blocks
            given += 1
        out[key] = lst
        if given:
            notes.append(f"{key} : {given} contenu(s) sans photo illustré(s) par une photo liée du client")
        if given < len(bare):
            notes.append(f"{key} : {len(bare) - given} contenu(s) laissé(s) sans photo (aucune photo liée)")
    return out, notes
