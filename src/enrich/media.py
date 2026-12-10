"""Sélection des visuels : candidats de toutes les sources → téléchargement → mesure → score.

Les images retenues sont copiées localement (JPEG/PNG) : les URLs des CDN Instagram/Facebook
expirent après quelques jours, il faut donc les envoyer à GoodBarber depuis la copie locale.
"""
from __future__ import annotations

import hashlib
import io
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from curl_cffi import requests
from PIL import Image

from src.models.enriched import ImageCandidate
from src.utils.colors import svg_colors

JUNK = ("logo", "icon", "icone", "favicon", "sprite", "avatar", "gravatar", "emoji", "partenaire",
        "partner", "sponsor", "badge", "pixel", "placeholder", "footer", "social", "drapeau", "flag",
        "qrcode", "qr-code", "loader", "spinner", "tracking", "captcha", "cookie", ".svg", "data:image")
# Les visuels mis en avant par la marque sur son site priment ; les réseaux complètent.
SOURCE_BONUS = {"hero": 1.5, "og": 1.0, "instagram": 0.6, "facebook": 0.4, "rss": 0.3, "wikipedia": 0.2,
                "youtube": 0.2, "site": 0.0}
AREA_CAP = 5.3  # log10(~450x450) : au-delà, la taille n'apporte plus rien sur mobile
MAX_DOWNLOADS = 30
KEEP = 16
MAX_SIDE = 2000


def is_junk(c: ImageCandidate) -> bool:
    text = f"{c.url} {c.alt} {c.context}".lower()
    return any(k in text for k in JUNK)


def score(c: ImageCandidate) -> float:
    if is_junk(c) or min(c.width, c.height) < 250 or max(c.width, c.height) < 400:
        return -1.0
    s = min(math.log10(c.width * c.height), AREA_CAP)
    ratio = c.width / c.height
    s += 1.0 if 1.2 <= ratio <= 2.2 else 0.5 if 0.75 <= ratio < 1.2 else -0.5
    s += SOURCE_BONUS.get(c.source, 0)
    if c.top is not None and c.top < 900:  # premier écran du site : choisi par la marque
        s += 1.2
    if len(c.alt) > 12 and "image" not in c.alt.lower()[:8]:
        s += 0.2
    return round(s, 3)


def is_graphic(img: Image.Image) -> bool:
    """Logo, badge ou pictogramme sur fond blanc (pas une photo) : beaucoup de blanc, peu de couleurs.
    Seuils mesurés : logos Tripadvisor 65 % de blanc / < 200 couleurs ; photos, même enneigées, < 5 %."""
    px = list(zip(*[iter(img.convert("RGB").resize((48, 48)).tobytes())] * 3))
    white = sum(1 for r, g, b in px if min(r, g, b) > 235) / len(px)
    colors = len({(r >> 3, g >> 3, b >> 3) for r, g, b in px})
    return white > 0.4 and colors < 300


def _ahash(img: Image.Image) -> int:
    """Empreinte du carré central : reconnaît la même photo recadrée (Facebook 4:5 vs Instagram 1:1)."""
    w, h = img.size
    side = min(w, h)
    img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    px = list(img.convert("L").resize((8, 8)).tobytes())
    avg = sum(px) / 64
    return sum(1 << i for i, v in enumerate(px) if v > avg)


_local = threading.local()


def _session():
    """Une session curl_cffi par fil (elles ne sont pas partagées entre fils)."""
    if not hasattr(_local, "s"):
        _local.s = requests.Session(impersonate="chrome", headers={"Accept-Language": "fr-FR,fr;q=0.9"})
    return _local.s


