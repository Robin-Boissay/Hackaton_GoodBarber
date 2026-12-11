"""Contrôle qualité des images AVANT publication.

Mesure la taille réelle de chaque visuel (téléchargement partiel, Pillow) pour :
- écarter les images trop petites : agrandies par GoodBarber, elles paraissent floues / « trop zoomées » ;
- demander une variante haute définition aux CDN qui le permettent (Shopify, WordPress, Wix) ;
- connaître la forme dominante de chaque rubrique (paysage, carré, portrait) afin de choisir un format de
  vignette qui ne recadre pas trop, et d'éviter les gabarits plein écran quand les images ne s'y prêtent pas.
"""

from __future__ import annotations

import base64
import io
import re
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from typing import Any

import httpx

try:
    from PIL import Image, ImageFile
except ImportError:  # Pillow absent : contrôle désactivé, rien n'est retiré
    Image = ImageFile = None  # type: ignore[assignment]

MIN_WIDTH = 480          # en dessous : image agrandie, floue
MIN_WIDTH_FULL = 900     # gabarits plein écran (Slideshow, Immersive…)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"


def hd_variant(url: str, width: int = 1200) -> str:
    """URL d'une variante plus grande quand le CDN l'expose dans l'URL."""
    if not isinstance(url, str) or not url.startswith("https://"):
        return url
    if "cdn.shopify.com" in url or "/cdn/shop/" in url:
        url = re.sub(r"_(\d+x\d*|\d*x\d+)(?=\.\w+(\?|$))", "", url)
        url = re.sub(r"([?&])width=\d+", rf"\g<1>width={width}", url)
        if "width=" not in url:
            url += ("&" if "?" in url else "?") + f"width={width}"
    elif "/wp-content/uploads/" in url:
        url = re.sub(r"-\d{2,4}x\d{2,4}(?=\.(jpe?g|png|webp)(\?|$))", "", url, flags=re.I)  # vignette WordPress
    elif "image.jimcdn.com" in url and "/transf/dimension=" in url:  # Jimdo : « tenir dans une boîte » W×H
        url = re.sub(r"/transf/dimension=\d+x\d+", f"/transf/dimension={width}x10000", url)
    elif "static.wixstatic.com" in url and "/v1/fill/" in url:
        url = re.sub(r"/v1/fill/w_\d+,h_\d+", f"/v1/fill/w_{width},h_{int(width * 0.75)}", url)
    return url


def _size_from_bytes(data: bytes) -> tuple[int, int] | None:
    if ImageFile is None:
        return None
    p = ImageFile.Parser()
    try:
        p.feed(data)
        if p.image:
            return p.image.size
        return Image.open(io.BytesIO(data)).size
    except Exception:
        return None


def measure(url: str, client: httpx.Client) -> tuple[int, int] | None:
    if url.startswith("data:"):
        try:
            return _size_from_bytes(base64.b64decode(url.split(",", 1)[1][:400000]))
        except Exception:
            return None
    try:
        buf = b""
        with client.stream("GET", url, headers={"User-Agent": UA, "Range": "bytes=0-131071"}) as r:
            if r.status_code >= 400:
                return None
            for chunk in r.iter_bytes():
                buf += chunk
                size = _size_from_bytes(buf)
                if size:
                    return size
                if len(buf) > 600_000:
                    break
        return _size_from_bytes(buf)
    except Exception:
        return None


def _shape(w: int, h: int) -> str:
    r = w / h if h else 1
    return "landscape" if r >= 1.2 else ("portrait" if r <= 0.85 else "square")


def _image_refs(contents: dict[str, Any]):
    """(rubrique, conteneur, clé ou index, url) pour chaque image des contenus."""
    for key, items in contents.items():
        for it in items or []:
            if not isinstance(it, dict):
                continue
            if isinstance(it.get("image"), str):
                yield key, it, "image", it["image"]
            for i, u in enumerate(it.get("images") or []):
                if isinstance(u, str):
                    yield key, it["images"], i, u
            for b in it.get("blocks") or []:
                if isinstance(b, dict) and b.get("kind") == "photo" and isinstance(b.get("image"), str):
                    yield key, b, "image", b["image"]


