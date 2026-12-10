"""Aperçu public des comptes Instagram et Facebook, tel qu'un visiteur non connecté le voit.

Un chargement par profil, refus des cookies optionnels, lecture de ce qui est affiché :
pas de connexion, pas d'API interne, pas de contournement du mur de connexion.
Volume volontairement faible (quelques publications), pauses entre les pages.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from playwright.sync_api import Browser, Page

from src.models.enriched import SocialPost, SocialProfile
from .browser import desktop, human_pause, open_page

MAX_POSTS = 6
MONTHS_EN = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"], start=1)}


def _meta(page: Page, prop: str) -> str | None:
    el = page.query_selector(f"meta[property='{prop}'], meta[name='{prop}']")
    return el.get_attribute("content") if el else None


def parse_ig_caption(og_description: str) -> tuple[str, datetime | None, int | None]:
    """« 332 likes, 0 comments - univcorse le December 7, 2026: "texte…" » → (texte, date, likes)."""
    likes = re.match(r"\s*([\d,.\s]+[KkMm]?)\s+likes?", og_description)
    m = re.search(r"(?:on|le)\s+([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})\s*:\s*[\"“](.*)[\"”]\s*\.?\s*$",
                  og_description, re.S)
    date = None
    text = og_description
    if m:
        month = MONTHS_EN.get(m.group(1).lower())
        if month:
            date = datetime(int(m.group(3)), month, int(m.group(2)))
        text = m.group(4)
    return text.strip(), date, parse_count(likes.group(1)) if likes else None


def parse_count(raw: str) -> int | None:
    """« 332 », « 23 462 », « 1,021 », « 1.2K », « 18K », « 3,4 M » → entier."""
    raw = raw.strip().replace("\u202f", "").replace("\xa0", "").replace(" ", "")
    try:
        if raw[-1:] in ("K", "k", "M", "m"):
            mult = 1_000 if raw[-1] in "Kk" else 1_000_000
            return int(float(raw[:-1].replace(",", ".")) * mult)
        return int(raw.replace(",", "").replace(".", ""))
    except ValueError:
        return None


def instagram(b: Browser, url: str) -> SocialProfile:
    prof = SocialProfile(network="instagram", url=url)
    ctx = desktop(b)
    try:
        page = open_page(ctx, url)
        prof.name = (_meta(page, "og:title") or "").split("•")[0].strip() or None
        desc = _meta(page, "description") or ""
        prof.followers = (re.match(r"\s*([\d.,\s]+[KkMm]?)\s+followers", desc) or [None, None])[1]
        bio = re.search(r":\s*[«\"“](.+)[»\"”]\s*$", desc, re.S)
        prof.bio = bio.group(1).strip() if bio else None
        prof.avatar = _meta(page, "og:image")
        links = page.eval_on_selector_all(
            "a[href*='/p/'], a[href*='/reel/']", "els => [...new Set(els.map(e => e.href.split('?')[0]))]")
        for link in links[:MAX_POSTS]:
            human_pause()
            try:
                page.goto(link, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(900)
            except Exception:  # noqa: BLE001
                continue
            text, date, likes = parse_ig_caption(_meta(page, "og:description") or "")
            prof.posts.append(SocialPost(network="instagram", url=link, text=text, date=date,
                                         image=_meta(page, "og:image"), likes=likes))
        if not links:
            prof.error = "aucune publication visible sans connexion"
    except Exception as e:  # noqa: BLE001
        prof.error = f"{e.__class__.__name__} : {str(e)[:120]}"
    finally:
        ctx.close()
    return prof


FB_POSTS_JS = r"""
() => [...document.querySelectorAll("[data-ad-preview='message'], [data-ad-comet-preview='message']")].map(m => {
   const art = m.closest("[role='article']") || m.parentElement?.parentElement?.parentElement;
   const img = art ? [...art.querySelectorAll('img')].filter(i => i.naturalWidth >= 300)
                         .sort((a, b) => b.naturalWidth - a.naturalWidth)[0] : null;
   const a = art ? art.querySelector("a[href*='/posts/'], a[href*='/videos/'], a[href*='/photos/']") : null;
   return { text: m.innerText, image: img ? img.src : null, url: a ? a.href.split('?')[0] : null };
})
"""


def facebook(b: Browser, url: str) -> SocialProfile:
    prof = SocialProfile(network="facebook", url=url)
    ctx = desktop(b)
    try:
        page = open_page(ctx, url, settle_ms=2500)
        prof.name = (_meta(page, "og:title") or "").split("|")[0].strip() or None
        desc = _meta(page, "og:description") or ""
        prof.followers = (re.search(r"(\d[\d\s.,]*[KkMm]?)\s*(?:followers|abonnés)", desc) or [None, None])[1]
        prof.followers = re.sub(r"\s", " ", prof.followers).strip() if prof.followers else None
        prof.avatar = _meta(page, "og:image")
        body = page.inner_text("body")
        i = body.find("Intro")
        if i >= 0:
            lines = [l.strip() for l in body[i + 5:i + 700].split("\n") if l.strip()]
            stop = next((k for k, l in enumerate(lines) if l in ("Photos", "Toutes les photos", "Confidentialité")),
                        len(lines))
            # infos qui changent selon l'heure ou propres à Facebook : sans intérêt figées dans l'app
            volatile = re.compile(r"^(actuellement (ouvert|fermé)|ouvert maintenant|fermé( maintenant)?|"
                                  r"ouvre (à|bientôt)|ferme (à|bientôt)|page\s*·)", re.I)
            prof.details = [l for l in lines[:stop] if not volatile.match(l)][:8]
            prof.bio = prof.details[0] if prof.details else None
        for p in page.evaluate(FB_POSTS_JS)[:MAX_POSTS]:
            text = re.sub(r"…?\s*En voir plus$", "", p["text"].strip()).strip()
            prof.posts.append(SocialPost(network="facebook", url=p["url"] or url, text=text, image=p["image"]))
        if not prof.posts and not prof.details:
            prof.error = "contenu masqué sans connexion"
    except Exception as e:  # noqa: BLE001
        prof.error = f"{e.__class__.__name__} : {str(e)[:120]}"
    finally:
        ctx.close()
    return prof


HANDLERS = {"instagram": instagram, "facebook": facebook}


def _read_alone(network: str, url: str) -> SocialProfile:
    """Un navigateur par réseau : Playwright (API synchrone) reste dans le fil qui l'a créé."""
    from .browser import browser
    with browser() as b:
        return HANDLERS[network](b, url)


def collect_social(links: dict[str, str], max_browsers: int = 2) -> list[SocialProfile]:
    """Instagram et Facebook, en parallèle si max_browsers ≥ 2 (un fil et un navigateur chacun)."""
    todo = [(n, u) for n, u in links.items() if n in HANDLERS]
    if not todo:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(len(todo), max_browsers))) as ex:
        return list(ex.map(lambda nu: _read_alone(*nu), todo))
