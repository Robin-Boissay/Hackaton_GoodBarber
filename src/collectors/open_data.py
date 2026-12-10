"""Connecteurs Open Data gratuits (sans clé API) avec cache TTL 24h pour la tenue en charge multi-utilisateurs.

Quotas publics connus :
- API Recherche d'entreprises (DINUM) : 7 req/s
- API Adresse (api-adresse.data.gouv.fr) : 50 req/s (prioritaire sur Nominatim)
- API Annuaire Service-Public : ~5-10 req/s
- Wikipedia / Wikidata API : ~200 req/s avec User-Agent explicite
- OpenStreetMap Nominatim : 1 req/s (utilisé uniquement en fallback si API Adresse vide)
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from src.models.collected import CollectedSource, OpenDataRecord
from src.utils.cache import TTLCache

CACHE_TTL_24H = 86400


async def fetch_sirene_company(
    query: str,
    client: httpx.AsyncClient,
    *,
    cache: TTLCache | None = None,
    code_postal: str | None = None,
) -> tuple[OpenDataRecord | None, CollectedSource]:
    """Interroge l'API officielle Recherche d'entreprises (data.gouv.fr / DINUM, 7 req/s).
    code_postal : restreint aux entreprises ayant un établissement à ce code postal (noms courants)."""
    url = f"https://recherche-entreprises.api.gouv.fr/search?q={quote(query)}&page=1&per_page=1"
    if code_postal:
        url += f"&code_postal={code_postal}"
    if cache is not None:
        cached = cache.get("sirene", f"{query}|{code_postal or ''}")
        if cached is not None:
            rec = OpenDataRecord(**cached)
            return rec, CollectedSource(
                url=url, category="open_data_sirene", title=rec.structured_data.get("nom_complet"), status="ok", snippet=rec.summary[:200]
            )
    try:
        resp = await client.get(url)
        resp.raise_for_status()
        results = resp.json().get("results") or []
        if not results:
            return None, CollectedSource(
                url=url, category="open_data_sirene", status="skipped", error="Aucun résultat SIRENE"
            )
        top = results[0]
        siege = top.get("siege") or {}
        structured = {
            "nom_complet": top.get("nom_complet"),
            "siren": top.get("siren"),
            "siret": siege.get("siret"),
            "activite_principale": top.get("activite_principale"),
            "nature_juridique": top.get("nature_juridique"),
            "date_creation": top.get("date_creation"),
            "adresse": siege.get("adresse"),
            "commune": siege.get("libelle_commune"),
            "code_postal": siege.get("code_postal"),
            "latitude": float(siege["latitude"]) if siege.get("latitude") else None,
            "longitude": float(siege["longitude"]) if siege.get("longitude") else None,
            "est_association": bool((top.get("complements") or {}).get("est_association")),
            "est_collectivite": bool((top.get("complements") or {}).get("collectivite_territoriale")),
            "enseignes": siege.get("liste_enseignes") or [],
            "etat_administratif": top.get("etat_administratif"),
        }
        summary = (
            f"{structured['nom_complet']} (SIREN {structured['siren']}) — "
            f"Code NAF {structured['activite_principale']}, situé à {structured['adresse'] or structured['commune']}."
        )
        record = OpenDataRecord(
            source_name="API Recherche d'entreprises (data.gouv.fr)",
            source_url=url,
            category="open_data_sirene",
            summary=summary,
            structured_data=structured,
        )
        if cache is not None:
            cache.set("sirene", f"{query}|{code_postal or ''}", record.model_dump(), ttl_seconds=CACHE_TTL_24H)
        return record, CollectedSource(
            url=url,
            category="open_data_sirene",
            title=structured["nom_complet"],
            status="ok",
            snippet=summary[:200],
        )
    except Exception as exc:
        return None, CollectedSource(
            url=url, category="open_data_sirene", status="failed", error=str(exc)
        )


async def fetch_api_adresse_fr(
    query: str,
    client: httpx.AsyncClient,
    *,
    cache: TTLCache | None = None,
) -> tuple[OpenDataRecord | None, CollectedSource]:
    """Géocode ultra-rapide via l'API Adresse France (50 req/s, sans clé API)."""
    url = f"https://api-adresse.data.gouv.fr/search/?q={quote(query)}&limit=1"
    if cache is not None:
        cached = cache.get("api_adresse", query)
        if cached is not None:
            rec = OpenDataRecord(**cached)
            return rec, CollectedSource(
                url=url, category="open_data_adresse", title=rec.structured_data.get("label"), status="ok", snippet=rec.summary[:200]
            )
    try:
        resp = await client.get(url)
        resp.raise_for_status()
        features = resp.json().get("features") or []
        if not features:
            return None, CollectedSource(
                url=url, category="open_data_adresse", status="skipped", error="Aucune adresse trouvée"
            )
        feat = features[0]
        props = feat.get("properties") or {}
        coords = (feat.get("geometry") or {}).get("coordinates") or []
        if len(coords) < 2:
            return None, CollectedSource(url=url, category="open_data_adresse", status="skipped")
        lng, lat = float(coords[0]), float(coords[1])
        structured = {
            "label": props.get("label"),
            "city": props.get("city"),
            "postcode": props.get("postcode"),
            "context": props.get("context"),
            "lat": lat,
            "lng": lng,
            "score": props.get("score"),
        }
        summary = f"Localisation vérifiée : {structured['label']} ({lat:.4f}, {lng:.4f})."
        record = OpenDataRecord(
            source_name="API Adresse (data.gouv.fr)",
            source_url=url,
            category="open_data_adresse",
            summary=summary,
            structured_data=structured,
        )
        if cache is not None:
            cache.set("api_adresse", query, record.model_dump(), ttl_seconds=CACHE_TTL_24H)
        return record, CollectedSource(
            url=url, category="open_data_adresse", title=structured["label"], status="ok", snippet=summary[:200]
        )
    except Exception as exc:
        return None, CollectedSource(url=url, category="open_data_adresse", status="failed", error=str(exc))


