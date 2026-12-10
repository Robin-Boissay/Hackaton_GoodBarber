"""Découverte Web multi-fournisseurs (Tavily / Serper / Brave + fallback gratuit DuckDuckGo HTML)."""

from __future__ import annotations

from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

from src.config import Settings
from src.models.collected import CollectedSource, SourceCategory

PRESS_HINTS = (
    "corsematin",
    "francebleu",
    "francetvinfo",
    "lemonde",
    "lefigaro",
    "ouest-france",
    "bfmtv",
    "actu.fr",
    "alta-frequenza",
    "corsenetinfos",
)
DIRECTORY_HINTS = (
    "pagesjaunes",
    "societe.com",
    "pappers.fr",
    "tripadvisor",
    "yelp",
    "annuaire",
    "visit-corsica",
    "service-public.fr",
    "infogreffe",
    "komoot",
    "visorando",
    "alltrails",
    "petitfute",
    "routard.com",
    "booking.com",
    "airbnb.",
    "getyourguide",
    "viator.com",
    "mappy.com",
    "118712.fr",
    "helloasso.com",
    "verif.com",
    "manageo.fr",
    "cylex",
    "hoodspot.fr",
    "justacote.com",
)
SOCIAL_HINTS = (
    "instagram.com",
    "facebook.com",
    "linkedin.com",
    "youtube.com",
    "x.com",
    "twitter.com",
    "tiktok.com",
)


def classify_discovered_url(url: str) -> SourceCategory:
    host = urlparse(url).netloc.lower()
    if "wikipedia.org" in host:
        return "wikipedia"
    if any(s in host for s in SOCIAL_HINTS):
        return "social"
    if any(p in host for p in PRESS_HINTS):
        return "press"
    if any(d in host for d in DIRECTORY_HINTS):
        return "directory"
    return "web_search"


async def _search_tavily(query: str, api_key: str, client: httpx.AsyncClient, limit: int) -> list[CollectedSource]:
    resp = await client.post(
        "https://api.tavily.com/search",
        json={"api_key": api_key, "query": query, "max_results": limit, "search_depth": "basic"},
    )
    resp.raise_for_status()
    out: list[CollectedSource] = []
    for item in resp.json().get("results", []):
        u = item.get("url")
        if not u:
            continue
        out.append(
            CollectedSource(
                url=u,
                category=classify_discovered_url(u),
                title=item.get("title"),
                snippet=(item.get("content") or "")[:800],
                label="tavily",
                status="ok",
            )
        )
    return out


async def _search_serper(query: str, api_key: str, client: httpx.AsyncClient, limit: int) -> list[CollectedSource]:
    resp = await client.post(
        "https://google.serper.dev/search",
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        json={"q": query, "gl": "fr", "hl": "fr", "num": limit},
    )
    resp.raise_for_status()
    out: list[CollectedSource] = []
    for item in resp.json().get("organic", [])[:limit]:
        u = item.get("link")
        if not u:
            continue
        out.append(
            CollectedSource(
                url=u,
                category=classify_discovered_url(u),
                title=item.get("title"),
                snippet=(item.get("snippet") or "")[:250],
                status="ok",
            )
        )
    return out


async def _search_brave(query: str, api_key: str, client: httpx.AsyncClient, limit: int) -> list[CollectedSource]:
    resp = await client.get(
        "https://api.search.brave.com/res/v1/web/search",
        headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
        params={"q": query, "count": limit, "country": "fr", "search_lang": "fr"},
    )
    resp.raise_for_status()
    out: list[CollectedSource] = []
    for item in (resp.json().get("web") or {}).get("results", [])[:limit]:
        u = item.get("url")
        if not u:
            continue
        out.append(
            CollectedSource(
                url=u,
                category=classify_discovered_url(u),
                title=item.get("title"),
                snippet=(item.get("description") or "")[:250],
                status="ok",
            )
        )
    return out


async def _search_duckduckgo_html(query: str, client: httpx.AsyncClient, limit: int) -> list[CollectedSource]:
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    resp = await client.get(url, follow_redirects=True)
    if resp.status_code == 202 or "anomaly-modal" in resp.text or "challenge" in resp.text[:2000].lower():
        raise RuntimeError(
            "DuckDuckGo a bloqué la requête (HTTP 202 anti-robot) — renseignez TAVILY_API_KEY (gratuit, 1000 req/mois) ou fournissez l'URL du site."
        )
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    out: list[CollectedSource] = []
    for res in soup.select(".result")[:limit]:
        a = res.select_one("a.result__a")
        if not a or not a.get("href"):
            continue
        raw_href = a["href"]
        parsed = urlparse(raw_href)
        if "duckduckgo.com" in parsed.netloc and "uddg" in parse_qs(parsed.query):
            target = unquote(parse_qs(parsed.query)["uddg"][0])
        else:
            target = raw_href
        if not target.startswith(("http://", "https://")):
            continue
        snip_el = res.select_one(".result__snippet")
        out.append(
            CollectedSource(
                url=target,
                category=classify_discovered_url(target),
                title=a.get_text(" ", strip=True),
                snippet=snip_el.get_text(" ", strip=True)[:250] if snip_el else None,
                status="ok",
            )
        )
    return out


async def discover_web_sources(
    query: str,
    client: httpx.AsyncClient,
    settings: Settings,
    limit: int = 8,
) -> list[CollectedSource]:
    """Découvre des URLs pertinentes (site officiel, presse, annuaires, réseaux) à partir d'une requête."""
    try:
        if settings.tavily_api_key:
            return await _search_tavily(query, settings.tavily_api_key, client, limit)
        if settings.serper_api_key:
            return await _search_serper(query, settings.serper_api_key, client, limit)
        if settings.brave_search_api_key:
            return await _search_brave(query, settings.brave_search_api_key, client, limit)
        return await _search_duckduckgo_html(query, client, limit)
    except Exception as exc:
        return [
            CollectedSource(
                url=f"search://{quote_plus(query)}",
                category="web_search",
                status="failed",
                error=str(exc),
            )
        ]
