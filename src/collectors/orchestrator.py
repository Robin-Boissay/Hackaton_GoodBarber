"""Orchestrateur asynchrone haute performance : parallélisme, timeouts stricts par source et cache TTL."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Coroutine, TypeVar
from urllib.parse import urlparse

import httpx

from src.collectors.feeds import fetch_google_news_rss, fetch_youtube_rss
from src.collectors.gemini_collector import (
    extract_with_gemini_from_sources,
    fetch_with_gemini,
    gemini_articles_to_rss,
    gemini_events_to_records,
    gemini_places_to_records,
)
from src.collectors.open_data import (
    fetch_api_adresse_fr,
    fetch_osm_location,
    fetch_service_public_directory,
    fetch_sirene_company,
    fetch_wikidata_entity,
    fetch_wikipedia_summary,
)
from src.collectors.search import (
    discover_web_sources,
    find_official_website,
    is_excluded_search_host,
    is_valid_official_website,
)
from src.collectors.web_extractor import crawl_website
from src.config import BROWSER_USER_AGENT, Settings
from src.models.collected import CollectedBundle, CollectedSource, EventRecord, PlaceRecord
from src.models.input import InputQuery
from src.utils.cache import TTLCache
from src.utils.matching import (
    GENERIC_BUSINESS_WORDS, is_generic_name, mentions_entity, postcode_of, same_entity, same_place, tokens,
)

T = TypeVar("T")
PER_SOURCE_TIMEOUT_SEC = 4.5


async def _with_timeout(coro: Coroutine[Any, Any, T], default: T, timeout: float = PER_SOURCE_TIMEOUT_SEC) -> T:
    try:
        return await asyncio.wait_for(coro, timeout=timeout)
    except Exception:
        return default


def _dedup(seq: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in seq:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _dedup_rss_items(items: list[Any]) -> list[Any]:
    seen_keys: set[str] = set()
    out: list[Any] = []
    for it in items:
        key = (it.title or "").strip().lower()[:80]
        if key and key not in seen_keys:
            seen_keys.add(key)
            out.append(it)
    return out


async def _validate_image_urls(
    urls: list[str], client: httpx.AsyncClient, max_valid: int = 10
) -> list[str]:
    """Vérifie en parallèle (HEAD 2s) que les images de la galerie répondent en 200 OK avec un content-type image."""
    candidates = [u for u in urls if u.startswith(("http://", "https://"))][: max_valid + 6]
    if not candidates:
        return []

    async def _check(u: str) -> str | None:
        try:
            r = await client.head(u, follow_redirects=True, timeout=2.0)
            if r.status_code == 200 and "image" in r.headers.get("content-type", "").lower():
                return u
        except Exception:
            return None
        return None

    checked = await asyncio.gather(*[_check(u) for u in candidates])
    valid = [u for u in checked if u]
    return valid[:max_valid]


SOCIAL_HOST_HINTS = ("instagram.com", "facebook.com", "fb.com", "x.com", "twitter.com", "tiktok.com",
                     "youtube.com", "linkedin.com", "tripadvisor.")


def _is_social(url: str) -> bool:
    return any(h in urlparse(url).netloc.lower() for h in SOCIAL_HOST_HINTS)


def _social_platform(url: str) -> str:
    host = urlparse(url).netloc.lower().removeprefix("www.").removeprefix("fr.").removeprefix("m.")
    return {"fb": "facebook", "twitter": "x"}.get(host.split(".")[0], host.split(".")[0])


def _reject_homonym(res: tuple, name: str, label_key: str) -> tuple:
    """Écarte un résultat Open Data dont le libellé ne correspond pas au nom recherché."""
    rec, src = res
    if rec is None or src is None:
        return res
    label = rec.structured_data.get(label_key)
    if same_entity(name, label):
        return res
    return None, src.model_copy(update={"status": "skipped", "error": f"homonyme écarté : {label}"})


def _skip(res: tuple, reason: str) -> tuple:
    rec, src = res
    if rec is None or src is None:
        return res
    return None, src.model_copy(update={"status": "skipped", "error": reason})


def _city_of(address: str | None) -> str | None:
    """« 6 Cr Paoli, 20250 Corte » → « Corte »."""
    m = re.search(r"\b\d{5}\s+(.+)$", address or "")
    return m.group(1).replace("Cedex", "").strip() if m else None


def _protect_sole_trader(rec) -> None:
    """Entreprise individuelle : le siège est souvent le domicile du dirigeant → commune seulement."""
    if rec is None:
        return
    sd = rec.structured_data
    if str(sd.get("nature_juridique") or "") != "1000":
        return
    commune = " ".join(filter(None, [sd.get("code_postal"), (sd.get("commune") or "").title()]))
    sd.update({"adresse": commune or None, "latitude": None, "longitude": None, "entrepreneur_individuel": True})
    rec.summary = f"{sd.get('nom_complet')} — entreprise individuelle, code NAF {sd.get('activite_principale')}, {commune}."


def _looks_like_public_body(query: InputQuery) -> bool:
    if query.entity_type_hint == "collectivite":
        return True
    blob = f"{query.name or ''} {query.description or ''}".lower()
    return any(k in blob for k in ("mairie", "commune", "ville de", "collectivité", "préfecture", "office de tourisme"))


def _pick_primary_website(
    query: InputQuery,
    discovered: list[CollectedSource],
    wikidata_site: str | None = None,
    service_public_site: str | None = None,
) -> str | None:
    q_label = query.name or query.display_label()
    for u in query.urls:
        if u.strip().startswith(("http://", "https://")) and not _is_social(u) and not is_excluded_search_host(u, q_label):
            return u.strip()
    if is_valid_official_website(service_public_site, q_label):
        return service_public_site
    if is_valid_official_website(wikidata_site, q_label):
        return wikidata_site
    candidates = [s for s in discovered
                  if s.status == "ok" and s.category in ("web_search", "press", "directory") and is_valid_official_website(s.url, q_label)]
    if not candidates:
        return None
    from src.collectors.prefill import score_discovery_hit

    best_i, best = max(
        enumerate(candidates),
        key=lambda ic: (
            _site_hit_score(ic[1], query, discovered),
            -score_discovery_hit(q_label, ic[1].url, "web_search", ic[1].title, ic[1].snippet)[1],
            -ic[0],
        ),
    )
    # Trop peu d'indices (comparateur, annuaire, homonyme) : mieux vaut la recherche de secours vérifiée
    if _site_hit_score(best, query, discovered) < 2:
        return None
    slug = re.sub(r"[^a-z0-9]", "", q_label.lower())
    host = re.sub(r"[^a-z0-9]", "", urlparse(best.url).netloc.lower())
    if slug and slug in host:  # domaine au nom de l'entité : on part toujours de la page d'accueil (pas /jobs, /about…)
        pu = urlparse(best.url)
        return f"{pu.scheme}://{pu.netloc}/"
    return _site_root(best.url)


def _site_root(url: str) -> str:
    """« https://full.life/en/collections/t-shirts » -> « https://full.life/ » : on crawle l'accueil, en français
    par défaut (les versions /en, /de… dupliquent les contenus dans une autre langue)."""
    pu = urlparse(url)
    first = pu.path.strip("/").split("/")[0].lower() if pu.path.strip("/") else ""
    if re.fullmatch(r"[a-z]{2}(-[a-z]{2})?", first) and first not in ("fr", "fr-fr") or pu.path.strip("/").count("/") >= 1:
        return f"{pu.scheme}://{pu.netloc}/"
    return url


def _site_hit_score(hit: CollectedSource, query: InputQuery, all_hits: list[CollectedSource]) -> int:
    """Départage les homonymes (« Fulllife » ≠ « Full Life » ≠ « Full-Life ») au lieu de prendre le 1er résultat."""
    from src.collectors.prefill import _FRENCH_TEXT_RE, PREFERRED_FR_TLDS, _registrable_parts, is_exact_brand_domain

    name = (query.name or query.display_label() or "").strip().lower()
    title = (hit.title or "").lower()
    parsed = urlparse(hit.url)
    host = parsed.netloc.lower().removeprefix("www.")
    path = parsed.path.strip("/")
    sub, _, tld = _registrable_parts(host)
    score = 0
    exact_title = bool(name) and bool(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", title))
    if exact_title:
        score += 3  # nom écrit exactement comme demandé
    if re.search(r"\b(official|officiel|officielle|site officiel)\b", title):
        score += 2
    slug = re.sub(r"[^a-z0-9]", "", name)
    host_match = bool(slug) and slug in re.sub(r"[^a-z0-9]", "", host)
    exact_domain = is_exact_brand_domain(name, host)
    if exact_domain:
        score += 2  # domaine exact ou domain hack (ex. full.life pour « fulllife »)
    if host_match or exact_domain:
        score += 1
        if path.count("/") == 0:
            score += 1  # page d'accueil (ou /fr, /en) d'un domaine au nom de l'entité
    elif path.count("/") >= 1:
        score -= 2  # page profonde d'un site tiers qui parle de l'entité (comparateur, annuaire, presse)
    if exact_title or host_match or exact_domain:
        low_path = path.lower()
        is_french = (
            tld in PREFERRED_FR_TLDS
            or sub == "fr"
            or low_path == "fr"
            or low_path.startswith("fr/")
            or bool(_FRENCH_TEXT_RE.search(f"{hit.title or ''} {hit.snippet or ''}"))
        )
        if is_french:
            score += 3  # départage un site français devant un homonyme anglophone (ex. full.life vs fulllife.org)
    same_host = sum(1 for h in all_hits if h.status == "ok" and urlparse(h.url).netloc.lower().removeprefix("www.") == host)
    if host_match:  # plusieurs pages du même site (au nom de l'entité) = site de référence ; pas pour un site de presse
        score += min(2, same_host - 1)
    if query.description:
        desc_tokens = {t for t in re.findall(r"\w{4,}", query.description.lower())}
        blob = f"{title} {(hit.snippet or '').lower()}"
        score += min(3, sum(1 for t in desc_tokens if t in blob))
    return score


async def _geocode_address(
    address: str,
    client: httpx.AsyncClient,
    cache: TTLCache,
) -> tuple[float | None, float | None, str | None, CollectedSource | None]:
    """Géocode une adresse réelle via API Adresse (France, 50 req/s) puis fallback OSM Nominatim."""
    empty_od = (None, CollectedSource(url="timeout://geocode", category="open_data_adresse", status="failed", error="timeout"))
    geo_rec, geo_src = await _with_timeout(fetch_api_adresse_fr(address, client, cache=cache), empty_od)
    if geo_rec is not None and geo_rec.structured_data.get("lat") is not None:
        sd = geo_rec.structured_data
        # Vérifier la cohérence si un code postal est présent dans l'adresse source
        if same_place(address, str(sd.get("label") or "")) is not False:
            return float(sd["lat"]), float(sd["lng"]), str(sd.get("label") or address), geo_src
    # Fallback OSM Nominatim (utile pour les adresses hors France ou lieux-dits)
    osm_rec, osm_src = await _with_timeout(fetch_osm_location(address, client, cache=cache), empty_od)
    if osm_rec is not None and osm_rec.structured_data.get("lat") is not None:
        sd = osm_rec.structured_data
        return float(sd["lat"]), float(sd["lng"]), str(sd.get("display_name") or address), osm_src
    return None, None, None, geo_src


CONFLICTING_CITIES = frozenset(
    tokens(
        "paris lyon marseille toulouse bordeaux lille nice nantes strasbourg montpellier "
        "rennes reims toulon grenoble dijon angers nimes ajaccio bastia calvi bonifacio "
        "corte sartene bruxelles geneve lausanne montreal londres madrid rome"
    )
)


def _location_tokens(desc: str | None, entity_name: str) -> set[str]:
    if not desc or not desc.strip():
        return set()
    return (tokens(desc) - GENERIC_BUSINESS_WORDS) - tokens(entity_name)


def _text_conflicts_location(blob: str, loc_tokens: set[str], loc_ref: str) -> bool:
    """True si un texte/site appartient manifestement à une autre ville/zone que la localisation demandée."""
    if not loc_tokens and not postcode_of(loc_ref):
        return False
    bt = tokens(blob)
    if loc_tokens and (loc_tokens & bt):
        return False
    if same_place(loc_ref, blob) is False:
        return True
    other_cities = (bt & CONFLICTING_CITIES) - loc_tokens
    return bool(other_cities)


def _filter_hits_by_location(
    hits: list[CollectedSource],
    loc_tokens: set[str],
    loc_ref: str,
) -> tuple[list[CollectedSource], list[CollectedSource]]:
    """Sépare les résultats cohérents géographiquement des homonymes d'une autre ville (ex. Paris vs Corte)."""
    if not loc_tokens and not postcode_of(loc_ref):
        return hits, []
    kept: list[CollectedSource] = []
    skipped: list[CollectedSource] = []
    for h in hits:
        if h.status != "ok":
            kept.append(h)
            continue
        blob = f"{h.title or ''} {h.snippet or ''} {h.url}"
        if _text_conflicts_location(blob, loc_tokens, loc_ref):
            skipped.append(
                h.model_copy(update={"status": "skipped", "error": "homonyme géographique écarté (autre ville)"})
            )
        else:
            kept.append(h)
    return kept, skipped


