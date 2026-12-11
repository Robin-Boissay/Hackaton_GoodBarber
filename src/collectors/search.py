"""Découverte Web multi-fournisseurs (Tavily / Serper / Brave + fallback gratuit DuckDuckGo HTML)."""

from __future__ import annotations

import re
import unicodedata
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


def _compact_slug(text: str | None) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", t)


def _query_targets_host(host: str, query: str, *, exact_only: bool = False) -> bool:
    """True si la requête vise explicitement le domaine lui-même (ex. « corse matin » → corsematin.com,
    « visit corsica » → visit-corsica.com) afin qu'un média ou annuaire recherché directement ne soit pas relégué."""
    compact_q = _compact_slug(query)
    if not compact_q:
        return False
    clean_host = host.lower().removeprefix("www.")
    parts = [p for p in clean_host.split(".") if p]
    if not parts:
        return False
    raw_stem = parts[-3] if len(parts) >= 3 and len(parts[-2]) <= 3 else parts[-2] if len(parts) >= 2 else parts[0]
    stem = _compact_slug(raw_stem)
    full_host = _compact_slug(clean_host)
    if compact_q in (stem, full_host):
        return True
    if not exact_only and ((len(stem) >= 5 and stem in compact_q) or (len(full_host) >= 5 and full_host in compact_q)):
        return True
    return False


def is_excluded_search_host(url: str, query: str = "") -> bool:
    """True pour les pages internes de moteurs/agrégateurs (ex. tavily.com/knowledge/company/...)
    sauf si l'utilisateur recherche explicitement ce domaine."""
    host = urlparse(url).netloc.lower().removeprefix("www.")
    q_low = (query or "").lower()
    for dom in EXCLUDED_SEARCH_DOMAINS:
        if host == dom or host.endswith(f".{dom}"):
            stem = dom.split(".")[0]
            if stem not in q_low and not _query_targets_host(host, query, exact_only=True):
                return True
    return False


def classify_discovered_url(url: str, query: str = "") -> SourceCategory:
    host = urlparse(url).netloc.lower()
    if "wikipedia.org" in host:
        return "web_search" if _query_targets_host(host, query, exact_only=True) else "wikipedia"
    if any(s in host for s in SOCIAL_HINTS):
        return "web_search" if _query_targets_host(host, query, exact_only=True) else "social"
    if any(p in host for p in PRESS_HINTS):
        return "web_search" if _query_targets_host(host, query) else "press"
    if any(d in host for d in DIRECTORY_HINTS):
        return "web_search" if _query_targets_host(host, query) else "directory"
    return "web_search"


def is_valid_official_website(url: str | None, query: str = "") -> bool:
    """True si l'URL peut être le vrai site officiel de l'entité (ni Tavily, ni annuaire, ni réseau social,
    sauf si l'utilisateur recherche explicitement ce média ou cette plateforme)."""
    if not url or not url.startswith(("http://", "https://")):
        return False
    if is_excluded_search_host(url, query):
        return False
    return classify_discovered_url(url, query) == "web_search"


