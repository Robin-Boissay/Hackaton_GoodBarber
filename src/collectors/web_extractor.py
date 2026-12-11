"""Extracteur Web asynchrone : HTML, OpenGraph, JSON-LD, RSS/Atom, liens sociaux, CSS et logos."""

from __future__ import annotations

import asyncio
import json
import re
import unicodedata
import warnings
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

import httpx

from src.utils.matching import decode_cfemail, find_addresses, sirens_in_text
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)  # flux RSS lus avec html.parser

from src.models.collected import (
    CollectedSource,
    EventRecord,
    ExtractedPage,
    RSSItem,
)

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
PHONE_RE = re.compile(r"(?:\+33|0033|0)[1-9](?:[\s.-]?\d{2}){4}")
HEX_COLOR_RE = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
CSS_VAR_COLOR_RE = re.compile(
    r"--[a-zA-Z0-9_-]*(?:primary|brand|accent|main|theme|secondary)[a-zA-Z0-9_-]*\s*:\s*(#[0-9a-fA-F]{3,6})",
    re.IGNORECASE,
)

SOCIAL_DOMAINS: dict[str, str] = {
    "instagram.com": "instagram",
    "facebook.com": "facebook",
    "fb.com": "facebook",
    "linkedin.com": "linkedin",
    "youtube.com": "youtube",
    "youtu.be": "youtube",
    "twitter.com": "x",
    "x.com": "x",
    "tiktok.com": "tiktok",
    "github.com": "github",
}

PRIORITY_PATH_KEYWORDS = (
    "a-propos",
    "apropos",
    "about",
    "qui-sommes",
    "contact",
    "actualite",
    "actu",
    "news",
    "blog",
    "agenda",
    "evenement",
    "event",
    "service",
    "produit",
    "catalogue",
    "boutique",
    "shop",
    "tarif",
    "mairie",
    "histoire",
    "equipe",
    # présentation et mentions légales : c'est là que figure le SIRET (identification sans homonyme)
    "presentation",
    "mentions",
    "legal",
    # offre des activités de loisirs / tourisme
    "programme",
    "randonn",
    "activite",
    "sejour",
)

IGNORED_NEUTRAL_HEX = {
    "#000000",
    "#ffffff",
    "#fff",
    "#000",
    "#f5f5f5",
    "#fafafa",
    "#eeeeee",
    "#e5e5e5",
    "#cccccc",
    "#999999",
    "#666666",
    "#333333",
    "#222222",
    "#111111",
    # Palette générique injectée par défaut par WordPress Gutenberg (global-styles-inline-css)
    "#abb8c3",
    "#f78da7",
    "#cf2e2e",
    "#ff6900",
    "#fcb900",
    "#7bdcb5",
    "#00d084",
    "#8ed1fc",
    "#0693e3",
    "#9b51e0",
}


def normalize_hex(color: str) -> str:
    c = color.strip().lower()
    if len(c) == 4 and c.startswith("#"):
        return f"#{c[1]*2}{c[2]*2}{c[3]*2}"
    return c


GENERIC_FONTS = {"inherit", "initial", "unset", "sans-serif", "serif", "monospace", "cursive", "system-ui",
                 "-apple-system", "blinkmacsystemfont", "segoe ui", "arial", "helvetica", "helvetica neue",
                 "roboto", "ui-sans-serif", "apple color emoji", "segoe ui emoji", "noto sans", "fontawesome",
                 "font awesome 5 free", "font awesome 6 free", "dashicons", "icomoon", "glyphicons halflings"}


def extract_fonts_from_css(css_text: str, limit: int = 3) -> list[str]:
    """Polices de marque déclarées (font-family), par fréquence, hors polices système et d'icônes."""
    fams = []
    for decl in re.findall(r"font-family\s*:\s*([^;}{]+)", css_text, re.I):
        first = decl.split(",")[0].strip().strip("'\"").strip()
        low = first.lower()
        if (first and low not in GENERIC_FONTS and not first.startswith("var(") and len(first) < 40
                and not any(k in low for k in ("icon", "awesome", "glyph", "symbol", "emoji"))):
            fams.append(first)
    return [f for f, _ in Counter(fams).most_common(limit)]