def _site_crawl_conflicts_location(pages: list[Any], loc_tokens: set[str], loc_ref: str) -> bool:
    """Vérifie après crawl d'un site découvert automatiquement qu'il ne correspond pas à une autre ville."""
    if not pages or (not loc_tokens and not postcode_of(loc_ref)):
        return False
    for p in pages:
        for addr in p.addresses:
            if same_place(loc_ref, addr) is False:
                return True
    blob = " ".join(
        [
            *(p.title for p in pages[:2]),
            *(p.meta_description for p in pages[:2]),
            *(para for p in pages[:2] for para in p.paragraphs[:4]),
            *(addr for p in pages for addr in p.addresses[:3]),
        ]
    )
    return _text_conflicts_location(blob, loc_tokens, loc_ref)


async def _collect_gemini_hybrid(
    query: InputQuery,
    settings: Settings,
    ttl_cache: TTLCache,
) -> tuple[CollectedBundle | None, list[CollectedSource]]:
    """Mode hybride : Appel Gemini #1 (ou Tavily + Extraction Gemini) + APIs sûres (Site web, SIRENE, API Adresse, YouTube RSS)."""
    label = query.display_label()
    entity_name = query.name or label
    desc = (query.description or "").strip()
    # Point 1 : inclure la ville/description dans la recherche UNIQUEMENT si elle est renseignée
    search_terms = " ".join(
        part.strip()
        for part in [
            query.name or "",
            desc,
            *[r for r in query.references[:2] if not r.strip().startswith("http")],
        ]
        if part and part.strip()
    ) or label
    given_social = [u.strip() for u in [*query.urls, *query.references] if u.strip().startswith("http") and _is_social(u)]
    user_site_urls = [u.strip() for u in query.urls if u.strip().startswith(("http://", "https://")) and not _is_social(u)]

    # Point 3 : si commerce sans site web officiel (coché ou réseaux sociaux fournis sans site web), ne jamais greffer de site homonyme
    skip_auto_website = bool(query.no_official_website) or (bool(given_social) and not user_site_urls)
    loc_tokens = _location_tokens(desc, entity_name)

    ua = BROWSER_USER_AGENT if query.authorized_site else settings.user_agent
    headers = {"User-Agent": ua, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5"}
    timeout = httpx.Timeout(min(settings.http_timeout_seconds, 6.0))
    empty_od = (None, CollectedSource(url="timeout://open_data", category="open_data_sirene", status="failed", error="timeout"))

    async with httpx.AsyncClient(headers=headers, timeout=timeout, follow_redirects=True) as client:
        # Point 1 : si une ville/description est renseignée, résoudre son code postal via API Adresse pour filtrer SIRENE
        hint_cp: str | None = postcode_of(desc) if desc else None
        if desc and not hint_cp:
            geo_hint, _ = await _with_timeout(fetch_api_adresse_fr(desc, client, cache=ttl_cache), empty_od, timeout=2.5)
            if geo_hint is not None:
                sd_geo = geo_hint.structured_data
                if (sd_geo.get("score") or 0) >= 0.55 and sd_geo.get("postcode"):
                    hint_cp = str(sd_geo["postcode"])

        loc_ref = f"{hint_cp} {desc}".strip() if (desc and hint_cp and hint_cp not in desc) else desc
        sirene_query = entity_name if hint_cp else search_terms

        has_search_api = bool(settings.tavily_api_key or settings.serper_api_key or settings.brave_search_api_key)
        user_crawl_tasks = [
            _with_timeout(
                crawl_website(u, client, max_pages=settings.max_pages_per_site),
                ([], [], [], [CollectedSource(url=u, category="website", status="failed", error="timeout")]),
                timeout=max(settings.http_timeout_seconds, 6.0),
            )
            for u in user_site_urls[:2]
        ]

        extra_sources: list[CollectedSource] = []
        search_hits: list[CollectedSource] = []
        probed_site: str | None = None  # site officiel trouvé par la recherche de secours (vérifié)
        probed_attempted = False

        if has_search_api:
            # Option 1 (prioritaire si TAVILY/SERPER/BRAVE configuré) :
            # Recherche web fiable (ex. Tavily gratuit) + SIRENE (filtré par code postal si ville renseignée) + crawl immédiat -> Extraction Gemini 3.5 Flash-Lite
            phase_a = await asyncio.gather(
                _with_timeout(discover_web_sources(search_terms, client, settings, limit=8), [], timeout=10.0),
                _with_timeout(fetch_sirene_company(sirene_query, client, cache=ttl_cache, code_postal=hint_cp), empty_od),
                *user_crawl_tasks,
            )
            raw_hits = [h for h in phase_a[0] if h.status != "ok" or not is_excluded_search_host(h.url, entity_name)]
            sirene_res = phase_a[1]
            crawl_results = list(phase_a[2:])

            # Point 4 : écarter les homonymes géographiques des résultats de recherche avant crawl et extraction
            search_hits, skipped_geo_hits = _filter_hits_by_location(raw_hits, loc_tokens, loc_ref)
            extra_sources.extend(search_hits)
            extra_sources.extend(skipped_geo_hits)

            # Si un site officiel n'est PAS exclu (Point 3), vérifier la cohérence géographique (Point 4) avant de le crawler
            discovered_site: str | None = None
            if not skip_auto_website:
                cand_site = _pick_primary_website(query, search_hits)
                if cand_site and cand_site not in user_site_urls:
                    cand_host = urlparse(cand_site).netloc.lower().removeprefix("www.")
                    cand_hits = [
                        h for h in search_hits
                        if h.status == "ok" and urlparse(h.url).netloc.lower().removeprefix("www.") == cand_host
                    ]
                    # Si une ville est renseignée et que d'autres fiches la mentionnent mais pas ce site web, prudence
                    has_local_hits = bool(loc_tokens) and any(
                        h.status == "ok" and (loc_tokens & tokens(f"{h.title or ''} {h.snippet or ''} {h.url}"))
                        for h in search_hits
                    )
                    site_mentions_loc = not loc_tokens or any(
                        bool(loc_tokens & tokens(f"{h.title or ''} {h.snippet or ''} {h.url}"))
                        for h in cand_hits
                    )
                    if not (has_local_hits and not site_mentions_loc):
                        discovered_site = cand_site

            if discovered_site and discovered_site not in user_site_urls:
                site_crawl = await _with_timeout(
                    crawl_website(discovered_site, client, max_pages=settings.max_pages_per_site),
                    ([], [], [], [CollectedSource(url=discovered_site, category="website", status="failed", error="timeout")]),
                    timeout=max(settings.http_timeout_seconds, 6.0),
                )
                # Point 4 (contrôle post-crawl) : rejeter le site auto-découvert s'il est dans une autre ville
                if _site_crawl_conflicts_location(site_crawl[0], loc_tokens, loc_ref):
                    extra_sources.append(
                        CollectedSource(
                            url=discovered_site,
                            category="website",
                            status="skipped",
                            error="site homonyme géographique écarté après vérification",
                        )
                    )
                    discovered_site = None
                else:
                    crawl_results.append(site_crawl)

            crawled_pages = [p for pages, _, _, _ in crawl_results for p in pages]
            od_list = [sirene_res[0]] if sirene_res[0] is not None else []
            gem_res = await extract_with_gemini_from_sources(query, crawled_pages, search_hits, od_list, settings)
            if not gem_res.ok or gem_res.data is None:
                return None, extra_sources + gem_res.sources
        else:
            # Phase A : Gemini Search Grounding + SIRENE + crawl immédiat des URLs déjà fournies par l'utilisateur
            phase_a = await asyncio.gather(
                fetch_with_gemini(query, settings),
                _with_timeout(fetch_sirene_company(sirene_query, client, cache=ttl_cache, code_postal=hint_cp), empty_od),
                *user_crawl_tasks,
            )
            gem_res = phase_a[0]
            sirene_res = phase_a[1]
            crawl_results = list(phase_a[2:])

            # Si Google Search Grounding renvoie 429 (clé Gemini Free Tier) mais l'utilisateur a fourni une URL ou un SIRENE local :
            # extraction Gemini Free Tier directement depuis le site crawlé + SIRENE
            if not gem_res.ok or gem_res.data is None:
                extra_sources.extend(gem_res.sources)
                # Recherche Google indisponible : site officiel de secours (propositions vérifiées), puis crawl
                if not user_site_urls and not skip_auto_website:
                    probed_attempted = True
                    probe_site, probe_src = await _with_timeout(
                        find_official_website(entity_name, desc or None, client, settings), (None, []), timeout=25.0)
                    extra_sources.extend(probe_src)
                    if probe_site:
                        probed_site = probe_site
                        crawl_results.append(await _with_timeout(
                            crawl_website(probe_site, client, max_pages=settings.max_pages_per_site),
                            ([], [], [], [CollectedSource(url=probe_site, category="website", status="failed", error="timeout")]),
                            timeout=max(settings.http_timeout_seconds, 6.0),
                        ))
                if user_site_urls or probed_site or sirene_res[0] is not None:
                    crawled_pages = [p for pages, _, _, _ in crawl_results for p in pages]
                    od_list = [sirene_res[0]] if sirene_res[0] is not None else []
                    gem_res = await extract_with_gemini_from_sources(query, crawled_pages, [], od_list, settings)
                    if not gem_res.ok or gem_res.data is None:
                        return None, extra_sources + gem_res.sources
                else:
                    return None, extra_sources

        gem = gem_res.data
        if skip_auto_website:
            primary_site = None
        else:
            gem_site = gem.official_website if is_valid_official_website(gem.official_website, entity_name) else None
            auto_site = (_site_root(gem_site) if gem_site else None) or _pick_primary_website(query, search_hits) or probed_site
            if not auto_site and not user_site_urls and not probed_attempted:  # aucun moteur n'a donné le site : recherche de secours vérifiée
                probed_attempted = True
                auto_site, probe_src = await _with_timeout(
                    find_official_website(entity_name, desc or None, client, settings), (None, []), timeout=25.0)
                extra_sources.extend(probe_src)
            # Ne pas reprendre un site déjà écarté comme homonyme géographique
            skipped_urls = {s.url.rstrip("/") for s in extra_sources if s.status == "skipped"}
            if auto_site and auto_site.rstrip("/") in skipped_urls:
                auto_site = None
            primary_site = user_site_urls[0] if user_site_urls else auto_site

        # Phase B : Crawl du site officiel découvert par Gemini (logo, CSS, images, RSS, JSON-LD, SIRET)
        already_crawled = {p.url.rstrip("/") for pages, _, _, _ in crawl_results for p in pages} | {
            u.rstrip("/") for u in user_site_urls
        }
        if primary_site and primary_site.rstrip("/") not in already_crawled:
            site_crawl = await _with_timeout(
                crawl_website(primary_site, client, max_pages=settings.max_pages_per_site),
                ([], [], [], [CollectedSource(url=primary_site, category="website", status="failed", error="timeout")]),
                timeout=max(settings.http_timeout_seconds, 6.0),
            )
            if not user_site_urls and _site_crawl_conflicts_location(site_crawl[0], loc_tokens, loc_ref):
                extra_sources.append(
                    CollectedSource(
                        url=primary_site,
                        category="website",
                        status="skipped",
                        error="site homonyme géographique écarté après vérification",
                    )
                )
                primary_site = None
            else:
                crawl_results.append(site_crawl)

        # SIRET publié dans les mentions légales du site -> fiche SIRENE exacte sans homonyme
        site_sirens = _dedup([s for pages, _, _, _ in crawl_results for p in pages for s in p.legal_ids])
        current_siren = sirene_res[0].structured_data.get("siren") if sirene_res[0] else None
        matched_by_siret = False
        for siren in site_sirens[:3]:
            if siren == current_siren:
                matched_by_siret = True
                break
            cand = await _with_timeout(fetch_sirene_company(siren, client, cache=ttl_cache), empty_od)
            sd = cand[0].structured_data if cand[0] is not None else {}
            if sd.get("siren") != siren:
                continue
            if same_entity(entity_name, " ".join([sd.get("nom_complet") or "", *sd.get("enseignes", [])])) \
                    or str(sd.get("nature_juridique")) == "1000":
                sd["identifie_par"] = "SIRET publié sur le site"
                sirene_res, matched_by_siret = cand, True
                break
        if not matched_by_siret and sirene_res[0] is not None:
            sirene_res = _reject_homonym(sirene_res, entity_name, "nom_complet")

        site_addresses = _dedup([a for pages, _, _, _ in crawl_results for p in pages for a in p.addresses])
        all_candidate_addresses = _dedup(site_addresses + ([gem.contact.address] if gem.contact.address else []))
        place_ref = all_candidate_addresses[0] if all_candidate_addresses else loc_ref
        place_cp = postcode_of(place_ref) or hint_cp
        generic = is_generic_name(entity_name)
        city = _city_of(all_candidate_addresses[0]) if all_candidate_addresses else None
        place_words = (tokens(city) if city else tokens(query.description) - GENERIC_BUSINESS_WORDS) - tokens(entity_name)

        def place_ok(addr: str | None) -> bool:
            sp = same_place(place_ref, addr)
            if sp is not None:
                return sp
            return not generic or bool(place_words & tokens(addr))

        if not matched_by_siret and sirene_res[0] is not None:
            sd = sirene_res[0].structured_data
            where = " ".join(filter(None, [str(sd.get("adresse") or ""), str(sd.get("code_postal") or ""),
                                           str(sd.get("commune") or "")]))
            if not place_ok(where):
                sirene_res = _skip(sirene_res, f"homonyme écarté (autre lieu) : {sd.get('nom_complet')}, {where}")
        if not matched_by_siret and sirene_res[0] is None and place_cp:
            cand = await _with_timeout(
                fetch_sirene_company(search_terms, client, cache=ttl_cache, code_postal=place_cp), empty_od
            )
            if cand[0] is not None:
                sd = cand[0].structured_data
                if same_entity(entity_name, " ".join([sd.get("nom_complet") or "", *sd.get("enseignes", [])])):
                    sd["identifie_par"] = f"nom + code postal {place_cp}"
                    sirene_res = cand
        _protect_sole_trader(sirene_res[0])

        # Géocodage déterministe exact (API Adresse + fallback Nominatim) pour adresse principale, lieux & événements
        fallback_src_url = primary_site or (gem_res.grounding_urls[0]["url"] if gem_res.grounding_urls else f"gemini://google_search/{settings.gemini_model}")
        gem_places: list[PlaceRecord] = gemini_places_to_records(gem, fallback_src_url)
        gem_events: list[EventRecord] = gemini_events_to_records(gem, fallback_src_url)

        geo_sources: list[CollectedSource] = []
        primary_coords: dict[str, float] | None = None
        if sirene_res[0] and sirene_res[0].structured_data.get("latitude") and sirene_res[0].structured_data.get("longitude"):
            primary_coords = {
                "lat": float(sirene_res[0].structured_data["latitude"]),
                "lng": float(sirene_res[0].structured_data["longitude"]),
            }

        # Géocoder l'adresse principale publiée si pas de coordonnées (ou adresse site différente)
        if all_candidate_addresses:
            lat, lng, _, gsrc = await _geocode_address(all_candidate_addresses[0], client, ttl_cache)
            if gsrc is not None:
                geo_sources.append(gsrc)
            if lat is not None and lng is not None:
                primary_coords = {"lat": lat, "lng": lng}

        # Géocoder en parallèle les lieux et événements remontés par Gemini
        async def _geo_place(pl: PlaceRecord) -> PlaceRecord:
            lat, lng, _, gsrc = await _geocode_address(pl.address, client, ttl_cache)
            if gsrc is not None:
                geo_sources.append(gsrc)
            if lat is not None and lng is not None:
                return pl.model_copy(update={"latitude": lat, "longitude": lng})
            return pl

        async def _geo_event(ev: EventRecord) -> EventRecord:
            if not ev.address:
                return ev
            lat, lng, _, gsrc = await _geocode_address(ev.address, client, ttl_cache)
            if gsrc is not None:
                geo_sources.append(gsrc)
            if lat is not None and lng is not None:
                return ev.model_copy(update={"latitude": lat, "longitude": lng})
            return ev

        if gem_places:
            gem_places = list(await asyncio.gather(*[_geo_place(p) for p in gem_places[:6]]))
        if gem_events:
            gem_events = list(await asyncio.gather(*[_geo_event(e) for e in gem_events[:6]]))

        # YouTube RSS (sûr et gratuit) si détecté sur le site ou via Gemini
        yt_target: str | None = gem.social_links.get("youtube")
        if not yt_target:
            for pages, _, _, _ in crawl_results:
                for p in pages:
                    if "youtube" in p.social_links:
                        yt_target = p.social_links["youtube"]
                        break
                if yt_target:
                    break
        yt_items, yt_src = (
            await _with_timeout(
                fetch_youtube_rss(yt_target, client, max_items=5, cache=ttl_cache),
                ([], CollectedSource(url=yt_target, category="rss", status="failed", error="timeout")),
            )
            if yt_target
            else ([], None)
        )

    bundle = CollectedBundle(query_label=label, primary_website=primary_site)
    bundle.sources.extend(extra_sources)
    bundle.sources.extend(gem_res.sources)
    bundle.sources.extend(geo_sources)
    if sirene_res[1] is not None:
        bundle.sources.append(sirene_res[1])
    if sirene_res[0] is not None:
        bundle.open_data.append(sirene_res[0])
        sd = sirene_res[0].structured_data
        if sd.get("adresse"):
            bundle.addresses.append(str(sd["adresse"]))
    if yt_src is not None:
        bundle.sources.append(yt_src)
        bundle.youtube_videos.extend(yt_items)

    # Comptes sociaux : saisie utilisateur > site officiel > Tavily/recherche > Gemini
    for u in given_social:
        bundle.social_links[_social_platform(u)] = u
    for hit in search_hits:
        if hit.status == "ok" and hit.category == "social":
            bundle.social_links.setdefault(_social_platform(hit.url), hit.url)

    for pages, rss_items, events, crawl_sources in crawl_results:
        bundle.pages.extend(pages)
        bundle.rss_items.extend(rss_items)
        bundle.events.extend(events)
        bundle.sources.extend(crawl_sources)

    # Agrégation des articles, événements et lieux issus de Gemini
    bundle.rss_items.extend(gemini_articles_to_rss(gem, fallback_src_url))
    bundle.events.extend(gem_events)
    bundle.places.extend(gem_places)

    # Fusion signaux contacts / visuels / sociaux
    all_emails: list[str] = []
    all_phones: list[str] = []
    all_logos: list[str] = []
    all_colors: list[str] = []
    all_fonts: list[str] = []
    all_images: list[str] = []

    for page in bundle.pages:
        all_emails.extend(page.emails)
        all_phones.extend(page.phones)
        all_logos.extend(page.logo_candidates)
        all_colors.extend(page.css_colors)
        all_fonts.extend(page.fonts)
        all_images.extend(page.images)
        bundle.image_titles.update(page.image_titles)
        for platform, link in page.social_links.items():
            bundle.social_links.setdefault(platform, link)

    for platform, link in gem.social_links.items():
        bundle.social_links.setdefault(platform, link)

    if gem.contact.email:
        all_emails.append(gem.contact.email)
    if gem.contact.phone:
        all_phones.append(gem.contact.phone)
    if gem.contact.address:
        bundle.addresses.insert(0, gem.contact.address)

    bundle.contact_emails = _dedup(all_emails)
    bundle.contact_phones = _dedup(all_phones)
    bundle.addresses = _dedup(site_addresses + bundle.addresses)
    bundle.coordinates = primary_coords

    if query.logo_url and query.logo_url.strip().startswith(("http://", "https://")):
        all_logos.insert(0, query.logo_url.strip())
    bundle.logo_candidates = _dedup(all_logos)
    bundle.css_colors = _dedup(all_colors)
    bundle.fonts = _dedup(all_fonts)
    bundle.rss_items = _dedup_rss_items(bundle.rss_items)

    # Profil éditorial & métriques Gemini conservés pour le synthétiseur (évite un appel LLM redondant)
    bundle.gemini_profile = {
        "app_name": gem.app_name,
        "entity_type": gem.entity_type,
        "sector": gem.sector,
        "tagline": gem.tagline,
        "activity_summary": gem.activity_summary,
        "about_paragraphs": gem.about_paragraphs,
        "target_audiences": gem.target_audiences,
        "tone": gem.tone,
        "welcome_title": gem.welcome_title,
        "welcome_body": gem.welcome_body,
        "opening_hours": gem.contact.opening_hours,
        "grounding_urls": [g["url"] for g in gem_res.grounding_urls],
        "llm_usage": gem_res.llm_usage,
    }

    # Validation rapide HEAD des images pour éviter les photos cassées dans GoodBarber
    deduped_imgs = _dedup(all_images)
    if deduped_imgs:
        async with httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(2.5), follow_redirects=True) as img_client:
            validated = await _validate_image_urls(deduped_imgs, img_client, max_valid=16)
            bundle.images = validated or deduped_imgs[:6]
    else:
        bundle.images = []

    return bundle, []


