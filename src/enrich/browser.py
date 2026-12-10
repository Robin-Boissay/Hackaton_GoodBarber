"""Navigateur Chromium sans interface (Playwright), partagé par la mesure de DA et les réseaux.

On se comporte comme un visiteur : un chargement de page, refus des cookies optionnels
(acceptation seulement si aucun bouton de refus n'existe), pas de connexion.
"""
from __future__ import annotations

import random
import threading
import re
import time
from contextlib import contextmanager
from typing import Iterator

from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

from src.config import BROWSER_USER_AGENT, MOBILE_USER_AGENT

# On cherche les boutons largement (le nom accessible inclut souvent un aria-label explicatif,
# ex. « Continuer sans accepter - Fermer le widget sans consentement »), puis on n'en clique un
# que si son TEXTE VISIBLE est exactement un libellé de consentement (symboles tolérés autour) :
# « Accepter les cookies YouTube » ou « Refuser et paramétrer » ne doivent jamais être cliqués.
REFUSE_WORDS = (r"tout refuser|refuser( les cookies( optionnels)?)?|continuer sans accepter|je refuse|"
                r"reject all|decline( optional cookies)?|nécessaires uniquement|uniquement les cookies nécessaires")
ACCEPT_WORDS = (r"tout accepter|accepter( tout| et fermer)?|j'accepte|ok pour moi|ok|accept all|"
                r"autoriser( tous les cookies)?|consent|j'ai compris|d'accord")
REFUSE = re.compile(rf"^\W*({REFUSE_WORDS})\W*$", re.I)
ACCEPT = re.compile(rf"^\W*({ACCEPT_WORDS})\W*$", re.I)
_BROAD = {REFUSE: re.compile(rf"\b({REFUSE_WORDS})\b", re.I), ACCEPT: re.compile(rf"\b({ACCEPT_WORDS})\b", re.I)}


_START_LOCK = threading.Lock()
_VISITOR: dict[int, bool] = {}  # navigateur -> site autorisé par le client


@contextmanager
def browser(as_visitor: bool = False) -> Iterator[Browser]:
    """Un navigateur par fil. Les démarrages sont faits l'un après l'autre : plusieurs pilotes Playwright
    lancés au même instant depuis des fils différents peuvent se gêner (erreurs JSON au démarrage).

    as_visitor : site autorisé par le client. Nouveau mode sans fenêtre de Chromium et identité d'un Chrome
    ordinaire, sinon certains pare-feu (ex. edf.fr) refusent CSS, polices et logo à « HeadlessChrome »."""
    with _START_LOCK:
        p = sync_playwright().start()
        try:
            if as_visitor:
                try:
                    b = p.chromium.launch(channel="chromium")
                except Exception:  # noqa: BLE001 - version de Playwright sans ce mode
                    b = p.chromium.launch()
            else:
                b = p.chromium.launch()
        except Exception:
            p.stop()
            raise
    _VISITOR[id(b)] = as_visitor
    try:
        yield b
    finally:
        _VISITOR.pop(id(b), None)
        try:
            b.close()
        finally:
            p.stop()


def desktop(b: Browser) -> BrowserContext:
    ua = {"user_agent": BROWSER_USER_AGENT} if _VISITOR.get(id(b)) else {}
    return b.new_context(locale="fr-FR", viewport={"width": 1366, "height": 860},
                         timezone_id="Europe/Paris", **ua)


def mobile(b: Browser) -> BrowserContext:
    ua = {"user_agent": MOBILE_USER_AGENT} if _VISITOR.get(id(b)) else {}
    return b.new_context(locale="fr-FR", viewport={"width": 390, "height": 844}, device_scale_factor=2,
                         is_mobile=True, has_touch=True, timezone_id="Europe/Paris", **ua)


def dismiss_cookies(page: Page) -> str | None:
    """Ferme le bandeau de consentement comme le ferait un visiteur. Renvoie le libellé cliqué."""
    for pattern in (REFUSE, ACCEPT):
        for frame in [page.main_frame, *page.frames[1:4]]:  # certaines CMP sont dans un iframe
            for role in ("button", "link"):  # « Continuer sans accepter » est souvent un lien
                try:
                    found = frame.get_by_role(role, name=_BROAD[pattern])
                    for k in range(min(found.count(), 6)):
                        el = found.nth(k)
                        if not el.is_visible():
                            continue
                        label = el.inner_text(timeout=1000).strip()
                        if pattern.match(label):
                            el.click(timeout=2000)
                            page.wait_for_timeout(800)
                            return label
                except Exception:  # noqa: BLE001 - un bandeau récalcitrant ne doit pas bloquer
                    continue
    return None


def dismiss_cookies_patiently(page: Page, tries: int = 3, interval_ms: int = 800) -> str | None:
    """Certaines CMP (Axeptio, Didomi…) s'affichent plusieurs secondes après le chargement."""
    for _ in range(tries):
        label = dismiss_cookies(page)
        if label:
            return label
        page.wait_for_timeout(interval_ms)
    return None


CHALLENGE_TITLES = re.compile(r"just a moment|un instant|vérification de sécurité|attention required|"
                              r"security check|access denied|accès refusé|checking your browser", re.I)


class Challenged(Exception):
    """Le site présente une vérification anti-robot (Cloudflare, DataDome…) : on ne la contourne pas."""


def is_challenge(page: Page) -> bool:
    try:
        if CHALLENGE_TITLES.search(page.title() or ""):
            return True
        return bool(page.query_selector(
            "iframe[src*='challenges.cloudflare.com'], #challenge-form, .cf-turnstile, #cf-wrapper, "
            "iframe[src*='captcha-delivery.com'], #px-captcha"))
    except Exception:  # noqa: BLE001 - page en cours de navigation
        return False


def open_page(ctx: BrowserContext, url: str, settle_ms: int = 1200, challenge_wait_ms: int = 6000) -> Page:
    page = ctx.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    try:
        page.wait_for_load_state("networkidle", timeout=4000)
    except Exception:  # noqa: BLE001 - sites qui ne se stabilisent jamais (vidéos, chat)
        pass
    # une vérification « automatique » se valide seule chez un vrai visiteur : on attend, sans rien cliquer
    waited = 0
    while is_challenge(page) and waited < challenge_wait_ms:
        page.wait_for_timeout(1000)
        waited += 1000
    if is_challenge(page):
        page.close()
        raise Challenged(f"vérification anti-robot sur {url}")
    page.wait_for_timeout(settle_ms)
    dismiss_cookies(page)
    return page


def human_pause(lo: float = 0.8, hi: float = 1.6) -> None:
    time.sleep(random.uniform(lo, hi))
