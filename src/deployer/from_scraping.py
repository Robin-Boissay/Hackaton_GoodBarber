"""Convertit une sortie de la collecte (goodbarber_payload.json + blueprint.json) au format lu par
orchestrator.py (mock_blueprint.json), puis, avec --deploy, la déploie dans l'app GoodBarber du .env.

    ../../.venv/bin/python from_scraping.py PAYLOAD.json BLUEPRINT.json            # conversion seule
    ../../.venv/bin/python from_scraping.py PAYLOAD.json BLUEPRINT.json --deploy   # + déploiement (vide l'app !)

Le déploiement passe par scraping_orchestrator.py (qui hérite d'orchestrator.py sans le modifier) et
écrit deployment_report.json dans le dossier du JSON converti.

Les images servies par le serveur local (http://localhost…/files/…) sont lues dans output/ et envoyées
en data URI (base64), que GoodBarber accepte : pas besoin d'adresse publique.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

SOCIAL_TYPES = {"instagram": ("instagram_link", "Instagram"), "facebook": ("facebook_link", "Facebook"),
                "x": ("x_link", "X (Twitter)"), "twitter": ("x_link", "X (Twitter)"),
                "tiktok": ("tiktok_link", "TikTok"), "threads": ("threads_link", "Threads"),
                "whatsapp": ("whatsapp_link", "WhatsApp")}
# réseaux sans type de lien social GoodBarber : repris en tuile « lien externe »
EXTERNAL_SOCIALS = {"youtube": "Chaîne YouTube", "linkedin": "LinkedIn", "pinterest": "Pinterest"}
DEFAULT_TITLES = {"articles": "Actualités", "events": "Agenda", "places": "Nous trouver", "photos": "Galerie"}
OUR_SECTION_TYPE = {"articles": "articles", "events": "events", "places": "map", "photos": "gallery"}


MEDIA_ROOT = Path(__file__).resolve().parents[2] / "output"  # dossier servi par /files/ (OUTPUT_DIR de la collecte)


def _inline(url: str | None, media_root: Path = MEDIA_ROOT) -> str | None:
    """Image locale (http://localhost…/files/<chemin>) → data URI JPEG, que content_add accepte.
    Réduite à 1600 px pour garder des requêtes légères. None si le fichier est introuvable."""
    import base64
    import io

    from PIL import Image

    m = re.match(r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?/files/(.+)$", url or "")
    path = media_root / m.group(1) if m else None
    if not path or not path.is_file():
        return None
    img = Image.open(path).convert("RGB")
    img.thumbnail((1600, 1600))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _is_local(url: str | None) -> bool:
    return bool(url) and bool(re.match(r"https?://(localhost|127\.0\.0\.1)(:\d+)?/", url))


def _luminance(hex_: str) -> float:
    def ch(c: int) -> float:
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _clean_title(title: str | None, key: str) -> str:
    t = re.sub(r"\s*\([^)]*\)\s*$", "", title or "").strip()  # « À la une (Starter Kit) » → « À la une »
    return t or DEFAULT_TITLES[key]


# Polices système (absentes du catalogue GoodBarber, qui refuse alors tout le changement) → équivalent proche
SYSTEM_FONTS = {"trebuchet ms": "Fira Sans", "verdana": "Open Sans", "arial": "Roboto", "helvetica": "Roboto",
                "helvetica neue": "Roboto", "tahoma": "PT Sans", "segoe ui": "Open Sans", "georgia": "Merriweather",
                "times new roman": "Libre Baskerville", "times": "Libre Baskerville", "courier new": "Courier Prime",
                "system-ui": "Inter", "-apple-system": "Inter", "sans-serif": "Roboto", "serif": "Merriweather"}


def _font(name: str | None) -> str | None:
    if not name:
        return None
    first = name.split(",")[0].strip().strip("'\"")
    return SYSTEM_FONTS.get(first.lower(), first)


GENERIC_TITLES = {"page du site", "accueil", "home", "blog", "actualités", "news", "page", "sans titre"}


def _tidy_titles(articles: list[dict], app_name: str, notes: list[str]) -> list[dict]:
    """Titres d'onglet du site (« Blog - randonnée Corse A Muvrella ») → titres d'article lisibles ;
    titres génériques (« Page du site ») remplacés par le début du résumé ; doublons écartés."""
    name_words = {w for w in re.findall(r"\w{4,}", app_name.lower())}
    out, seen, fixed = [], set(), 0
    for a in articles:
        t = (a.get("title") or "").strip()
        parts = re.split(r"\s+[-|–—]\s+", t)
        if len(parts) > 1 and name_words & set(re.findall(r"\w{4,}", " ".join(parts[1:]).lower())):
            t = parts[0]
        if t.lower() in GENERIC_TITLES or len(t) < 4:
            summ = re.sub(r"\s+", " ", a.get("summary") or "").strip()
            first = re.split(r"(?<=[.!?])\s", summ)[0]
            t = first if len(first) <= 70 else first[:70].rsplit(" ", 1)[0] + "…"
            if len(t) < 20 or re.search(r"\d{2}[ .]?\d{2}[ .]?\d{2}[ .]?\d{2}", t):  # résumé = coordonnées
                continue
        t = t[:1].upper() + t[1:]
        if not t or t.lower() in seen:
            continue
        fixed += t != a.get("title")
        seen.add(t.lower())
        out.append({**a, "title": t})
    if fixed or len(out) < len(articles):  # écartés : doublons et pages sans titre exploitable
        notes.append(f"titres : {fixed} reformulé(s), {len(articles) - len(out)} écarté(s) (doublon ou page sans titre exploitable)")
    return out


def _illustrate(articles: list[dict], logo: str | None, notes: list[str], media_dirs: set[Path]) -> None:
    """Donne une photo aux articles qui n'en ont pas (ou seulement le logo) : sinon GoodBarber affiche une
    case grise. D'abord les photos téléchargées par la collecte mais inutilisées, puis celles des autres articles."""
    def photo(a: dict) -> str | None:
        return next((b["image"] for b in a["blocks"] if b.get("kind") == "photo" and b.get("image")
                     and b["image"].split("?")[0].replace("http:", "https:") != (logo or "").replace("http:", "https:")), None)

    bare = [a for a in articles if not photo(a)]
    if not bare:
        return
    used = {photo(a) for a in articles} - {None}
    pool: list[str] = []
    for f in sorted(f for d in media_dirs for f in d.iterdir()):  # seulement les médias de ce client
        if f.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            uri = _inline(f"http://localhost/files/{f.relative_to(MEDIA_ROOT).as_posix()}")
            if uri and uri not in used:
                pool.append(uri)
    reuse = sorted(used, key=lambda u: -len(u))  # les plus grandes (souvent les plus belles) d'abord
    if not pool and not reuse:
        return
    for i, a in enumerate(bare):
        img = pool.pop(0) if pool else reuse[i % len(reuse)]
        a["blocks"] = [{"kind": "photo", "image": img, "caption": "", "is_thumbnail": True}] + [
            b for b in a["blocks"] if b.get("kind") != "photo"]
    notes.append(f"{len(bare)} article(s) sans photo illustré(s) avec les photos de la collecte")


def convert(payload: dict, blueprint: dict) -> tuple[dict, list[str]]:
    notes: list[str] = []
    vi_in = payload.get("visual_identity", {})
    bvi = blueprint.get("visual_identity", {})
    pal = [
        c.upper()
        for c in (vi_in.get("brand_colors") or vi_in.get("palette") or bvi.get("palette") or [])
        if isinstance(c, str) and len(c) == 7
    ]
    primary = vi_in.get("primary_hex") or (pal[0] if len(pal) >= 1 else None) or bvi.get("primary_color") or "#1E3A8A"
    secondary = vi_in.get("secondary_hex") or (pal[1] if len(pal) >= 2 else None) or bvi.get("secondary_color") or primary
    accent_3 = vi_in.get("link_hex") or (pal[2] if len(pal) >= 3 else None) or bvi.get("accent_color") or secondary
    background = vi_in.get("background_hex") or (pal[3] if len(pal) >= 4 else None) or bvi.get("background_color") or "#FFFFFF"
    surface = vi_in.get("surface_hex") or "#FFFFFF"
    text = vi_in.get("text_primary_hex") or (pal[4] if len(pal) >= 5 else None) or bvi.get("text_color") or "#111827"
    text_secondary = vi_in.get("text_secondary_hex") or "#4B5563"
    vi_fonts = vi_in.get("fonts") or {}
    if _contrast(text, background) < 4.5:  # texte illisible : foncé sur fond clair, blanc sur fond sombre
        text = "#111827" if _contrast("#111827", background) >= _contrast("#FFFFFF", background) else "#FFFFFF"
    accent = secondary  # gardé pour l'onglet actif du menu, posé sur la couleur principale
    if _contrast(secondary, background) < 3:
        # GoodBarber colore titres et boutons avec la 2e couleur : un accent pâle y devient illisible.
        notes.append(f"accent {secondary} trop clair sur {background} : titres et boutons en {primary}, "
                     "accent gardé pour le menu")
        secondary = primary
        if _contrast(primary, background) < 3:  # principale trop claire aussi : couleur du texte
            secondary = text

    logo = vi_in.get("logo_url") or bvi.get("logo_url")
    if _is_local(logo) or (logo and "ui-avatars.com" in logo):
        notes.append(f"logo non envoyé ({logo[:60]}…) : adresse locale ou monogramme généré")
        logo = None

    id_in = payload.get("identity") or {}
    contact_merged = {**(blueprint.get("contact") or {}), **(id_in.get("contact") or {})}
    identity = {"app_name": id_in["app_name"][:30],
                "tagline": id_in.get("tagline") or blueprint.get("tagline") or "",
                "contact": {k: v for k, v in contact_merged.items() if v}}
    if logo:
        identity["logo_url"] = logo  # orchestrator.py lit identity.logo_url

    socials, external_socials = [], []
    for platform, url in (blueprint.get("social_links") or {}).items():
        if platform in SOCIAL_TYPES and url:
            typ, name = SOCIAL_TYPES[platform]
            socials.append({"type": typ, "name": name, "url": url})
        elif platform in EXTERNAL_SOCIALS and url:
            external_socials.append({"name": EXTERNAL_SOCIALS[platform], "url": url,
                                     "description": f"Voir sur {EXTERNAL_SOCIALS[platform].split()[-1]}"})
        elif url:
            notes.append(f"réseau « {platform} » non repris (type de page GoodBarber inconnu ici)")
    external = []
    site = id_in.get("website") or (blueprint.get("contact") or {}).get("website")
    if site:
        external.append({"name": "Site officiel", "url": site})
    external += external_socials

    # Contenus : même forme que la nôtre ; on retire ce que GoodBarber refuserait
    contents_in = payload.get("contents", {})
    removed_imgs = 0

    media_dirs: set[Path] = set()

    def image(url: str | None) -> str | None:
        """Adresse utilisable par GoodBarber : publique telle quelle, locale intégrée en data URI."""
        nonlocal removed_imgs
        if _is_local(url):
            if m := re.search(r"/files/(.+)$", url):
                if (MEDIA_ROOT / m.group(1)).is_file():
                    media_dirs.add((MEDIA_ROOT / m.group(1)).parent)
            url = _inline(url)
            if not url:
                removed_imgs += 1
        return url

    def keep_blocks(blocks: list[dict]) -> list[dict]:
        out = []
        for b in blocks:
            if b.get("kind") == "photo":
                img = image(b.get("image"))
                if not img:
                    continue
                b = {**b, "image": img}
            out.append(b)
        return out

    articles = [{**a, "blocks": keep_blocks(a.get("blocks", []))} for a in contents_in.get("articles", [])]
    events = []
    for e in contents_in.get("events", []):
        if e.get("starts_at") and e.get("ends_at"):
            events.append({**e, "blocks": keep_blocks(e.get("blocks", []))})
        else:
            notes.append(f"événement « {e.get('title', '')[:40]} » écarté : dates de début et de fin requises")
    places = []
    for p in contents_in.get("places", []):
        if p.get("address") and p.get("latitude") is not None and p.get("longitude") is not None:
            places.append({**p, "blocks": keep_blocks(p.get("blocks", []))})
        else:
            notes.append(f"lieu « {p.get('title', '')[:40]} » écarté : adresse et coordonnées requises")
    photos = []
    for ph in contents_in.get("photos", []):
        if img := image(ph.get("image")):
            photos.append({**ph, "image": img})
    if removed_imgs:
        notes.append(f"{removed_imgs} image(s) locales introuvables dans {MEDIA_ROOT} : retirées ("
                     "lancer from_scraping.py sur la machine qui a fait la collecte)")

    articles = _tidy_titles(articles, identity["app_name"], notes)
    _illustrate(articles, logo, notes, media_dirs)
    contents = {"articles": articles, "events": events, "places": places, "photos": photos}

    # Rubriques : nos titres quand la collecte en a donné, sinon des titres génériques
    titles = {s.get("section_type"): s.get("title") for s in blueprint.get("sections", [])}
    plan = [("articles", "articles", "article", True, True), ("events", "events", "event", True, True),
            ("places", "map", "map", True, False), ("photos", "photo_galleries", "photo", True, True)]
    sections = [{"key": key, "page_type": page, "content_type": ctype,
                 "title": _clean_title(titles.get(OUR_SECTION_TYPE[key]), key),
                 "show_in_menu": menu, "show_on_home": home}
                for key, page, ctype, menu, home in plan if contents[key]]

    out = {
        "identity": identity,
        "visual_identity": {
            "background_hex": background, "surface_hex": surface,
            "primary_hex": primary, "secondary_hex": secondary,
            "accent_hex": accent_3,
            "palette": [primary, secondary, accent_3, background, text],
            "text_primary_hex": text, "text_secondary_hex": text_secondary,
            "menu_bg_hex": primary,
            # l'onglet actif est posé sur une pastille blanche : icône en couleur principale si lisible
            "menu_active_hex": primary if _contrast(primary, "#FFFFFF") >= 3 else "#111827",
            "font_title": _font(vi_fonts.get("title") or bvi.get("font_suggestion")),
            "font_body": _font(vi_fonts.get("body") or bvi.get("body_font") or bvi.get("font_suggestion")),
        },
        "social_and_links": {"socials": socials, "external_links": external},
        "sections": sections,
        "contents": contents,
        "telemetry": payload.get("telemetry", {}),
    }
    return out, notes


async def deploy(path: Path) -> None:
    import os

    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from orchestrator import MCP_SERVER_URL
    from scraping_orchestrator import ScrapingOrchestrator

    npx = "npx.cmd" if os.name == "nt" else "npx"
    path = path.resolve()
    os.chdir(path.parent)  # run() écrit deployment_report.json dans le dossier courant : à côté du JSON, pas dans src/
    async with Client(stdio_client(StdioServerParameters(command=npx, args=["-y", "mcp-remote", MCP_SERVER_URL]))) as client:
        await ScrapingOrchestrator(client=client).run(str(path), clean_first=True)
    print(f"Rapport : {path.parent / 'deployment_report.json'}")


async def preview() -> str | None:
    """Nouveau lien d'aperçu (valable 1 h) de l'app du .env, sans rien modifier."""
    import os

    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from orchestrator import MCP_SERVER_URL

    npx = "npx.cmd" if os.name == "nt" else "npx"
    async with Client(stdio_client(StdioServerParameters(command=npx, args=["-y", "mcp-remote", MCP_SERVER_URL]))) as c:
        res = await c.call_tool("myapp_get_preview", {"device": "phone"})
    m = re.search(r"https://\S+", res.content[0].text if res.content else "")
    return m.group(0) if m else None


async def preview_pages() -> list[dict[str, str]]:
    """Liens d'aperçu de l'accueil puis de chaque rubrique du menu : [{"label", "url"}]."""
    import json as _json
    import os

    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from orchestrator import MCP_SERVER_URL

    def url_of(res) -> str | None:
        m = re.search(r"https://\S+", res.content[0].text if res.content else "")
        return m.group(0) if m else None

    npx = "npx.cmd" if os.name == "nt" else "npx"
    out: list[dict[str, str]] = []
    async with Client(stdio_client(StdioServerParameters(command=npx, args=["-y", "mcp-remote", MCP_SERVER_URL]))) as c:
        app = await c.call_tool("myapp_get_app", {})
        try:
            state = _json.loads(app.content[0].text)
        except (ValueError, IndexError, AttributeError):
            state = {}
        pages = {str(p.get("id")): p for p in state.get("pages", [])}
        # sans page, GoodBarber montre la dernière page consultée : on nomme l'accueil explicitement
        home = next((pid for pid, p in pages.items() if p.get("type") == "home"), None)
        targets = [("Accueil", home)]
        for zone in ((state.get("menu") or {}).get("zones") or {}).values():
            for it in zone if isinstance(zone, list) else []:
                page = pages.get(str(it.get("page")))
                if it.get("type") == "link" and page and page.get("type") != "home":
                    targets.append((it.get("label") or page.get("name"), str(it["page"])))
        for label, page_id in targets:
            args = {"device": "phone", **({"page": page_id} if page_id else {})}
            if url := url_of(await c.call_tool("myapp_get_preview", args)):
                out.append({"label": label, "url": url})
    return out


def main() -> None:
    if sys.argv[1:] == ["--preview-pages"]:
        import json as _json
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        print(_json.dumps(asyncio.run(preview_pages()), ensure_ascii=False))
        return
    if sys.argv[1:] == ["--preview"]:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        print(asyncio.run(preview()) or "")
        return
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("payload", type=Path, help="goodbarber_payload.json produit par la collecte")
    ap.add_argument("blueprint", type=Path, help="blueprint.json produit par la collecte (couleurs, polices, réseaux)")
    ap.add_argument("--out", type=Path, default=Path("scraped_blueprint.json"))
    ap.add_argument("--deploy", action="store_true", help="déployer ensuite dans l'app du .env (la VIDE d'abord)")
    args = ap.parse_args()

    data, notes = convert(json.loads(args.payload.read_text()), json.loads(args.blueprint.read_text()))
    args.out.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    c = data["contents"]
    print(f"✓ {args.out} : « {data['identity']['app_name']} » — {len(c['articles'])} articles, {len(c['events'])} "
          f"événements, {len(c['places'])} lieux, {len(c['photos'])} photos, {len(data['social_and_links']['socials'])} réseaux")
    for n in notes:
        print(f"  ! {n}")
    if args.deploy:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        asyncio.run(deploy(args.out))


if __name__ == "__main__":
    main()