async def collect_all_sources(
    query: InputQuery,
    settings: Settings,
    *,
    offline_bundle: CollectedBundle | None = None,
    cache: TTLCache | None = None,
) -> CollectedBundle:
    """Lance la collecte hybride (Gemini Search + APIs sûres), ou le mode fallback sans clé API."""
    if offline_bundle is not None:
        return offline_bundle

    ttl_cache = cache or TTLCache()
    extra_failed_sources: list[CollectedSource] = []

    # 1. Mode prioritaire : Gemini Google Search Grounding + APIs sûres (site web, SIRENE, API Adresse, YouTube RSS)
    if settings.gemini_active and settings.gemini_enable_search_collector:
        hybrid_bundle, failed_sources = await _collect_gemini_hybrid(query, settings, ttl_cache)
        if hybrid_bundle is not None:
            return await _enrich_shop(hybrid_bundle)
        extra_failed_sources.extend(failed_sources)
        if not settings.legacy_noisy_apis_fallback:
            return CollectedBundle(query_label=query.display_label(), sources=extra_failed_sources)

    # 2. Fallback historique (sans clé Gemini ou si Gemini est indisponible)
    bundle = await _collect_legacy(query, settings, ttl_cache)
    if extra_failed_sources:
        bundle.sources = extra_failed_sources + bundle.sources
    return await _enrich_shop(bundle)