def extract_colors_from_css(css_text: str, *, theme_color: str | None = None, limit: int = 10) -> list[str]:
    """Extrait les couleurs de marque depuis un bloc CSS en filtrant les neutres et les presets WordPress."""
    # Retirer les déclarations WordPress génériques (--wp--preset--color--*)
    cleaned_lines = [
        line for line in css_text.splitlines()
        if "--wp--preset--" not in line.lower()
    ]
    css_blob = "\n".join(cleaned_lines)

    css_colors: list[str] = []
    if theme_color:
        nc = normalize_hex(theme_color)
        if nc not in IGNORED_NEUTRAL_HEX:
            css_colors.append(nc)

    for var_color in CSS_VAR_COLOR_RE.findall(css_blob):
        nc = normalize_hex(var_color)
        if nc not in IGNORED_NEUTRAL_HEX and nc not in css_colors:
            css_colors.append(nc)

    raw_hex = [normalize_hex(c) for c in HEX_COLOR_RE.findall(css_blob)]
    for color, _ in Counter(raw_hex).most_common(16):
        if color not in IGNORED_NEUTRAL_HEX and color not in css_colors:
            css_colors.append(color)

    return css_colors[:limit]


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _detect_social_platform(url: str) -> str | None:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    for domain, platform in SOCIAL_DOMAINS.items():
        if host == domain or host.endswith(f".{domain}"):
            return platform
    return None