def review_images(payload: dict[str, Any]) -> dict[str, Any]:
    """Améliore / filtre les images du payload EN PLACE. Renvoie les statistiques par rubrique."""
    contents = payload.get("contents") or {}
    if Image is None:
        return {"enabled": False, "sections": {}, "removed": []}
    refs = list(_image_refs(contents))
    for _, holder, k, url in refs:  # variantes HD d'abord
        hd = direct_image_url(hd_variant(url))  # proxys WebP contournés : GoodBarber n'accepte que JPEG/PNG/GIF
        if hd != url:
            holder[k] = hd
    urls = sorted({holder[k] for _, holder, k, _ in refs})
    with httpx.Client(timeout=6.0, follow_redirects=True) as client, ThreadPoolExecutor(8) as pool:
        sizes = dict(zip(urls, pool.map(lambda u: measure(u, client), urls)))

    removed: list[dict[str, Any]] = []
    stats: dict[str, dict[str, Any]] = {}
    for key, items in contents.items():
        widths, shapes = [], {"landscape": 0, "square": 0, "portrait": 0}
        for it in items or []:
            if not isinstance(it, dict):
                continue
            # images trop petites : retirées (sauf si c'est la seule image d'une photo de galerie)
            if isinstance(it.get("images"), list):
                keep = [u for u in it["images"] if not _too_small(sizes.get(u))]
                for u in it["images"]:
                    if u not in keep:
                        removed.append({"section": key, "title": it.get("title"), "url": u, "size": sizes.get(u)})
                it["images"] = keep
            if isinstance(it.get("blocks"), list):
                kept_blocks = []
                for b in it["blocks"]:
                    if isinstance(b, dict) and b.get("kind") == "photo" and _too_small(sizes.get(b.get("image"))):
                        removed.append({"section": key, "title": it.get("title"), "url": b.get("image"),
                                        "size": sizes.get(b.get("image"))})
                        continue
                    kept_blocks.append(b)
                if not any(isinstance(b, dict) and b.get("is_thumbnail") for b in kept_blocks):
                    first = next((b for b in kept_blocks if isinstance(b, dict) and b.get("kind") == "photo"), None)
                    if first is not None:
                        first["is_thumbnail"] = True
                it["blocks"] = kept_blocks
            first_url = it.get("image") if isinstance(it.get("image"), str) else next(
                (u for u in it.get("images") or []), None) or next(
                (b.get("image") for b in it.get("blocks") or [] if isinstance(b, dict) and b.get("kind") == "photo"), None)
            size = sizes.get(first_url) if first_url else None
            if size:
                widths.append(size[0])
                shapes[_shape(*size)] += 1
        if key == "photos":  # galerie : on retire les photos minuscules (icônes, pictos)
            small = [p for p in items or [] if isinstance(p, dict) and _too_small(sizes.get(p.get("image")), strict=True)]
            removed += [{"section": key, "title": p.get("title"), "url": p.get("image"), "size": sizes.get(p.get("image"))}
                        for p in small]
            contents[key] = [p for p in items or [] if p not in small]
        if widths:
            dominant = max(shapes, key=shapes.get)
            stats[key] = {"measured": len(widths), "median_width": int(median(widths)), "shapes": shapes,
                          "dominant": dominant, "full_width_ok": median(widths) >= MIN_WIDTH_FULL and dominant == "landscape"}
    return {"enabled": True, "sections": stats, "removed": removed}


def _too_small(size: tuple[int, int] | None, strict: bool = False) -> bool:
    if not size:
        return False  # taille inconnue : on garde (on ne retire que ce qui est mesuré trop petit)
    return size[0] < (300 if strict else MIN_WIDTH) or size[1] < 200


THUMB_FORMAT = {"landscape": "4:3", "square": "Square", "portrait": "Square"}  # portrait : carré = recadrage minimal
FULL_WIDTH_TEMPLATES = {"Slideshow", "Immersive", "Immersive Story", "Immersive Card Banner", "Une Story"}