async def _enrich_shop(bundle: CollectedBundle) -> CollectedBundle:
    """Catalogue produits, plateforme e-commerce, blog et JSON-LD Organization (src/collectors/shop.py)."""
    from src.collectors.shop import enrich_bundle

    if not bundle.primary_website:
        return bundle
    try:
        async with httpx.AsyncClient(headers={"User-Agent": BROWSER_USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"},
                                     timeout=httpx.Timeout(8.0), follow_redirects=True) as client:
            await asyncio.wait_for(enrich_bundle(bundle, client), timeout=40)
    except Exception as exc:  # l'enrichissement ne doit jamais faire échouer la collecte
        bundle.sources.append(CollectedSource(url=bundle.primary_website, category="website", status="failed",
                                              error=f"enrichissement boutique : {exc!r}"[:200]))
    return bundle


async def _collect_legacy(
    query: InputQuery,
    settings: Settings,
    ttl_cache: TTLCache,
) -> CollectedBundle:
    """Collecte historique Open Data + recherche web (utilisée si Gemini est désactivé ou indisponible)."""
    label = query.display_label()
    search_terms = " ".join(
        part.strip()
        for part in [query.name or "", *[r for r in query.references[:2] if not r.strip().startswith("http")]]
        if part and part.strip()
    ) or label
    given_social = [u.strip() for u in [*query.urls, *query.references] if u.strip().startswith("http") and _is_social(u)]

    ua = BROWSER_USER_AGENT if query.authorized_site else settings.user_agent
    headers = {"User-Agent": ua, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5"}
    timeout = httpx.Timeout(min(settings.http_timeout_seconds, 6.0))
    is_public = _looks_like_public_body(query)

    async with httpx.AsyncClient(headers=headers, timeout=timeout, follow_redirects=True) as client:
        # Phase A : Découverte web + Open Data rapides + Google News RSS en parallèle (budget <= 4.5s)
        empty_od = (None, CollectedSource(url="timeout://open_data", category="open_data_sirene", status="failed", error="timeout"))

        phase_a = await asyncio.gather(
            _with_timeout(discover_web_sources(search_terms, client, settings, limit=8), []),
            _with_timeout(fetch_sirene_company(search_terms, client, cache=ttl_cache), empty_od),
            _with_timeout(fetch_api_adresse_fr(search_terms, client, cache=ttl_cache), empty_od),
            _with_timeout(fetch_wikipedia_summary(search_terms, client, lang=query.language, cache=ttl_cache), empty_od),
            _with_timeout(fetch_wikidata_entity(search_terms, client, lang=query.language, cache=ttl_cache), empty_od),
            _with_timeout(
                fetch_google_news_rss(label, client, lang=query.language, max_items=5, cache=ttl_cache),
                ([], CollectedSource(url="timeout://google_news", category="press", status="failed", error="timeout")),
            ),
            _with_timeout(
                fetch_service_public_directory(label, client, cache=ttl_cache),
                empty_od,
            )
            if is_public
            else asyncio.sleep(0, result=(None, None)),
        )

        discovered, sirene_res, adresse_res, wiki_res, wikidata_res, gnews_res, sp_res = phase_a

        # Garde-fous : un résultat dont le libellé ne correspond pas au nom est un homonyme
        entity_name = query.name or label
        wiki_res = _reject_homonym(wiki_res, entity_name, "title")
        wikidata_res = _reject_homonym(wikidata_res, entity_name, "label")
        adresse_res = _reject_homonym(adresse_res, entity_name, "label")  # géocodage du nom, pas d'une adresse
        generic = is_generic_name(entity_name)
        if generic:  # « La trattoria » : Wikipédia décrit la catégorie (« Trattoria »), pas l'établissement
            wiki_res = _skip(wiki_res, "nom générique : l'article décrit la catégorie, pas l'établissement")
            wikidata_res = _skip(wikidata_res, "nom générique : l'entité décrit la catégorie, pas l'établissement")
        gnews_items_raw, gnews_src_raw = gnews_res
        gnews_kept = [it for it in gnews_items_raw if mentions_entity(entity_name, f"{it.title} {it.summary}")]
        if gnews_items_raw and len(gnews_kept) < len(gnews_items_raw) and gnews_src_raw is not None:
            gnews_src_raw = gnews_src_raw.model_copy(update={
                "snippet": f"{len(gnews_kept)}/{len(gnews_items_raw)} articles citent l'entité ; les autres sont écartés"})
        gnews_res = (gnews_kept, gnews_src_raw)

        # Si Wikipedia a trouvé un wikibase_item exact (ex: QID exact de Corte), l'utiliser pour Wikidata !
        wiki_qid = (wiki_res[0].structured_data.get("wikibase_item") if wiki_res[0] else None)
        if wiki_qid and (not wikidata_res[0] or wikidata_res[0].structured_data.get("qid") != wiki_qid):
            exact_wd = await _with_timeout(
                fetch_wikidata_entity(search_terms, client, entity_id=str(wiki_qid), lang=query.language, cache=ttl_cache),
                wikidata_res,
            )
            if exact_wd[0] is not None:
                wikidata_res = exact_wd

        wikidata_rec = wikidata_res[0]
        sp_rec = sp_res[0] if sp_res else None
        wikidata_site = (wikidata_rec.structured_data.get("official_website") if wikidata_rec else None)
        sp_site = (sp_rec.structured_data.get("website") if sp_rec else None)
        primary_site = _pick_primary_website(query, discovered, wikidata_site=wikidata_site, service_public_site=sp_site)

        # Phase B : Crawl site web (+ manifest.json + RSS) + YouTube RSS (si détecté) + fallback OSM si pas de GPS
        urls_to_crawl: list[str] = []
        if primary_site:
            urls_to_crawl.append(primary_site)
        for extra in query.urls:
            clean = extra.strip()
            if clean.startswith(("http://", "https://")) and clean not in urls_to_crawl and not _is_social(clean):
                urls_to_crawl.append(clean)

        has_coords_already = bool(
            (sirene_res[0] and sirene_res[0].structured_data.get("latitude"))
            or (adresse_res[0] and adresse_res[0].structured_data.get("lat"))
            or (wiki_res[0] and wiki_res[0].structured_data.get("lat"))
        )

        crawl_tasks = [
            _with_timeout(
                crawl_website(u, client, max_pages=settings.max_pages_per_site),
                ([], [], [], [CollectedSource(url=u, category="website", status="failed", error="timeout")]),
                timeout=max(settings.http_timeout_seconds, 6.0),
            )
            for u in urls_to_crawl[:2]
        ]

        osm_fallback_task = (
            _with_timeout(fetch_osm_location(search_terms, client, cache=ttl_cache), empty_od)
            if not has_coords_already
            else asyncio.sleep(0, result=(None, None))
        )

        phase_b = await asyncio.gather(*crawl_tasks, osm_fallback_task)
        crawl_results = phase_b[: len(crawl_tasks)]
        osm_res = _reject_homonym(phase_b[-1], entity_name, "display_name")

        # SIRET publié dans les mentions légales du site : identifie l'entreprise sans homonyme possible
        # Le site peut aussi citer le SIRET de son agence web : on n'accepte une fiche que si elle
        # correspond au nom, ou si c'est une entreprise individuelle (marque ≠ nom de la personne).
        site_sirens = _dedup([s for pages, _, _, _ in crawl_results for p in pages for s in p.legal_ids])
        current = sirene_res[0].structured_data.get("siren") if sirene_res[0] else None
        matched_by_siret = False
        for siren in site_sirens[:3]:
            if siren == current:
                matched_by_siret = True
                break
            cand = await _with_timeout(fetch_sirene_company(siren, client, cache=ttl_cache), empty_od)
            sd = cand[0].structured_data if cand[0] is not None else {}
            if sd.get("siren") != siren:
                continue
            if same_entity(entity_name, " ".join([sd.get("nom_complet") or "", *sd.get("enseignes", [])])) \
                    or str(sd.get("nature_juridique")) == "1000":
                sd["identifie_par"] = "SIRET publié sur le site"
                sirene_res, matched_by_siret = cand, True
                break
        if not matched_by_siret and sirene_res[0] is not None:
            sirene_res = _reject_homonym(sirene_res, entity_name, "nom_complet")

        # Lieu publié par le site (ou donné dans la description) : écarte les homonymes situés ailleurs.
        # Pour un nom générique (« La trattoria »), une fiche sans lien avec ce lieu est écartée d'office.
        site_addresses = _dedup([a for pages, _, _, _ in crawl_results for p in pages for a in p.addresses])
        place_ref = site_addresses[0] if site_addresses else (query.description or "")
        place_cp = postcode_of(place_ref)
        city = _city_of(site_addresses[0]) if site_addresses else None
        place_words = (tokens(city) if city else tokens(query.description) - GENERIC_BUSINESS_WORDS) - tokens(entity_name)

        def place_ok(addr: str | None) -> bool:
            sp = same_place(place_ref, addr)
            if sp is not None:
                return sp
            return not generic or bool(place_words & tokens(addr))

        if not matched_by_siret and sirene_res[0] is not None:
            sd = sirene_res[0].structured_data
            where = " ".join(filter(None, [str(sd.get("adresse") or ""), str(sd.get("code_postal") or ""),
                                           str(sd.get("commune") or "")]))
            if not place_ok(where):
                sirene_res = _skip(sirene_res, f"homonyme écarté (autre lieu) : {sd.get('nom_complet')}, {where}")
        if not matched_by_siret and sirene_res[0] is None and place_cp:
            cand = await _with_timeout(
                fetch_sirene_company(search_terms, client, cache=ttl_cache, code_postal=place_cp), empty_od)
            if cand[0] is not None:
                sd = cand[0].structured_data
                if same_entity(entity_name, " ".join([sd.get("nom_complet") or "", *sd.get("enseignes", [])])):
                    sd["identifie_par"] = f"nom + code postal {place_cp} publié sur le site"
                    sirene_res = cand
        def keep_if_here(res: tuple) -> tuple:
            rec = res[0] if res else None
            if rec is None:
                return res
            label_ = str(rec.structured_data.get("label") or rec.structured_data.get("display_name") or "")
            return res if place_ok(label_) else _skip(res, f"homonyme écarté (autre lieu) : {label_[:80]}")

        adresse_res, osm_res = keep_if_here(adresse_res), keep_if_here(osm_res)
        # Adresse publiée par le site : géocodée (API Adresse), c'est elle qui place l'établissement sur la carte
        if site_addresses and adresse_res[0] is None:
            geo = await _with_timeout(fetch_api_adresse_fr(site_addresses[0], client, cache=ttl_cache), empty_od)
            if geo[0] is not None and same_place(site_addresses[0], str(geo[0].structured_data.get("label") or "")):
                adresse_res = geo

        # Presse : pour un nom générique, seuls les articles qui citent aussi le lieu parlent de l'établissement
        if generic:
            items, src = gnews_res
            if city and not any(place_words & tokens(f"{it.title} {it.summary}") for it in items):
                items, src = await _with_timeout(
                    fetch_google_news_rss(f'"{entity_name}" {city}', client, lang=query.language, max_items=5,
                                          cache=ttl_cache), (items, src))
            kept = [it for it in items if mentions_entity(entity_name, f"{it.title} {it.summary}")
                    and place_words & tokens(f"{it.title} {it.summary}")]
            if src is not None and len(kept) < len(items):
                src = src.model_copy(update={"snippet": f"{len(kept)}/{len(items)} articles citent l'établissement "
                                                        f"et son lieu ; les autres (homonymes) sont écartés"})
            gnews_res = (kept, src)
        _protect_sole_trader(sirene_res[0])

        # Vérifier si une chaîne YouTube a été détectée (Wikidata ou site web) pour charger son flux RSS gratuit
        yt_target: str | None = None
        if wikidata_rec and wikidata_rec.structured_data.get("youtube_channel_id"):
            yt_target = str(wikidata_rec.structured_data["youtube_channel_id"])
        if not yt_target:
            for pages, _, _, _ in crawl_results:
                for p in pages:
                    if "youtube" in p.social_links:
                        yt_target = p.social_links["youtube"]
                        break
                if yt_target:
                    break

        yt_items, yt_src = (
            await _with_timeout(
                fetch_youtube_rss(yt_target, client, max_items=5, cache=ttl_cache),
                ([], CollectedSource(url=yt_target, category="rss", status="failed", error="timeout")),
            )
            if yt_target
            else ([], None)
        )

    bundle = CollectedBundle(query_label=label, primary_website=primary_site)
    for u in given_social:  # comptes indiqués par l'utilisateur : prioritaires sur ceux découverts
        bundle.social_links[_social_platform(u)] = u

    # Agrégation des sources découvertes
    for src in discovered:
        bundle.sources.append(src)
        if src.status == "ok" and src.category == "press":
            bundle.press_articles.append(src)
        elif src.status == "ok" and src.category == "social":
            host = urlparse(src.url).netloc.lower().removeprefix("www.")
            platform = host.split(".")[0]
            bundle.social_links.setdefault(platform, src.url)

    # Agrégation Google News RSS
    gnews_items, gnews_src = gnews_res
    bundle.sources.append(gnews_src)
    bundle.rss_items.extend(gnews_items)

    # Agrégation YouTube RSS
    if yt_src is not None:
        bundle.sources.append(yt_src)
        bundle.youtube_videos.extend(yt_items)

    # Agrégation Open Data
    od_pairs = [sirene_res, adresse_res, wiki_res, wikidata_res]
    if sp_res and sp_res[1] is not None:
        od_pairs.append(sp_res)
    if osm_res and osm_res[1] is not None:
        od_pairs.append(osm_res)

    for record, src in od_pairs:
        if src is not None:
            bundle.sources.append(src)
        if record is not None:
            bundle.open_data.append(record)
            sd = record.structured_data
            if sd.get("adresse"):
                bundle.addresses.append(str(sd["adresse"]))
            elif sd.get("label") and record.category == "open_data_adresse":
                bundle.addresses.append(str(sd["label"]))
            elif sd.get("display_name"):
                bundle.addresses.append(str(sd["display_name"]))
            if sd.get("email"):
                bundle.contact_emails.append(str(sd["email"]))
            if sd.get("phone"):
                bundle.contact_phones.append(str(sd["phone"]))
            if isinstance(sd.get("social_links"), dict):
                for plat, slink in sd["social_links"].items():
                    bundle.social_links.setdefault(plat, slink)
            if not bundle.coordinates and sd.get("lat") and sd.get("lng"):
                bundle.coordinates = {"lat": float(sd["lat"]), "lng": float(sd["lng"])}
            if not bundle.coordinates and sd.get("latitude") and sd.get("longitude"):
                bundle.coordinates = {"lat": float(sd["latitude"]), "lng": float(sd["longitude"])}
            if sd.get("thumbnail_url"):
                bundle.images.append(str(sd["thumbnail_url"]))

    # Agrégation Crawl Web
    for pages, rss_items, events, crawl_sources in crawl_results:
        bundle.pages.extend(pages)
        bundle.rss_items.extend(rss_items)
        bundle.events.extend(events)
        bundle.sources.extend(crawl_sources)

    # Fusion & déduplication des signaux
    all_emails = list(bundle.contact_emails)
    all_phones = list(bundle.contact_phones)
    all_logos: list[str] = []
    all_colors: list[str] = []
    all_fonts: list[str] = []
    all_images = list(bundle.images)

    for page in bundle.pages:
        all_emails.extend(page.emails)
        all_phones.extend(page.phones)
        all_logos.extend(page.logo_candidates)
        all_colors.extend(page.css_colors)
        all_fonts.extend(page.fonts)
        all_images.extend(page.images)
        for platform, link in page.social_links.items():
            bundle.social_links.setdefault(platform, link)

    bundle.contact_emails = _dedup(all_emails)
    bundle.contact_phones = _dedup(all_phones)
    bundle.addresses = _dedup([a for p in bundle.pages for a in p.addresses] + bundle.addresses)
    if query.logo_url and query.logo_url.strip().startswith(("http://", "https://")):
        all_logos.insert(0, query.logo_url.strip())
    bundle.logo_candidates = _dedup(all_logos)
    bundle.css_colors = _dedup(all_colors)
    bundle.fonts = _dedup(all_fonts)
    bundle.rss_items = _dedup_rss_items(bundle.rss_items)

    # Validation rapide HEAD des images pour éviter les photos cassées dans GoodBarber
    deduped_imgs = _dedup(all_images)
    if deduped_imgs:
        async with httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(2.5), follow_redirects=True) as img_client:
            validated = await _validate_image_urls(deduped_imgs, img_client, max_valid=16)
            bundle.images = validated or deduped_imgs[:6]
    else:
        bundle.images = []

    return bundle