def parse_html_page(url: str, html: str) -> ExtractedPage:
    """Parse une page HTML en structure ExtractedPage (sans appel réseau)."""
    soup = BeautifulSoup(html, "html.parser")
    base_domain = urlparse(url).netloc.lower()
    # e-mails masqués par Cloudflare : le navigateur de chaque visiteur les décode, on fait de même
    for el in soup.select("[data-cfemail]"):
        el.replace_with(decode_cfemail(el["data-cfemail"]))
    for a in soup.select("a[href*='email-protection#']"):
        a.replace_with(decode_cfemail(a["href"].split("#", 1)[1]))

    title = _clean_text(soup.title.get_text()) if soup.title else ""

    meta_desc = ""
    og_title = None
    og_desc = None
    og_image = None
    og_site_name = None
    theme_color = None

    for meta in soup.find_all("meta"):
        name = (meta.get("name") or "").lower().strip()
        prop = (meta.get("property") or "").lower().strip()
        content = (meta.get("content") or "").strip()
        if not content:
            continue
        if name == "description" and not meta_desc:
            meta_desc = content
        elif name == "theme-color" and HEX_COLOR_RE.fullmatch(content):
            theme_color = normalize_hex(content)
        elif prop == "og:title":
            og_title = content
        elif prop == "og:description":
            og_desc = content
        elif prop == "og:image":
            og_image = urljoin(url, content)
        elif prop == "og:site_name":
            og_site_name = content

    favicon_urls: list[str] = []
    rss_feeds: list[str] = []
    fonts: list[str] = []
    stylesheet_urls: list[str] = []
    manifest_url: str | None = None

    for link in soup.find_all("link"):
        rels = [r.lower() for r in (link.get("rel") or [])]
        href = (link.get("href") or "").strip()
        ltype = (link.get("type") or "").lower().strip()
        if not href:
            continue
        abs_href = urljoin(url, href)
        if "manifest" in rels and not manifest_url:
            manifest_url = abs_href
        if "stylesheet" in rels and urlparse(abs_href).netloc.lower() == base_domain:
            if not any(skip in abs_href.lower() for skip in ("wp-includes", "bootstrap", "fontawesome", "font-awesome")):
                if abs_href not in stylesheet_urls:
                    stylesheet_urls.append(abs_href)
        if any("icon" in r for r in rels):
            if abs_href not in favicon_urls:
                favicon_urls.append(abs_href)
        if "alternate" in rels and ("rss" in ltype or "atom" in ltype):
            if abs_href not in rss_feeds:
                rss_feeds.append(abs_href)
        if "fonts.googleapis.com" in abs_href:
            m = re.findall(r"family=([^&:]+)", abs_href)
            for fam in m:
                clean_fam = fam.replace("+", " ").strip()
                if clean_fam and clean_fam not in fonts:
                    fonts.append(clean_fam)

    # Extraction CSS colors (variables prioritaires puis couleurs fréquentes, hors presets WordPress)
    css_text_parts: list[str] = []
    for style_tag in soup.find_all("style"):
        if "global-styles-inline-css" in (style_tag.get("id") or "").lower():
            continue
        css_text_parts.append(style_tag.get_text() or "")
    for tag in soup.find_all(style=True):
        css_text_parts.append(str(tag.get("style", "")))
    css_colors = extract_colors_from_css("\n".join(css_text_parts), theme_color=theme_color, limit=10)

    # JSON-LD / Schema.org
    json_ld_items: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                json_ld_items.extend([p for p in parsed if isinstance(p, dict)])
            elif isinstance(parsed, dict):
                if "@graph" in parsed and isinstance(parsed["@graph"], list):
                    json_ld_items.extend([p for p in parsed["@graph"] if isinstance(p, dict)])
                else:
                    json_ld_items.append(parsed)
        except json.JSONDecodeError:
            continue

    # Logos & Images
    logo_candidates: list[str] = []
    images: list[str] = []
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or "").strip()
        if not src or src.startswith("data:"):
            continue
        abs_src = urljoin(url, src)
        alt = (img.get("alt") or "").lower()
        cls = " ".join(img.get("class") or []).lower()
        img_id = (img.get("id") or "").lower()
        is_logo = any(k in f"{alt} {cls} {img_id} {src.lower()}" for k in ("logo", "brand", "emblem", "blason"))
        if is_logo and abs_src not in logo_candidates:
            logo_candidates.append(abs_src)
        elif abs_src not in images:
            images.append(abs_src)

    if og_image and og_image not in images:
        images.insert(0, og_image)
    for fav in favicon_urls:
        if fav not in logo_candidates:
            logo_candidates.append(fav)

    # Liens : réseaux sociaux, emails, téléphones, liens internes
    social_links: dict[str, str] = {}
    emails: set[str] = set()
    phones: set[str] = set()
    internal_links: list[str] = []

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith("#") or href.startswith("javascript:"):
            continue
        if href.lower().startswith("mailto:"):
            mail = href[7:].split("?")[0].strip()
            if EMAIL_RE.fullmatch(mail):
                emails.add(mail.lower())
            continue
        if href.lower().startswith("tel:"):
            tel = re.sub(r"[^\d+]", "", href[4:])
            if len(tel) >= 9:
                phones.add(tel)
            continue

        abs_link = urljoin(url, href).split("#")[0]
        parsed_link = urlparse(abs_link)
        if parsed_link.scheme not in ("http", "https"):
            continue

        platform = _detect_social_platform(abs_link)
        if platform and platform not in social_links:
            social_links[platform] = abs_link
            continue

        if parsed_link.netloc.lower() == base_domain and abs_link != url:
            if abs_link not in internal_links:
                internal_links.append(abs_link)

    # Nettoyage DOM avant extraction texte
    for noise in soup(["script", "style", "noscript", "svg", "iframe"]):
        noise.decompose()

    headings: list[str] = []
    for h in soup.find_all(["h1", "h2", "h3"]):
        txt = _clean_text(h.get_text())
        if 3 <= len(txt) <= 180 and txt not in headings:
            headings.append(txt)

    paragraphs: list[str] = []
    for p in soup.find_all("p"):
        txt = _clean_text(p.get_text())
        if len(txt) >= 35 and txt not in paragraphs:
            paragraphs.append(txt)

    full_text = soup.get_text(" ")
    for mail in EMAIL_RE.findall(full_text):
        if not mail.lower().endswith((".png", ".jpg", ".svg", ".webp")):
            emails.add(mail.lower())
    for phone in PHONE_RE.findall(full_text):
        phones.add(_clean_text(phone))

    # Adresses : JSON-LD (LocalBusiness, Restaurant…), puis texte visible
    addresses: list[str] = []
    for item in json_ld_items:
        raw_addr = item.get("address")
        if isinstance(raw_addr, list) and raw_addr:
            raw_addr = raw_addr[0]
        if isinstance(raw_addr, dict):
            parts = [raw_addr.get("streetAddress"), " ".join(filter(None, [str(raw_addr.get("postalCode") or ""),
                                                                          str(raw_addr.get("addressLocality") or "")]))]
            a = ", ".join(str(p).strip() for p in parts if p and str(p).strip())
            if a and a not in addresses:
                addresses.append(a)
        elif isinstance(raw_addr, str) and raw_addr.strip() and raw_addr.strip() not in addresses:
            addresses.append(raw_addr.strip())
    for a in find_addresses(full_text):
        if a not in addresses:
            addresses.append(a)

    # Sites construits en JavaScript (Nuxt, Next, Wix…) : le texte visible est vide, mais les fiches
    # (adresse, téléphone, e-mail, réseaux) sont dans les données embarquées de la page.
    embedded = " ".join(
        s.string or "" for s in BeautifulSoup(html, "html.parser").find_all("script")
        if (s.get("type") or "").lower() in ("", "application/json", "text/javascript") and s.string
        and len(s.string) < 400_000
    )
    if embedded:
        for a in find_addresses(embedded.replace('","', '" , "')):
            if a not in addresses:
                addresses.append(a)
        for mail in EMAIL_RE.findall(embedded):
            ml = mail.lower()
            if (not ml.endswith((".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".js", ".css"))
                    and not any(k in ml for k in ("sentry", "example.", "@2x", "wixpress", "domain.com"))):
                emails.add(ml)
        if not phones:
            for phone in PHONE_RE.findall(embedded)[:3]:
                phones.add(_clean_text(phone))
        for link in re.findall(r"https?:(?:\\u002F|/){2}[^\s\"'<>]+", embedded):
            link = link.replace("\\u002F", "/")
            platform = _detect_social_platform(link)
            if platform and platform not in social_links and not any(
                    k in link for k in ("/sharer", "/share", "/intent", "/plugins", "/dialog", "/embed")):
                social_links[platform] = link.rstrip("/\\")

    # Prioriser les liens internes utiles
    def _link_score(link_url: str) -> int:
        # chemins encodés (« pr%C3%A9sentation ») : on décode et on retire les accents avant de comparer
        path = unicodedata.normalize("NFKD", unquote(urlparse(link_url).path).lower())
        path = "".join(c for c in path if not unicodedata.combining(c))
        score = sum(1 for kw in PRIORITY_PATH_KEYWORDS if kw in path)
        return score - (1 if re.search(r"/(english|en|de|it|es)/", path) else 0)  # versions traduites après

    internal_links.sort(key=_link_score, reverse=True)

    return ExtractedPage(
        url=url,
        title=title,
        meta_description=meta_desc,
        og_title=og_title,
        og_description=og_desc,
        og_image=og_image,
        og_site_name=og_site_name,
        theme_color=theme_color,
        manifest_url=manifest_url,
        favicon_urls=favicon_urls[:5],
        logo_candidates=logo_candidates[:8],
        css_colors=css_colors[:10],
        fonts=fonts[:5],
        headings=headings[:25],
        paragraphs=paragraphs[:25],
        images=images[:15],
        emails=sorted(emails)[:5],
        phones=sorted(phones)[:5],
        addresses=addresses[:3],
        legal_ids=sirens_in_text(full_text),
        social_links=social_links,
        rss_feeds=rss_feeds[:3],
        stylesheet_urls=stylesheet_urls[:3],
        json_ld=json_ld_items[:10],
        internal_links=internal_links[:20],
    )


def extract_events_from_json_ld(page: ExtractedPage) -> list[EventRecord]:
    """Extrait les événements Schema.org (type Event) depuis les blocs JSON-LD."""
    events: list[EventRecord] = []
    for item in page.json_ld:
        raw_type = item.get("@type", "")
        types = raw_type if isinstance(raw_type, list) else [raw_type]
        if not any(isinstance(t, str) and "event" in t.lower() for t in types):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        loc = item.get("location")
        loc_name = None
        addr = None
        if isinstance(loc, dict):
            loc_name = loc.get("name")
            raw_addr = loc.get("address")
            if isinstance(raw_addr, dict):
                addr = ", ".join(
                    str(v)
                    for v in (
                        raw_addr.get("streetAddress"),
                        raw_addr.get("postalCode"),
                        raw_addr.get("addressLocality"),
                    )
                    if v
                )
            elif isinstance(raw_addr, str):
                addr = raw_addr
        img = item.get("image")
        if isinstance(img, list) and img:
            img = img[0]
        if isinstance(img, dict):
            img = img.get("url")
        events.append(
            EventRecord(
                name=name,
                description=str(item.get("description") or "").strip()[:500],
                start_date=str(item.get("startDate")) if item.get("startDate") else None,
                end_date=str(item.get("endDate")) if item.get("endDate") else None,
                location_name=str(loc_name) if loc_name else None,
                address=addr,
                url=str(item.get("url")) if item.get("url") else page.url,
                image_url=str(img) if isinstance(img, str) else None,
                source_url=page.url,
            )
        )
    return events


_NOT_A_PHOTO = re.compile(r"(logo|icon|picto|sprite|emoji|gravatar|avatar|badge|pixel|spacer|blank|feedburner|"
                          r"\.svg|\.gif)(\b|_|-|\.|$)", re.I)


def _int(v: Any) -> int | None:
    try:
        return int(str(v).strip().rstrip("px"))
    except (TypeError, ValueError):
        return None


def first_photo(html_text: str, base_url: str | None = None) -> str | None:
    """Première vraie photo d'un contenu HTML (description d'un flux, corps d'article) : ni logo, ni icône,
    ni image minuscule ou très allongée (bandeau) d'après ses dimensions déclarées."""
    if not html_text or "<img" not in html_text:
        return None
    for img in BeautifulSoup(html_text, "html.parser").find_all("img"):
        src = (img.get("src") or img.get("data-src") or "").strip()
        if not src or src.startswith("data:") or _NOT_A_PHOTO.search(src):
            continue
        w = _int(img.get("data-orig-width")) or _int(img.get("width"))
        h = _int(img.get("data-orig-height")) or _int(img.get("height"))
        if w and h and (min(w, h) < 200 or max(w, h) / min(w, h) > 3):
            continue
        return urljoin(base_url or "", src)
    return None


def parse_rss_xml(source_url: str, xml_text: str, max_items: int = 8) -> list[RSSItem]:
    """Parse un flux RSS 2.0 ou Atom avec la bibliothèque standard (compatible Python 3.14)."""
    items: list[RSSItem] = []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return items

    # RSS 2.0
    for item in root.findall(".//item")[:max_items]:
        title = _clean_text(item.findtext("title") or "")
        desc_raw = item.findtext("description") or ""
        desc = _clean_text(BeautifulSoup(desc_raw, "html.parser").get_text(" "))
        link = (item.findtext("link") or "").strip() or None
        pub = (item.findtext("pubDate") or "").strip() or None
        enclosure = item.find("enclosure")
        image_url = enclosure.get("url") if enclosure is not None and (enclosure.get("type") or "").startswith("image/") else None
        if not image_url:  # photo de la publication elle-même : media RSS, puis première image du contenu
            media = item.find("{http://search.yahoo.com/mrss/}content")
            if media is None:  # (un élément sans enfant est « faux » : pas de « or » ici)
                media = item.find("{http://search.yahoo.com/mrss/}thumbnail")
            image_url = media.get("url") if media is not None and media.get("url") else None
        if not image_url:
            body = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or ""
            image_url = first_photo(desc_raw, link) or first_photo(body, link)
        if title:
            items.append(
                RSSItem(
                    title=title,
                    summary=desc[:450],
                    link=link,
                    published_iso=pub,
                    image_url=image_url,
                    source_url=source_url,
                )
            )

    if items:
        return items

    # Atom (inclut YouTube media:thumbnail / media:description)
    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "media": "http://search.yahoo.com/mrss/",
    }
    for entry in root.findall(".//atom:entry", ns)[:max_items]:
        title = _clean_text(entry.findtext("atom:title", default="", namespaces=ns))
        summary_raw = (
            entry.findtext("atom:summary", default="", namespaces=ns)
            or entry.findtext("atom:content", default="", namespaces=ns)
            or entry.findtext(".//media:description", default="", namespaces=ns)
        )
        summary = _clean_text(BeautifulSoup(summary_raw, "html.parser").get_text(" "))
        link_el = entry.find("atom:link", ns)
        link = link_el.get("href") if link_el is not None else None
        pub = entry.findtext("atom:updated", default="", namespaces=ns) or entry.findtext(
            "atom:published", default="", namespaces=ns
        )
        thumb_el = entry.find(".//media:thumbnail", ns)
        image_url = thumb_el.get("url") if thumb_el is not None else None
        if not image_url:
            image_url = first_photo(summary_raw, link)
        if title:
            items.append(
                RSSItem(
                    title=title,
                    summary=summary[:450],
                    link=link,
                    published_iso=pub or None,
                    image_url=image_url,
                    source_url=source_url,
                )
            )

    return items


def parse_web_manifest(manifest_url: str, manifest_data: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Extrait couleurs (theme_color, background_color) et icônes haute résolution d'un manifest.json PWA."""
    colors: list[str] = []
    for key in ("theme_color", "background_color"):
        val = str(manifest_data.get(key) or "").strip()
        if HEX_COLOR_RE.fullmatch(val):
            nc = normalize_hex(val)
            if nc not in IGNORED_NEUTRAL_HEX and nc not in colors:
                colors.append(nc)

    icons: list[str] = []
    raw_icons = manifest_data.get("icons") or []
    if isinstance(raw_icons, list):
        # Prioriser les plus grandes icônes (ex: 512x512, 192x192)
        def _icon_size(ic: Any) -> int:
            if not isinstance(ic, dict):
                return 0
            sizes = str(ic.get("sizes") or "")
            m = re.search(r"(\d+)x\d+", sizes)
            return int(m.group(1)) if m else 0

        for ic in sorted(raw_icons, key=_icon_size, reverse=True):
            if isinstance(ic, dict) and ic.get("src"):
                abs_src = urljoin(manifest_url, str(ic["src"]))
                if abs_src not in icons:
                    icons.append(abs_src)
    return colors, icons[:4]


async def _fetch_text(client: httpx.AsyncClient, url: str) -> tuple[str | None, str | None]:
    try:
        resp = await client.get(url, follow_redirects=True)
        resp.raise_for_status()
        ctype = resp.headers.get("content-type", "").lower()
        if "html" not in ctype and "xml" not in ctype and "text" not in ctype:
            return None, f"Type de contenu non textuel: {ctype}"
        return resp.text, None
    except Exception as exc:
        return None, str(exc)


async def crawl_website(
    base_url: str,
    client: httpx.AsyncClient,
    max_pages: int = 6,
) -> tuple[list[ExtractedPage], list[RSSItem], list[EventRecord], list[CollectedSource]]:
    """Crawle la page d'accueil, jusqu'à max_pages-1 pages internes prioritaires et les flux RSS."""
    pages: list[ExtractedPage] = []
    rss_items: list[RSSItem] = []
    events: list[EventRecord] = []
    sources: list[CollectedSource] = []

    html, err = await _fetch_text(client, base_url)
    if err or not html:
        sources.append(CollectedSource(url=base_url, category="website", status="failed", error=err))
        return pages, rss_items, events, sources

    home_page = parse_html_page(base_url, html)
    pages.append(home_page)
    events.extend(extract_events_from_json_ld(home_page))
    sources.append(
        CollectedSource(
            url=base_url,
            category="website",
            title=home_page.title or home_page.og_title,
            status="ok",
            snippet=(home_page.meta_description or home_page.og_description or "")[:200],
        )
    )

    # Crawl des pages internes prioritaires, flux RSS, CSS externes (max 2) et manifest.json en parallèle
    sub_urls = home_page.internal_links[: max(0, max_pages - 1)]
    sub_tasks = [_fetch_text(client, u) for u in sub_urls]
    rss_urls = list(home_page.rss_feeds)
    rss_tasks = [_fetch_text(client, r) for r in rss_urls]
    css_urls = home_page.stylesheet_urls[:2]

    async def _fetch_css(c_url: str) -> str:
        try:
            r = await client.get(c_url, follow_redirects=True, timeout=2.5)
            r.raise_for_status()
            return r.text[:150000]
        except Exception:
            return ""

    css_tasks = [_fetch_css(c) for c in css_urls]

    async def _fetch_manifest(m_url: str) -> dict[str, Any] | None:
        try:
            r = await client.get(m_url, follow_redirects=True, timeout=2.5)
            r.raise_for_status()
            return r.json()
        except Exception:
            return None

    manifest_task = _fetch_manifest(home_page.manifest_url) if home_page.manifest_url else None

    gather_list = [*sub_tasks, *rss_tasks, *css_tasks]
    if manifest_task is not None:
        gather_list.append(manifest_task)

    results = await asyncio.gather(*gather_list, return_exceptions=True)
    idx_sub = len(sub_urls)
    idx_rss = idx_sub + len(rss_urls)
    idx_css = idx_rss + len(css_urls)

    sub_results = results[:idx_sub]
    rss_results = results[idx_sub:idx_rss]
    css_results = results[idx_rss:idx_css]
    manifest_res = results[-1] if manifest_task is not None else None

    # Enrichir les couleurs avec les feuilles CSS externes du domaine
    external_css_blob = "\n".join(c for c in css_results if isinstance(c, str) and c)
    if external_css_blob:
        for fam in extract_fonts_from_css(external_css_blob):
            if fam not in home_page.fonts:
                home_page.fonts.append(fam)
        ext_colors = extract_colors_from_css(external_css_blob, limit=8)
        for c in ext_colors:
            if c not in home_page.css_colors:
                home_page.css_colors.append(c)

    if home_page.manifest_url and isinstance(manifest_res, dict):
        m_colors, m_icons = parse_web_manifest(home_page.manifest_url, manifest_res)
        for c in reversed(m_colors):
            if c not in home_page.css_colors:
                home_page.css_colors.insert(0, c)
        for ic in reversed(m_icons):
            if ic not in home_page.logo_candidates:
                home_page.logo_candidates.insert(0, ic)
        sources.append(
            CollectedSource(
                url=home_page.manifest_url,
                category="manifest",
                title=str(manifest_res.get("short_name") or manifest_res.get("name") or "Web App Manifest"),
                status="ok",
            )
        )

    for sub_url, res in zip(sub_urls, sub_results):
        if isinstance(res, Exception):
            sources.append(CollectedSource(url=sub_url, category="website", status="failed", error=str(res)))
            continue
        sub_html, sub_err = res
        if sub_err or not sub_html:
            sources.append(CollectedSource(url=sub_url, category="website", status="failed", error=sub_err))
            continue
        sub_page = parse_html_page(sub_url, sub_html)
        pages.append(sub_page)
        events.extend(extract_events_from_json_ld(sub_page))
        sources.append(
            CollectedSource(
                url=sub_url,
                category="website",
                title=sub_page.title or sub_page.og_title,
                status="ok",
            )
        )

    for rss_url, res in zip(rss_urls, rss_results):
        if isinstance(res, Exception):
            sources.append(CollectedSource(url=rss_url, category="rss", status="failed", error=str(res)))
            continue
        rss_xml, rss_err = res
        if rss_err or not rss_xml:
            sources.append(CollectedSource(url=rss_url, category="rss", status="failed", error=rss_err))
            continue
        parsed_items = parse_rss_xml(rss_url, rss_xml)
        rss_items.extend(parsed_items)
        sources.append(
            CollectedSource(
                url=rss_url,
                category="rss",
                title=f"Flux RSS ({len(parsed_items)} articles)",
                status="ok",
            )
        )

    return pages, rss_items, events, sources