async def _search_tavily(query: str, api_key: str, client: httpx.AsyncClient, limit: int) -> list[CollectedSource]:
    exclude = [d for d in EXCLUDED_SEARCH_DOMAINS if d.split(".")[0] not in (query or "").lower()]
    payload: dict[str, object] = {
        "api_key": api_key,
        "query": query,
        "topic": "general",
        "country": "france",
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
                category=classify_discovered_url(u, query),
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
                category=classify_discovered_url(u, query),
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
                category=classify_discovered_url(u, query),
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
                category=classify_discovered_url(target, query),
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


# ---------------------------------------------------------------------------------------------------------------------
# Site officiel de secours : quand la recherche Google de Gemini (quota 429) et les moteurs (DuckDuckGo anti-robot,
# pas de clé Tavily/Serper/Brave) ne donnent rien, on propose quelques adresses puis on ne garde qu'un site VÉRIFIÉ
# (page en ligne qui porte le nom de la marque). Aucune adresse n'est retenue sans cette vérification.
# ---------------------------------------------------------------------------------------------------------------------
import asyncio as _asyncio
import re as _re
import unicodedata as _ud

# extensions qui peuvent « terminer » un nom de marque : Fulllife -> full.life, Cafeparis -> cafe.paris
_NAME_TLDS = ("life", "shop", "store", "studio", "design", "paris", "corsica", "bzh", "art", "eco", "bio", "app",
              "tech", "club", "fashion", "beauty", "coffee", "cafe", "bar", "wine", "surf", "bike", "golf", "fit",
              "care", "games", "game", "world", "team", "agency", "media", "events", "travel", "house", "home")
_PARKED = ("domain is for sale", "buy this domain", "domaine est à vendre", "ce domaine est à vendre", "parked free",
           "hugedomains", "sedo.com", "dan.com", "afternic", "this domain may be for sale", "godaddy.com/domains")


def _slug(text: str | None) -> str:
    t = _ud.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return _re.sub(r"[^a-z0-9]", "", t)


def official_site_candidates(name: str) -> list[str]:
    """Adresses plausibles déduites du nom (à vérifier) : fulllife -> full.life, fulllife.com, fulllife.fr…"""
    words = [w for w in _re.findall(r"[a-z0-9]+", _ud.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower())]
    if not words:
        return []
    joined, hyph = "".join(words), "-".join(words)
    hosts: list[str] = []
    for t in _NAME_TLDS:
        if joined.endswith(t) and len(joined) - len(t) >= 3:
            hosts.append(f"{joined[:-len(t)]}.{t}")
    hosts += [f"{joined}.com", f"{joined}.fr", f"{joined}.shop", f"{joined}.store", f"{joined}.co"]
    if len(words) > 1:
        hosts += [f"{hyph}.com", f"{hyph}.fr"]
    return list(dict.fromkeys(f"https://{h}" for h in hosts))


async def _gemini_site_candidates(name: str, description: str | None, settings: Settings) -> list[str]:
    """Adresses proposées par Gemini SANS recherche Google (utilisable même quand le quota de recherche est épuisé)."""
    if not getattr(settings, "gemini_api_key", None):
        return []
    from src.planner.llm_client import call_gemini_strict_json  # import local : évite une dépendance circulaire

    system = ("Tu connais les sites web des marques, entreprises, commerces et organisations. Réponds en JSON "
              '{"candidates": ["https://…"]} avec au plus 3 adresses de page d\'accueil du site OFFICIEL, de la plus '
              "probable à la moins probable. Jamais d'annuaire, de réseau social ni de marketplace. "
              'Si tu ne sais pas, réponds {"candidates": []}.')
    user = f"Organisation : {name}" + (f"\nPrécision : {description}" if description else "")
    try:
        resp = await call_gemini_strict_json(system, user, settings, temperature=0.0, timeout_sec=15.0, max_retries=1)
    except Exception:  # noqa: BLE001 - quota, réseau… : on se contente des adresses déduites du nom
        return []
    urls = (resp.data or {}).get("candidates") if resp else None
    return [u.strip() for u in urls or [] if isinstance(u, str) and u.strip().startswith(("http://", "https://"))][:3]


async def _verify_official_site(url: str, name: str, client: httpx.AsyncClient) -> tuple[int, str, str] | None:
    """(score, adresse finale, titre) si la page est en ligne et porte le nom de la marque ; sinon None."""
    from src.config import BROWSER_USER_AGENT

    brand = _slug(name)
    if len(brand) < 3:
        return None
    try:
        resp = await client.get(url, headers={"User-Agent": BROWSER_USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5"},
                                follow_redirects=True, timeout=6.0)
    except Exception:  # noqa: BLE001
        return None
    if resp.status_code >= 400 or "html" not in resp.headers.get("content-type", ""):
        return None
    html = resp.text[:300_000]
    low = html.lower()
    if any(p in low for p in _PARKED):
        return None
    soup = BeautifulSoup(html, "html.parser")
    title = (soup.title.get_text(" ", strip=True) if soup.title else "")[:200]
    metas = " ".join(m.get("content", "") for m in soup.find_all("meta")
                     if (m.get("property") or m.get("name") or "").lower() in ("og:site_name", "og:title", "application-name"))
    final = str(resp.url)
    host = urlparse(final).netloc.lower().removeprefix("www.")
    if is_excluded_search_host(final, name) or classify_discovered_url(final, name) != "web_search":
        return None
    score = 0
    if brand in _slug(metas):
        score += 3
    if brand in _slug(title):
        score += 2
    if brand in _slug(host):
        score += 1
    if score < 2:  # le nom doit apparaître dans la page elle-même, pas seulement dans l'adresse
        return None
    return score, f"{urlparse(final).scheme}://{urlparse(final).netloc}/", title


async def find_official_website(
    name: str,
    description: str | None,
    client: httpx.AsyncClient,
    settings: Settings,
) -> tuple[str | None, list[CollectedSource]]:
    """Site officiel de secours : propositions Gemini (sans recherche) + adresses déduites du nom, toutes vérifiées."""
    if not name or not name.strip():
        return None, []
    suggested = await _gemini_site_candidates(name, description, settings)
    candidates = list(dict.fromkeys([*suggested, *official_site_candidates(name)]))[:12]
    results = await _asyncio.gather(*(_verify_official_site(u, name, client) for u in candidates))
    best: tuple[int, str, str] | None = None
    for url, res in zip(candidates, results):
        if res is None:
            continue
        score = res[0] + (1 if url in suggested else 0)
        if best is None or score > best[0]:
            best = (score, res[1], res[2])
    tried = f"{len(candidates)} adresse(s) testée(s) ({len(suggested)} proposée(s) par Gemini, le reste déduit du nom)"
    if not best:
        return None, [CollectedSource(url=f"probe://{quote_plus(name)}", category="web_search", label="official_site_probe",
                                      status="failed", error=f"site officiel introuvable : {tried}")]
    return best[1], [CollectedSource(url=best[1], category="web_search", label="official_site_probe", title=best[2] or best[1],
                                     status="ok", items=1, snippet=f"site officiel vérifié (nom de la marque dans la page) · {tried}")]
