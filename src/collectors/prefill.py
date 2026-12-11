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


MULTI_PART_TLDS = {
    "co.uk", "org.uk", "ac.uk", "gov.uk",
    "com.au", "net.au", "org.au",
    "co.jp", "co.za", "co.nz", "com.br", "com.es", "com.mx",
    "gouv.fr", "asso.fr", "tm.fr", "com.fr",
}
PREFERRED_FR_TLDS = ("fr", "corsica")
COMMON_GLOBAL_TLDS = ("com", "org", "net", "eu", "io", "app")
NOISY_SUBDOMAINS = {"blog", "help", "support", "docs", "forum", "community", "shop", "store", "m", "mobile", "booking", "club", "news", "careers", "jobs", "status"}


def _registrable_parts(domain: str) -> tuple[str, str, str]:
    """Découpe un hôte en (sous_domaine, stem_enregistrable, tld).
    Ex. 'booking.corsica-ferries.co.uk' -> ('booking', 'corsica-ferries', 'co.uk')."""
    host = (domain or "").lower().strip().removeprefix("www.")
    parts = [p for p in host.split(".") if p]
    if len(parts) < 2:
        return "", host, ""
    if len(parts) >= 3 and ".".join(parts[-2:]) in MULTI_PART_TLDS:
        tld = ".".join(parts[-2:])
        stem = parts[-3]
        sub = ".".join(parts[:-3])
    else:
        tld = parts[-1]
        stem = parts[-2]
        sub = ".".join(parts[:-2])
    return sub, stem, tld


def _domain_stem(domain: str) -> str:
    _, stem, _ = _registrable_parts(domain)
    return stem or (domain or "").lower()


GENERIC_NON_HACK_TLDS = {"com", "org", "net", "edu", "gov", "int", "info", "biz"}
_FRENCH_TEXT_RE = re.compile(
    r"[éèêëàâùûîïôçœ]|(?:\b(?:boutique|v[eê]tements|livraison|accueil|officiel|officielle|france|"
    r"fran[cç]ais|fran[cç]aise|corse|magasin|collection|travers[eé]e|horaires|tarifs|r[eé]servation|"
    r"mairie|ville|restaurant|esport|streetwear|commande|panier)\b)",
    re.I,
)


def _domain_match_ratio(query: str, domain: str) -> tuple[float, int]:
    q_tokens = tokens(query)
    if not q_tokens:
        return 0.0, 0
    sub, stem, tld = _registrable_parts(domain)
    compact_stem = _compact_alnum(stem)
    compact_full = _compact_alnum(f"{sub}{stem}") if sub and sub not in ("fr", "en", "it", "de", "es") else compact_stem
    # Support des domain hacks avec TLD sémantique ou géo (ex. full.life -> fulllife, visit.corsica -> visitcorsica)
    allow_hack = len(tld) >= 3 and tld not in GENERIC_NON_HACK_TLDS and "." not in tld
    compact_hack = _compact_alnum(f"{stem}{tld}") if allow_hack else ""
    compact_q = _compact_alnum(query)
    if compact_q and len(compact_q) >= 4 and (
        compact_q in compact_stem
        or compact_q in compact_full
        or (compact_hack and compact_q in compact_hack)
    ):
        return 1.0, len(q_tokens)
    hits_stem = sum(1 for t in q_tokens if t in compact_stem)
    hits_full = sum(1 for t in q_tokens if t in compact_full)
    hits_hack = sum(1 for t in q_tokens if compact_hack and t in compact_hack)
    hits = max(hits_stem, hits_full, hits_hack)
    return hits / len(q_tokens), hits


def is_exact_brand_domain(query: str, domain: str) -> bool:
    """True si le domaine enregistrable correspond exactement au nom recherché
    (ex. corsica-ferries.fr pour 'Corsica Ferries', ou domain hack full.life pour 'Fulllife')."""
    compact_q = _compact_alnum(query)
    _, stem, tld = _registrable_parts(domain)
    compact_stem = _compact_alnum(stem)
    compact_hack = _compact_alnum(f"{stem}{tld}") if tld and "." not in tld else ""
    if not compact_q or not compact_stem:
        return False
    if compact_stem == compact_q or (compact_hack and compact_hack == compact_q):
        return True
    # Aussi accepter sans mots-outils (« La Brasserie Pietra » -> « brasseriepietra »)
    plain = "".join(c for c in unicodedata.normalize("NFKD", (query or "").lower()) if not unicodedata.combining(c))
    sig_toks = tokens(query)
    sig_words = [w for w in re.findall(r"[a-z0-9]+", plain) if w in sig_toks or (len(w) > 4 and w.endswith("s") and w[:-1] in sig_toks)]
    compact_sig = "".join(sig_words)
    if len(compact_sig) >= 5 and (compact_stem == compact_sig or (compact_hack and compact_hack == compact_sig)):
        return True
    return False