def download(c: ImageCandidate, media_dir: Path) -> Image.Image | None:
    try:
        r = _session().get(c.url, timeout=20, headers={"Referer": col_referer(c)})
        if r.status_code >= 400 or len(r.content) > 12_000_000:
            return None
        img = Image.open(io.BytesIO(r.content))
        img.load()
    except Exception:  # noqa: BLE001 - format exotique, lien mort...
        return None
    c.width, c.height = img.size
    if max(img.size) > MAX_SIDE:
        img.thumbnail((MAX_SIDE, MAX_SIDE))
    if img.mode == "P" and "transparency" in img.info:
        img = img.convert("RGBA")
    has_alpha = img.mode in ("RGBA", "LA") and img.getchannel("A").getextrema()[0] < 250
    name = hashlib.sha1(c.url.encode()).hexdigest()[:14] + (".png" if has_alpha else ".jpg")
    path = media_dir / name
    if has_alpha:
        img.save(path, "PNG", optimize=True)
    else:
        img.convert("RGB").save(path, "JPEG", quality=88, optimize=True)
    c.local_path = f"media/{name}"
    return img


def col_referer(c: ImageCandidate) -> str:
    return {"instagram": "https://www.instagram.com/", "facebook": "https://www.facebook.com/"}.get(c.source, "")


def select_images(cands: list[ImageCandidate], out_dir: Path, exclude: set[str] | None = None) -> list[ImageCandidate]:
    """Télécharge (en parallèle), mesure, écarte logos/icônes/doublons, classe. Renvoie les meilleures."""
    media_dir = out_dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set(exclude or ())
    unique = []
    for c in cands:
        if c.url.startswith("http") and c.url not in seen and not is_junk(c):
            seen.add(c.url)
            unique.append(c)
    unique.sort(key=lambda c: (score(c) if c.width else SOURCE_BONUS.get(c.source, 0) + 5.5), reverse=True)
    batch = unique[:MAX_DOWNLOADS]
    with ThreadPoolExecutor(max_workers=8) as ex:  # les images viennent de CDN : on télécharge en parallèle
        images = list(ex.map(lambda c: download(c, media_dir), batch))
    kept, hashes = [], []
    for c, img in zip(batch, images):  # dédoublonnage dans l'ordre de priorité
        if img is None:
            continue
        c.score = -1.0 if is_graphic(img) else score(c)
        h = _ahash(img)
        if c.score < 0 or any(bin(h ^ o).count("1") <= 10 for o in hashes):
            (out_dir / c.local_path).unlink(missing_ok=True)
            continue
        hashes.append(h)
        kept.append(c)
    kept.sort(key=lambda c: -c.score)
    for c in kept[KEEP:]:
        (out_dir / c.local_path).unlink(missing_ok=True)
    return kept[:KEEP]


def logo_colors(url: str, n: int = 4, *, as_visitor: bool = False) -> list[str]:
    """Couleurs dominantes non neutres d'un logo (fond transparent ignoré). Les SVG sont lus comme du texte.
    as_visitor : sans effet ici, ces téléchargements se présentent déjà comme un Chrome."""
    try:
        r = _session().get(url, timeout=15)
        if r.status_code != 200:
            return []
        if "svg" in r.headers.get("content-type", "").lower() or url.lower().split("?")[0].endswith(".svg"):
            return [c.lower() for c in svg_colors(r.content, n)]
        img = Image.open(io.BytesIO(r.content)).convert("RGBA")
    except Exception:  # noqa: BLE001
        return []
    img.thumbnail((128, 128))
    raw = img.tobytes()
    px = [tuple(raw[i:i + 3]) for i in range(0, len(raw), 4) if raw[i + 3] > 200]
    if not px:
        return []
    q = Image.new("RGB", (len(px), 1))
    q.putdata(px)
    pal = q.quantize(colors=8).convert("RGB").getcolors(1 << 16) or []
    out = []
    for _, (r_, g, b) in sorted(pal, reverse=True):
        if max(r_, g, b) - min(r_, g, b) >= 40:  # assez saturée : pas un blanc, gris ou noir
            out.append("#%02x%02x%02x" % (r_, g, b))
    return out[:n]
