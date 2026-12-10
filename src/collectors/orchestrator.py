"""Orchestrateur asynchrone haute performance : parallélisme, timeouts stricts par source et cache TTL."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Coroutine, TypeVar
from urllib.parse import urlparse

import httpx

from src.collectors.feeds import fetch_google_news_rss, fetch_youtube_rss
from src.collectors.open_data import (
    fetch_api_adresse_fr,
    fetch_osm_location,
    fetch_service_public_directory,
    fetch_sirene_company,
    fetch_wikidata_entity,
    fetch_wikipedia_summary,
)
from src.collectors.search import discover_web_sources
from src.collectors.web_extractor import crawl_website
from src.config import BROWSER_USER_AGENT, Settings
from src.models.collected import CollectedBundle, CollectedSource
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
    for u in query.urls:
        if u.strip().startswith(("http://", "https://")) and not _is_social(u):
            return u.strip()
    if service_public_site and service_public_site.startswith(("http://", "https://")):
        return service_public_site
    if wikidata_site and wikidata_site.startswith(("http://", "https://")):
        return wikidata_site
    for src in discovered:
        if src.status == "ok" and src.category == "web_search":
            return src.url
    return None


async def collect_all_sources(
    query: InputQuery,
    settings: Settings,
    *,
    offline_bundle: CollectedBundle | None = None,
    cache: TTLCache | None = None,
) -> CollectedBundle:
    """Lance toutes les collectes en parallèle avec timeouts stricts et cache TTL."""
    if offline_bundle is not None:
        return offline_bundle

    ttl_cache = cache or TTLCache()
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
            validated = await _validate_image_urls(deduped_imgs, img_client, max_valid=10)
            bundle.images = validated or deduped_imgs[:6]
    else:
        bundle.images = []

    return bundle