async def fetch_osm_location(
    query: str,
    client: httpx.AsyncClient,
    *,
    cache: TTLCache | None = None,
) -> tuple[OpenDataRecord | None, CollectedSource]:
    """Fallback géocodage OpenStreetMap Nominatim (limite stricte 1 req/s — appelé seulement si besoin)."""
    url = f"https://nominatim.openstreetmap.org/search?q={quote(query)}&format=json&limit=1&addressdetails=1"
    if cache is not None:
        cached = cache.get("osm", query)
        if cached is not None:
            rec = OpenDataRecord(**cached)
            return rec, CollectedSource(
                url=url, category="open_data_osm", title=rec.structured_data.get("display_name"), status="ok", snippet=rec.summary[:200]
            )
    try:
        resp = await client.get(url)
        resp.raise_for_status()
        results = resp.json()
        if not results:
            return None, CollectedSource(
                url=url, category="open_data_osm", status="skipped", error="Aucun résultat OSM"
            )
        top = results[0]
        structured = {
            "display_name": top.get("display_name"),
            "lat": float(top["lat"]),
            "lng": float(top["lon"]),
            "osm_type": top.get("type"),
            "category": top.get("class"),
        }
        summary = f"Localisation OpenStreetMap : {structured['display_name']} ({structured['lat']:.4f}, {structured['lng']:.4f})"
        record = OpenDataRecord(
            source_name="OpenStreetMap Nominatim",
            source_url=url,
            category="open_data_osm",
            summary=summary,
            structured_data=structured,
        )
        if cache is not None:
            cache.set("osm", query, record.model_dump(), ttl_seconds=CACHE_TTL_24H)
        return record, CollectedSource(
            url=url, category="open_data_osm", title=structured["display_name"], status="ok", snippet=summary[:200]
        )
    except Exception as exc:
        return None, CollectedSource(url=url, category="open_data_osm", status="failed", error=str(exc))


