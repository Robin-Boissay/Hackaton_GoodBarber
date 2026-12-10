"""Pré-remplissage rapide et évaluation de confiance pour le parcours de découverte utilisateur."""

from __future__ import annotations

import asyncio
import re
import unicodedata
from typing import Any
from urllib.parse import urlparse

import httpx

from src.collectors.search import SOCIAL_HINTS, discover_web_sources
from src.collectors.web_extractor import _detect_social_platform, parse_html_page
from src.config import Settings
from src.models.collected import CollectedSource
from src.planner.branding import ICON_HINTS, rank_logo_candidates
from src.utils.matching import is_generic_name, same_entity, tokens

SOCIAL_NOISE = ("/sharer", "/share", "/intent", "/plugins", "/dialog", "/embed", "/watch?v=", "/p/", "/reel/", "/posts/")
OTHER_SOCIAL_ORDER = ("youtube", "linkedin", "tiktok", "x", "github")


def normalize_input_url(raw: str) -> str:
    """Ajoute https:// si l'utilisateur a saisi un domaine nu (ex. www.mairie-corte.fr)."""
    u = (raw or "").strip()
    if not u:
        return ""
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    return u


def _compact_alnum(text: str | None) -> str:
    s = unicodedata.normalize("NFKD", (text or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", s)


def _domain_stem(domain: str) -> str:
    host = (domain or "").lower().removeprefix("www.")
    parts = host.split(".")
    if len(parts) >= 2:
        # retirer TLD (.fr, .com, .co.uk...)
        stem = parts[-3] if len(parts) >= 3 and len(parts[-2]) <= 3 else parts[-2]
        return ".".join(parts[:-1]) if len(parts) > 2 and parts[0] not in ("www", "fr", "en") else stem
    return host


def _domain_match_ratio(query: str, domain: str) -> tuple[float, int]:
    q_tokens = tokens(query)
    if not q_tokens:
        return 0.0, 0
    compact_dom = _compact_alnum(_domain_stem(domain))
    hits = sum(1 for t in q_tokens if t in compact_dom)
    # Gérer aussi le nom collé (ex. "a muvrella" -> "amuvrella" dans "randonnee-corse-amuvrella.com")
    compact_q = _compact_alnum(query)
    if compact_q and len(compact_q) >= 5 and compact_q in compact_dom:
        return 1.0, len(q_tokens)
    return hits / len(q_tokens), hits


def is_confident_match(query: str, candidate: dict[str, Any], all_candidates: list[dict[str, Any]]) -> bool:
    """Détermine si le 1er résultat correspond sans ambiguïté au site officiel recherché."""
    if not query or not candidate or candidate.get("kind") != "site_officiel":
        return False
    if is_generic_name(query):
        return False

    domain = str(candidate.get("domain") or "")
    title = str(candidate.get("title") or "")
    dom_ratio, dom_hits = _domain_match_ratio(query, domain)
    title_ok = same_entity(query, title, threshold=0.6)

    strong = dom_ratio >= 0.75 or (dom_hits >= 1 and title_ok)
    if not strong:
        return False

    # Vérifier qu'un 2e site officiel différent (homonyme) n'obtient pas aussi un score élevé
    stem0 = _compact_alnum(_domain_stem(domain))
    for other in all_candidates[1:]:
        if other.get("kind") != "site_officiel":
            continue
        other_dom = str(other.get("domain") or "")
        other_stem = _compact_alnum(_domain_stem(other_dom))
        if other_stem == stem0 or stem0 in other_stem or other_stem in stem0:
            continue  # même marque sur un autre TLD (.com vs .fr)
        other_ratio, _ = _domain_match_ratio(query, other_dom)
        if other_ratio >= 0.75:
            return False
    return True


def _clean_social_profile(url: str) -> tuple[str | None, str | None]:
    """Retourne (plateforme, url_propre) si c'est un vrai profil/page réseau social."""
    if not url or not url.startswith(("http://", "https://")):
        return None, None
    low = url.lower()
    if any(bad in low for bad in SOCIAL_NOISE):
        return None, None
    platform = _detect_social_platform(url)
    if not platform:
        return None, None
    parsed = urlparse(url)
    path = (parsed.path or "").strip("/")
    if not path:
        return None, None
    return platform, f"{parsed.scheme}://{parsed.netloc}/{path}"


def _social_matches_entity(url: str, title: str | None, entity_hints: list[str]) -> bool:
    """Vérifie qu'un lien social trouvé via la recherche web correspond bien à l'entité ciblée."""
    haystack = f"{url} {title or ''}"
    compact_hay = _compact_alnum(haystack)
    for hint in entity_hints:
        if not hint:
            continue
        if same_entity(hint, haystack, threshold=0.5):
            return True
        c_hint = _compact_alnum(hint)
        if len(c_hint) >= 5 and c_hint in compact_hay:
            return True
    return False


def _pick_logo(candidates: list[str]) -> str | None:
    if not candidates:
        return None
    ranked, icons = rank_logo_candidates(candidates)
    # Préférer un vrai logo (pas un .ico) ; sinon une icône haute résolution (apple-touch / android-chrome)
    non_ico = [u for u in ranked if not u.lower().split("?")[0].endswith(".ico")]
    for u in non_ico:
        if not any(h in u.lower() for h in ICON_HINTS):
            return u
    return non_ico[0] if non_ico else ranked[0]


def _clean_site_name(title: str | None, og_site_name: str | None, domain: str) -> str:
    if og_site_name and 2 <= len(og_site_name.strip()) <= 50:
        return og_site_name.strip()
    if title:
        first = re.split(r"\s+[-|–—:]\s+", title.strip())[0].strip()
        if 2 <= len(first) <= 50:
            return first
    stem = _domain_stem(domain).replace("-", " ").replace("_", " ").strip()
    return stem.title() if stem else domain


def _trim_description(raw: str | None, limit: int = 120) -> str | None:
    if not raw:
        return None
    txt = re.sub(r"\s+", " ", raw).strip()
    if len(txt) < 8:
        return None
    if len(txt) <= limit:
        return txt
    cut = txt[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return (cut + "…") if cut else txt[:limit]


async def prefill_from_url(
    url: str,
    client: httpx.AsyncClient,
    *,
    web_hits: list[CollectedSource] | None = None,
    query_name: str | None = None,
    sirene_hint: dict[str, Any] | None = None,
    settings: Settings | None = None,
    search_fn=discover_web_sources,
) -> dict[str, Any]:
    """Inspecte rapidement une URL (+ résultats de recherche) pour pré-remplir l'étape 2 au maximum."""
    norm_url = normalize_input_url(url)
    parsed = urlparse(norm_url)
    domain = parsed.netloc.lower().removeprefix("www.")
    is_social_input = any(s in domain for s in SOCIAL_HINTS)

    socials: dict[str, str] = {}
    logo_url: str | None = None
    description: str | None = None
    detected_name: str | None = (query_name or "").strip() or None
    website: str = "" if is_social_input else norm_url

    if is_social_input:
        plat, clean = _clean_social_profile(norm_url)
        if plat and clean:
            socials[plat] = clean

    # 1. Lecture rapide de la page d'accueil (si site web officiel)
    if website:
        try:
            resp = await client.get(website, follow_redirects=True, timeout=3.5)
            ctype = resp.headers.get("content-type", "").lower()
            if resp.status_code < 400 and ("html" in ctype or "text" in ctype or not ctype):
                final_url = str(resp.url)
                final_parsed = urlparse(final_url)
                if final_parsed.scheme in ("http", "https") and final_parsed.netloc:
                    domain = final_parsed.netloc.lower().removeprefix("www.")
                    if len(final_parsed.path) <= 1:
                        website = f"{final_parsed.scheme}://{final_parsed.netloc}"
                    else:
                        website = final_url
                page = parse_html_page(final_url, resp.text[:350_000])
                for plat, s_url in page.social_links.items():
                    c_plat, c_url = _clean_social_profile(s_url)
                    if c_plat and c_url and c_plat not in socials:
                        socials[c_plat] = c_url
                logo_url = _pick_logo(page.logo_candidates)
                description = _trim_description(page.og_description or page.meta_description)
                if not detected_name:
                    detected_name = _clean_site_name(page.title, page.og_site_name, domain)
        except Exception:
            pass

    if not detected_name and domain:
        detected_name = _clean_site_name(None, None, domain)

    entity_hints = [h for h in (query_name, detected_name, _domain_stem(domain)) if h]

    # 2. Compléter les réseaux sociaux depuis les résultats de recherche déjà obtenus
    for hit in web_hits or []:
        if hit.status != "ok":
            continue
        plat, clean = _clean_social_profile(hit.url)
        if plat and clean and plat not in socials and _social_matches_entity(clean, hit.title, entity_hints):
            socials[plat] = clean

    # 3. Si Instagram ou Facebook manque encore et qu'un moteur de recherche API est configuré
    if (
        settings is not None
        and website
        and detected_name
        and ("instagram" not in socials or "facebook" not in socials)
        and (settings.tavily_api_key or settings.serper_api_key or settings.brave_search_api_key)
    ):
        try:
            social_hits = await asyncio.wait_for(
                search_fn(f"{detected_name} instagram facebook", client, settings, limit=5),
                timeout=2.8,
            )
            for hit in social_hits:
                if hit.status != "ok":
                    continue
                plat, clean = _clean_social_profile(hit.url)
                if plat and clean and plat not in socials and _social_matches_entity(clean, hit.title, entity_hints):
                    socials[plat] = clean
        except Exception:
            pass

    if not description and sirene_hint and sirene_hint.get("city"):
        description = str(sirene_hint["city"])

    instagram = socials.get("instagram")
    facebook = socials.get("facebook")
    other = next((socials[k] for k in OTHER_SOCIAL_ORDER if k in socials), None)

    filled_fields: list[str] = []
    if website:
        filled_fields.append("Site officiel")
    if logo_url:
        filled_fields.append("Logo")
    if instagram:
        filled_fields.append("Instagram")
    if facebook:
        filled_fields.append("Facebook")
    if other:
        other_label = next((k.capitalize() for k in OTHER_SOCIAL_ORDER if socials.get(k) == other), "Autre réseau")
        filled_fields.append(other_label)
    if description:
        filled_fields.append("Description")

    return {
        "name": detected_name,
        "website": website or None,
        "domain": domain,
        "no_official_website": is_social_input,
        "instagram": instagram,
        "facebook": facebook,
        "other": other,
        "logo_url": logo_url,
        "description": description,
        "filled_fields": filled_fields,
    }
