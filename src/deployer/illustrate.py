"""Pas de case grise : un contenu sans photo, dans une rubrique où d'autres en ont, reçoit une photo du client.

GoodBarber réserve la même zone d'image à chaque élément d'une liste visuelle ; un élément sans image y
laisse un carré gris. On reprend d'abord les photos de la collecte encore inutilisées (galerie, autres
images), puis, à défaut, celles des autres contenus. Jamais le logo, jamais une image inventée.
Sans dépendance : utilisé par ai_app_builder.py et testable seul.
"""
from __future__ import annotations

from typing import Any

ILLUSTRATED = ("articles", "events")


def _norm(url: str | None) -> str:
    return (url or "").split("?")[0].replace("http:", "https:")


def item_image(it: dict[str, Any], logo: str | None = None) -> str | None:
    """Première image d'un contenu (champ image ou bloc photo), le logo ne comptant pas comme photo."""
    cands = [it.get("image"), it.get("thumbnail")] + [b.get("image") for b in it.get("blocks") or []
                                                      if isinstance(b, dict) and b.get("kind") == "photo"]
    return next((c for c in cands if isinstance(c, str) and c and _norm(c) != _norm(logo)), None)


def illustrate(contents: dict[str, list[dict[str, Any]]], logo: str | None = None) -> tuple[dict[str, Any], list[str]]:
    out = dict(contents or {})
    used = {_norm(item_image(it, logo)) for key in ILLUSTRATED for it in out.get(key) or [] if item_image(it, logo)}
    pool, seen = [], set(used)
    for it in out.get("photos") or []:
        img = it.get("image")
        if isinstance(img, str) and img and _norm(img) not in seen and _norm(img) != _norm(logo):
            pool.append(img)
            seen.add(_norm(img))
    reuse = [item_image(it, logo) for key in ILLUSTRATED for it in out.get(key) or [] if item_image(it, logo)]
    notes = []
    for key in ILLUSTRATED:
        items = out.get(key) or []
        bare = [i for i, it in enumerate(items) if not item_image(it, logo)]
        if not bare or len(bare) == len(items):  # toutes sans image : gabarits texte, rien à combler
            continue
        if not pool and not reuse:
            break
        items = [dict(it) for it in items]
        for n, i in enumerate(bare):
            img = pool.pop(0) if pool else reuse[n % len(reuse)]
            blocks = [b for b in items[i].get("blocks") or [] if not (isinstance(b, dict) and b.get("kind") == "photo")]
            items[i]["blocks"] = [{"kind": "photo", "image": img, "is_thumbnail": True}] + blocks
        out[key] = items
        notes.append(f"{key} : {len(bare)} contenu(s) sans photo illustré(s) avec une photo du client")
    return out, notes