async def fetch_wikipedia_summary(
    query: str,
    client: httpx.AsyncClient,
    *,
    lang: str = "fr",
    cache: TTLCache | None = None,
) -> tuple[OpenDataRecord | None, CollectedSource]:
    """Recherche et récupère le résumé officiel Wikipedia."""
    search_url = (
        f"https://{lang}.wikipedia.org/w/api.php"
        f"?action=query&list=search&srsearch={quote(query)}&srlimit=1&format=json"
    )
    cache_key = f"{lang}:{query}"
    if cache is not None:
        cached = cache.get("wikipedia", cache_key)
        if cached is not None:
            rec = OpenDataRecord(**cached)
            return rec, CollectedSource(
                url=rec.source_url, category="wikipedia", title=rec.structured_data.get("title"), status="ok", snippet=rec.summary[:200]
            )
    try:
        search_resp = await client.get(search_url)
        search_resp.raise_for_status()
        hits = (search_resp.json().get("query") or {}).get("search") or []
        if not hits:
            return None, CollectedSource(
                url=search_url, category="wikipedia", status="skipped", error="Aucun article Wikipedia trouvé"
            )
        page_title = hits[0]["title"]
        summary_url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(page_title.replace(' ', '_'))}"
        sum_resp = await client.get(summary_url)
        sum_resp.raise_for_status()
        data = sum_resp.json()
        extract = (data.get("extract") or "").strip()
        page_url = ((data.get("content_urls") or {}).get("desktop") or {}).get("page") or summary_url
        thumbnail = (data.get("thumbnail") or {}).get("source")
        coords = data.get("coordinates") or {}
        structured = {
            "title": data.get("title"),
            "description": data.get("description"),
            "extract": extract,
            "thumbnail_url": thumbnail,
            "page_url": page_url,
            "lat": coords.get("lat"),
            "lng": coords.get("lon"),
            "wikibase_item": data.get("wikibase_item"),
        }
        record = OpenDataRecord(
            source_name=f"Wikipedia ({lang.upper()})",
            source_url=page_url,
            category="wikipedia",
            summary=extract[:600],
            structured_data=structured,
        )
        if cache is not None:
            cache.set("wikipedia", cache_key, record.model_dump(), ttl_seconds=CACHE_TTL_24H)
        return record, CollectedSource(
            url=page_url, category="wikipedia", title=data.get("title"), status="ok", snippet=extract[:200]
        )
    except Exception as exc:
        return None, CollectedSource(url=search_url, category="wikipedia", status="failed", error=str(exc))


def _first_claim_value(claims: dict[str, Any], prop: str) -> str | None:
    arr = claims.get(prop) or []
    if not arr:
        return None
    val = ((arr[0].get("mainsnak") or {}).get("datavalue") or {}).get("value")
    return str(val) if isinstance(val, str) else None


async def fetch_wikidata_entity(
    query: str,
    client: httpx.AsyncClient,
    *,
    entity_id: str | None = None,
    lang: str = "fr",
    cache: TTLCache | None = None,
) -> tuple[OpenDataRecord | None, CollectedSource]:
    """Récupère les propriétés structurées Wikidata (site officiel P856, réseaux sociaux P2002/P2003/P2013/P2397)."""
    cache_key = entity_id or f"{lang}:{query}"
    if cache is not None:
        cached = cache.get("wikidata", cache_key)
        if cached is not None:
            rec = OpenDataRecord(**cached)
            return rec, CollectedSource(
                url=rec.source_url, category="wikidata", title=rec.structured_data.get("label"), status="ok", snippet=rec.summary[:200]
            )

    search_url = (
        f"https://www.wikidata.org/w/api.php?action=wbsearchentities"
        f"&search={quote(query)}&language={lang}&limit=1&format=json"
    )
    try:
        qid = entity_id
        if not qid:
            sr = await client.get(search_url)
            sr.raise_for_status()
            hits = sr.json().get("search") or []
            if not hits:
                return None, CollectedSource(url=search_url, category="wikidata", status="skipped")
            qid = hits[0]["id"]

        entity_url = f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json"
        er = await client.get(entity_url)
        er.raise_for_status()
        ent = (er.json().get("entities") or {}).get(qid) or {}
        claims = ent.get("claims") or {}
        label = ((ent.get("labels") or {}).get(lang) or (ent.get("labels") or {}).get("en") or {}).get("value") or qid
        desc = ((ent.get("descriptions") or {}).get(lang) or {}).get("value") or ""

        official_site = _first_claim_value(claims, "P856")
        social_links: dict[str, str] = {}
        ig = _first_claim_value(claims, "P2003")
        if ig:
            social_links["instagram"] = f"https://www.instagram.com/{ig}/"
        tw = _first_claim_value(claims, "P2002")
        if tw:
            social_links["x"] = f"https://x.com/{tw}"
        fb = _first_claim_value(claims, "P2013")
        if fb:
            social_links["facebook"] = f"https://www.facebook.com/{fb}"
        yt = _first_claim_value(claims, "P2397")
        if yt:
            social_links["youtube"] = f"https://www.youtube.com/channel/{yt}"

        structured = {
            "qid": qid,
            "label": label,
            "description": desc,
            "official_website": official_site,
            "social_links": social_links,
            "youtube_channel_id": yt,
        }
        page_url = f"https://www.wikidata.org/wiki/{qid}"
        summary = f"{label} ({qid}) : {desc}. {len(social_links)} compte(s) social/sociaux vérifié(s)."
        record = OpenDataRecord(
            source_name="Wikidata",
            source_url=page_url,
            category="wikidata",
            summary=summary.strip(),
            structured_data=structured,
        )
        if cache is not None:
            cache.set("wikidata", cache_key, record.model_dump(), ttl_seconds=CACHE_TTL_24H)
        return record, CollectedSource(
            url=page_url, category="wikidata", title=label, status="ok", snippet=summary[:200]
        )
    except Exception as exc:
        return None, CollectedSource(url=search_url, category="wikidata", status="failed", error=str(exc))