def score_discovery_hit(
    query: str,
    url: str,
    category: str,
    title: str | None = None,
    snippet: str | None = None,
) -> tuple[int, float]:
    """Clé de tri (cat_rank, -score) pour placer le vrai site officiel français d'accueil en tête des résultats."""
    cat_rank = {"web_search": 0, "social": 1, "directory": 2, "wikipedia": 3, "press": 4}.get(category, 9)
    parsed = urlparse(url)
    domain = parsed.netloc.lower().removeprefix("www.")
    sub, stem, tld = _registrable_parts(domain)
    path = (parsed.path or "").strip("/")

    score = 0.0
    if category == "web_search":
        dom_ratio, dom_hits = _domain_match_ratio(query, domain)
        compact_q = _compact_alnum(query)
        compact_stem = _compact_alnum(stem)
        exact = is_exact_brand_domain(query, domain)
        if exact:
            score += 100.0
        score += dom_ratio * 50.0
        if (dom_hits >= 1 or exact) and same_entity(query, title or "", threshold=0.6):
            score += 15.0
        # Préférer la racine / page d'accueil (plutôt qu'un article profond ou une sous-page)
        if not path or path.lower() in ("fr", "en", "index.html", "index.php", "accueil"):
            score += 12.0
        elif "/" not in path:
            score += 4.0
        # Préférer un TLD français/corse (.fr / .corsica) devant .com/.org (ou un domain hack exact) et devant un TLD étranger (.de/.co.uk/.it)
        if tld in PREFERRED_FR_TLDS:
            score += 14.0
        elif tld in COMMON_GLOBAL_TLDS or (exact and tld not in ("co.uk", "uk", "de", "it", "es", "nl", "pl", "ru", "jp", "cn", "au", "ca")):
            score += 7.0
        # Préférer un site en français (path /fr ou titre/extrait français) devant un homonyme anglophone
        low_path = path.lower()
        if low_path == "fr" or low_path.startswith("fr/") or sub == "fr" or _FRENCH_TEXT_RE.search(f"{title or ''} {snippet or ''}"):
            score += 18.0
        # Préférer le domaine principal plutôt qu'un sous-domaine secondaire (blog., booking., m.…)
        if not sub or sub in ("fr",):
            score += 5.0
        elif sub.split(".")[0] in NOISY_SUBDOMAINS:
            score -= 8.0
        # Léger bonus de compacité quand deux domaines contiennent tous les mots (corsica-ferries vs corsica-sardinia-ferries)
        if dom_ratio >= 0.75 and compact_q and len(compact_stem) > len(compact_q):
            score -= min(12.0, (len(compact_stem) - len(compact_q)) * 0.8)
    elif category == "social":
        if same_entity(query, f"{url} {title or ''}", threshold=0.6):
            score += 20.0
    return (cat_rank, -score)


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
    exact = is_exact_brand_domain(query, domain)

    strong = exact or dom_ratio >= 0.75 or (dom_hits >= 1 and title_ok)
    if not strong:
        return False

    # Un domaine exact de marque (ex. corsica-ferries.fr pour « Corsica Ferries », goodbarber.com pour « GoodBarber »)
    # est sans ambiguïté même si la même marque possède des déclinaisons régionales (corsica-sardinia-ferries.com, .co.uk…).
    if exact:
        return True

    # Sinon, vérifier qu'un 2e site officiel vraiment différent (homonyme) n'obtient pas aussi un score élevé
    stem0 = _compact_alnum(_domain_stem(domain))
    toks0 = tokens(_domain_stem(domain).replace("-", " "))
    for other in all_candidates[1:]:
        if other.get("kind") != "site_officiel":
            continue
        other_dom = str(other.get("domain") or "")
        other_stem = _compact_alnum(_domain_stem(other_dom))
        if other_stem == stem0 or stem0 in other_stem or other_stem in stem0:
            continue  # même marque sur un autre TLD (.com vs .fr) ou sous-domaine
        other_toks = tokens(_domain_stem(other_dom).replace("-", " "))
        if toks0 and other_toks and (toks0 <= other_toks or other_toks <= toks0):
            continue  # déclinaison régionale / internationale de la même marque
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
    home_title: str | None = None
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
                home_title = (page.og_title or page.title or "").strip() or None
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
        "home_title": home_title,
        "filled_fields": filled_fields,
    }