def logo_ink(url: str) -> dict[str, Any] | None:
    """Couleur dominante du « dessin » d'un logo (pixels opaques) et présence de transparence.

    Sert à vérifier qu'un logo restera lisible sur la couleur du header avant de l'y placer.
    """
    if Image is None or not isinstance(url, str):
        return None
    try:
        if url.startswith("data:"):
            data = base64.b64decode(url.split(",", 1)[1])
        else:
            with httpx.Client(timeout=8.0, follow_redirects=True) as c:
                r = c.get(url, headers={"User-Agent": UA})
                r.raise_for_status()
                data = r.content
        img = Image.open(io.BytesIO(data)).convert("RGBA")
        img.thumbnail((200, 200))
        px = list(img.getdata())
        w, h = img.size
        transparent = sum(1 for p in px if p[3] < 40) / len(px) > 0.1
        if transparent:
            ink = [p for p in px if p[3] >= 128]
        else:  # logo sur fond opaque : on écarte la couleur du bord (= fond du visuel)
            border = [img.getpixel((x, 0)) for x in range(w)] + [img.getpixel((x, h - 1)) for x in range(w)]
            bg = tuple(sorted(c[i] for c in border)[len(border) // 2] for i in range(3))
            ink = [p for p in px if sum(abs(p[i] - bg[i]) for i in range(3)) > 60]
        if not ink:
            return None
        avg = tuple(sum(p[i] for p in ink) // len(ink) for i in range(3))
        out = {"ink": "#%02X%02X%02X" % avg, "transparent": transparent, "size": (w, h)}
        if not transparent:
            out["background"] = "#%02X%02X%02X" % bg
        return out
    except Exception:
        return None


def best_cover(payload: dict[str, Any], min_width: int = MIN_WIDTH_FULL) -> str | None:
    """Photo large et nette pour une bannière (page « À propos ») : jamais le logo."""
    contents = payload.get("contents") or {}
    logo = (payload.get("visual_identity") or {}).get("logo_url")
    cands: list[str] = []
    cover = (payload.get("identity") or {}).get("cover_image")
    if isinstance(cover, str):
        cands.append(cover)
    cands += [p.get("image") for p in contents.get("photos") or [] if isinstance(p, dict)]
    for it in contents.get("articles") or []:
        cands += [b.get("image") for b in it.get("blocks") or [] if isinstance(b, dict) and b.get("kind") == "photo"]
    cands = [u for u in dict.fromkeys(cands) if isinstance(u, str) and u.startswith("https://") and u != logo
             and not re.search(r"logo|wordmark|favicon|icon", u, re.I)][:12]
    if Image is None or not cands:
        return None
    with httpx.Client(timeout=6.0, follow_redirects=True) as client, ThreadPoolExecutor(6) as pool:
        sizes = list(pool.map(lambda u: measure(u, client), cands))
    ok = [(u, s) for u, s in zip(cands, sizes) if s and s[0] >= min_width and s[0] / max(1, s[1]) >= 1.2]
    return max(ok, key=lambda us: us[1][0])[0] if ok else None


def direct_image_url(url: str) -> str:
    """Contourne les proxys d'images qui servent du WebP (refusé par GoodBarber) : Next.js /_next/image?url=…,
    Cloudflare /cdn-cgi/image/…/, Shopify (format=pjpg)."""
    from urllib.parse import parse_qs, unquote, urljoin, urlparse

    if not isinstance(url, str) or not url.startswith("https://"):
        return url
    pu = urlparse(url)
    if pu.path.endswith("/_next/image"):
        inner = parse_qs(pu.query).get("url", [None])[0]
        if inner:
            return urljoin(url, unquote(inner))
    m = re.search(r"/cdn-cgi/image/[^/]+/(.+)$", pu.path)
    if m:
        inner = m.group(1)
        return inner if inner.startswith("http") else f"{pu.scheme}://{pu.netloc}/{inner.lstrip('/')}"
    if ("cdn.shopify.com" in url or "/cdn/shop/" in url) and re.search(r"\.webp(\?|$)", url) and "format=" not in url:
        return url + ("&" if "?" in url else "?") + "format=png"
    return url


def as_png_data_uri(url: str, max_side: int = 1024) -> str | None:
    """Dernier recours : convertit l'image (WebP, SVG rasterisé exclu) en PNG data URI."""
    if Image is None:
        return None
    try:
        with httpx.Client(timeout=8.0, follow_redirects=True) as c:
            r = c.get(url, headers={"User-Agent": UA, "Accept": "image/png,image/jpeg,image/*"})
            r.raise_for_status()
        img = Image.open(io.BytesIO(r.content)).convert("RGBA")
        img.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None