async def fetch_service_public_directory(
    query: str,
    client: httpx.AsyncClient,
    *,
    cache: TTLCache | None = None,
) -> tuple[OpenDataRecord | None, CollectedSource]:
    """Interroge l'Annuaire officiel des Services Publics (mairies, collectivités) — gratuit, sans clé."""
    url = (
        "https://api-lannuaire.service-public.fr/api/explore/v2.1/catalog/datasets/"
        f"api-lannuaire-administration/records?where=search(nom%2C%22{quote(query)}%22)&limit=1"
    )
    if cache is not None:
        cached = cache.get("service_public", query)
        if cached is not None:
            rec = OpenDataRecord(**cached)
            return rec, CollectedSource(
                url=url, category="open_data_service_public", title=rec.structured_data.get("nom"), status="ok", snippet=rec.summary[:200]
            )
    try:
        resp = await client.get(url)
        resp.raise_for_status()
        results = resp.json().get("results") or []
        if not results:
            return None, CollectedSource(
                url=url, category="open_data_service_public", status="skipped", error="Aucun service public trouvé"
            )
        top = results[0]
        nom = top.get("nom") or query
        email = top.get("adresse_courriel")
        site = None
        raw_sites = top.get("site_internet")
        if isinstance(raw_sites, str) and "http" in raw_sites:
            import json as _json
            try:
                parsed_sites = _json.loads(raw_sites)
                if isinstance(parsed_sites, list) and parsed_sites:
                    site = parsed_sites[0].get("valeur")
            except Exception:
                pass
        phone = None
        raw_tel = top.get("telephone")
        if isinstance(raw_tel, str) and raw_tel.startswith("["):
            import json as _json
            try:
                parsed_tel = _json.loads(raw_tel)
                if isinstance(parsed_tel, list) and parsed_tel:
                    phone = parsed_tel[0].get("valeur")
            except Exception:
                pass

        structured = {
            "nom": nom,
            "email": email,
            "phone": phone,
            "website": site,
            "url_service_public": top.get("url_service_public"),
        }
        parts = [f"Fiche officielle Service-Public : {nom}."]
        if phone:
            parts.append(f"Tél : {phone}.")
        if email:
            parts.append(f"Email : {email}.")
        if site:
            parts.append(f"Site : {site}.")
        summary = " ".join(parts)
        record = OpenDataRecord(
            source_name="Annuaire Service-Public (data.gouv.fr)",
            source_url=top.get("url_service_public") or url,
            category="open_data_service_public",
            summary=summary,
            structured_data=structured,
        )
        if cache is not None:
            cache.set("service_public", query, record.model_dump(), ttl_seconds=CACHE_TTL_24H)
        return record, CollectedSource(
            url=record.source_url, category="open_data_service_public", title=nom, status="ok", snippet=summary[:200]
        )
    except Exception as exc:
        return None, CollectedSource(url=url, category="open_data_service_public", status="failed", error=str(exc))
