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
EXCLUDED_SEARCH_DOMAINS: tuple[str, ...] = (
    "tavily.com",
    "perplexity.ai",
    "duckduckgo.com",
    "google.com",
    "bing.com",
    "yahoo.com",
)

DIRECTORY_HINTS = (
    "tavily.com",
    "pagesjaunes",
    "societe.com",
    "societe.ninja",
    "pappers.fr",
    "tripadvisor",
    "yelp",
    "annuaire",
    "visit-corsica",
    "service-public.fr",
    "infogreffe",
    "infonet.fr",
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
    "118000.fr",
    "helloasso.com",
    "verif.com",
    "manageo.fr",
    "cylex",
    "hoodspot.fr",
    "justacote.com",
    "crunchbase.com",
    "zoominfo.com",
    "apollo.io",
    "rocketreach.co",
    "signalhire.com",
    "dnb.com",
    "kompass.com",
    "europages.",
    "pitchbook.com",
    "owler.com",
    "craft.co",
    "tracxn.com",
    "cbinsights.com",
    "similarweb.com",
    "trustpilot.",
    "glassdoor.",
    "indeed.",
    "g2.com",
    "capterra.",
    "welcometothejungle.com",
    "data.gouv.fr",
    "entreprises.lefigaro.fr",
    "horaires.lefigaro.fr",
    "score3.fr",
    "dirigeant.com",
    "net1901.org",
    "gralon.net",
    "linternaute.com",
    "thefork.",
    "lafourchette.",
    "restaurantguru.",
    "ubereats.",
    "deliveroo.",
    "just-eat.",
    "guide.michelin.com",
    "ouvert-ou-ferme.",
    "mon-horaire.",
    "cybo.com",
    "directferries.",
    "ferryhopper.",
    "aferry.",
    "rome2rio.",
    "omio.",
    "viamichelin.",
    "france-voyage.",
    "lonelyplanet.",
    "skyscanner.",
    "expedia.",
    "avis-verifies.",
    "societeinfo.",
)
SOCIAL_HINTS = (
    "instagram.com",
    "facebook.com",
    "fb.com",
    "linkedin.com",
    "youtube.com",
    "youtu.be",
    "x.com",
    "twitter.com",
    "tiktok.com",
)


def is_excluded_search_host(url: str, query: str = "") -> bool:
    """True pour les pages internes de moteurs/agrégateurs (ex. tavily.com/knowledge/company/...)
    sauf si l'utilisateur recherche explicitement ce domaine."""
    host = urlparse(url).netloc.lower().removeprefix("www.")
    q_low = (query or "").lower()
    for dom in EXCLUDED_SEARCH_DOMAINS:
        if host == dom or host.endswith(f".{dom}"):
            stem = dom.split(".")[0]
            if stem not in q_low:
                return True
    return False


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


def is_valid_official_website(url: str | None, query: str = "") -> bool:
    """True si l'URL peut être le vrai site officiel de l'entité (ni Tavily, ni annuaire, ni réseau social)."""
    if not url or not url.startswith(("http://", "https://")):
        return False
    if is_excluded_search_host(url, query):
        return False
    return classify_discovered_url(url) == "web_search"


async def _search_tavily(query: str, api_key: str, client: httpx.AsyncClient, limit: int) -> list[CollectedSource]:
    exclude = [d for d in EXCLUDED_SEARCH_DOMAINS if d.split(".")[0] not in (query or "").lower()]
    payload: dict[str, object] = {
        "api_key": api_key,
        "query": query,
        "max_results": limit,
        "search_depth": "basic",
    }
    if exclude:
        payload["exclude_domains"] = exclude
    resp = await client.post("https://api.tavily.com/search", json=payload)
    resp.raise_for_status()
    out: list[CollectedSource] = []
    for item in resp.json().get("results", []):
        u = item.get("url")
        if not u or is_excluded_search_host(u, query):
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
            hits = await _search_tavily(query, settings.tavily_api_key, client, limit)
        elif settings.serper_api_key:
            hits = await _search_serper(query, settings.serper_api_key, client, limit)
        elif settings.brave_search_api_key:
            hits = await _search_brave(query, settings.brave_search_api_key, client, limit)
        else:
            hits = await _search_duckduckgo_html(query, client, limit)
        return [h for h in hits if h.status != "ok" or not is_excluded_search_host(h.url, query)]
    except Exception as exc:
        return [
            CollectedSource(
                url=f"search://{quote_plus(query)}",
                category="web_search",
                status="failed",
                error=str(exc),
            )
        ]
