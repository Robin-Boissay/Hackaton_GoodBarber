"""Collecte « boutique » et données structurées complémentaires.

Appelé une fois la collecte principale terminée (site officiel crawlé) :
- détecte la plateforme e-commerce (Shopify, WooCommerce, PrestaShop, Magento, Wix, BigCommerce…) ;
- récupère le catalogue produits par les API publiques de la plateforme (Shopify /products.json,
  WooCommerce Store API) ou, à défaut, par les blocs JSON-LD « Product » des pages ;
- complète les actualités par le flux du blog (Shopify /blogs/news.atom, WordPress /feed) ;
- complète contact / réseaux sociaux / horaires par le JSON-LD Organization / LocalBusiness.

Rien n'est inventé : seules des données publiées par le site lui-même sont reprises.
"""

from __future__ import annotations

import asyncio
import html as html_lib
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from src.models.collected import CollectedBundle, CollectedSource, ExtractedPage

MAX_PRODUCTS = 24

# Marqueurs HTML de plateformes e-commerce (testés sur le code source de la page d'accueil)
_PLATFORM_MARKERS: dict[str, tuple[str, ...]] = {
    "shopify": ("cdn.shopify.com", "shopify.theme", "myshopify.com", "shopify-section", "/cart.js"),
    "woocommerce": ("woocommerce", "wc-block", "wp-content/plugins/woocommerce", "add_to_cart"),
    "prestashop": ("prestashop", "/modules/ps_", "id_product"),
    "magento": ("mage/cookies", "magento", "mage-init", "/static/version"),
    "wix_stores": ("wixstores", "wix-ecommerce"),
    "bigcommerce": ("bigcommerce.com", "stencil-utils"),
    "squarespace_commerce": ("squarespace-commerce", "sqs-add-to-cart"),
}
_CART_WORDS = re.compile(r"(add[-_ ]to[-_ ]cart|ajouter au panier|/cart\b|/panier\b|checkout|mon panier)", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_JUNK_IMG = re.compile(r"(/flags?/|wordmark|[-_]logo[-_.]|\.svg(\?|$)|sprite|payment[-_]?icons?|/icons?/|favicon|badge|logo-?(visa|mastercard|paypal))", re.I)


def _plain(text: Any, limit: int = 0) -> str:
    s = html_lib.unescape(_TAG_RE.sub(" ", str(text or "")))
    s = re.sub(r"\s+", " ", s).strip()
    if limit and len(s) > limit:
        cut = s[:limit].rsplit(" ", 1)[0]
        s = cut.rstrip(",;:.") + "…"
    return s


def _float(v: Any) -> float | None:
    try:
        f = float(str(v).replace(",", ".").strip())
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def _types(item: dict) -> list[str]:
    t = item.get("@type", "")
    return [x.lower() for x in (t if isinstance(t, list) else [t]) if isinstance(x, str)]


def _walk_json_ld(items: list[Any]):
    """Parcourt récursivement les blocs JSON-LD (@graph, listes imbriquées, ItemList)."""
    stack = list(items)
    while stack:
        it = stack.pop(0)
        if isinstance(it, list):
            stack.extend(it)
        elif isinstance(it, dict):
            yield it
            for key in ("@graph", "itemListElement", "item", "hasVariant"):
                sub = it.get(key)
                if isinstance(sub, (list, dict)):
                    stack.append(sub)


def detect_platform(html: str, pages: list[ExtractedPage]) -> tuple[str | None, list[str]]:
    """Renvoie (plateforme ou None, indices) : marqueurs techniques, panier, JSON-LD Product/Offer."""
    low = (html or "").lower()
    hints: list[str] = []
    platform = None
    for name, markers in _PLATFORM_MARKERS.items():
        hit = [m for m in markers if m in low]
        if len(hit) >= (1 if name in ("shopify", "wix_stores", "bigcommerce") else 2):
            platform = name
            hints.append(f"plateforme {name} ({', '.join(hit[:2])})")
            break
    if _CART_WORDS.search(low):
        hints.append("panier / bouton d'achat")
    n_products = sum(1 for p in pages for it in _walk_json_ld(p.json_ld) if "product" in _types(it))
    if n_products:
        hints.append(f"{n_products} fiche(s) produit JSON-LD")
    if platform is None and n_products and len(hints) >= 2:
        platform = "generic_shop"
    return platform, hints


def _img_hd(url: str, width: int = 1200) -> str:
    """Shopify : demande une variante haute définition (évite les vignettes floues / trop zoomées)."""
    if "cdn.shopify.com" in url or "/cdn/shop/" in url:
        url = re.sub(r"_(\d+x\d*|\d*x\d+)(?=\.\w+(\?|$))", "", url)
        sep = "&" if "?" in url else "?"
        if "width=" not in url:
            url = f"{url}{sep}width={width}"
        if re.search(r"\.webp(\?|$)", url) and "format=" not in url:
            url += "&format=pjpg"  # GoodBarber gère mieux JPEG/PNG que WebP : conversion par le CDN Shopify
    if url.startswith("//"):
        url = "https:" + url
    if "ltwebstatic.com" in url:  # CDN Shein : « _thumbnail_405x552 » -> image d'origine
        url = re.sub(r"_thumbnail_\d+x\d+(?=\.\w+$)", "", url)
    return url


# ---------------------------------------------------------------- catalogue embarqué dans le JavaScript de la page
_NAME_KEYS = ("goods_name", "product_name", "productName", "productTitle", "product_title")
_PRICE_KEYS = ("salePrice", "sale_price", "price", "finalPrice", "final_price", "currentPrice", "priceValue")
_OLD_KEYS = ("retailPrice", "retail_price", "regular_price", "regularPrice", "original_price", "originalPrice",
             "compare_at_price", "listPrice", "list_price")
_IMG_KEYS = ("goods_img", "image", "imageUrl", "image_url", "img", "imgUrl", "thumbnail", "mainImage", "main_image",
             "images", "picture")
_URL_KEYS = ("url", "productUrl", "product_url", "link", "href", "canonicalUrl", "detailUrl", "detail_url")
_CURRENCY_SIGNS = {"€": "EUR", "$": "USD", "£": "GBP", "CHF": "CHF"}
_KEY_RE = re.compile(r'"(' + "|".join(_NAME_KEYS) + r')"\s*:\s*"')


def _price_of(v: Any) -> tuple[float | None, str | None]:
    """Prix sous toutes ses formes : 12.5, "12,50", {"amount": "12.50", "amountWithSymbol": "12,50€"}."""
    if isinstance(v, dict):
        cur = v.get("currency") or v.get("currencyCode")
        sym = str(v.get("amountWithSymbol") or v.get("formatted") or "")
        cur = cur or next((c for k, c in _CURRENCY_SIGNS.items() if k in sym), None)
        for k in ("amount", "value", "price", "raw"):
            if k in v:
                return _float(v[k]), cur
        return None, cur
    if isinstance(v, (int, float, str)):
        txt = str(v)
        cur = next((c for k, c in _CURRENCY_SIGNS.items() if k in txt), None)
        m = re.search(r"\d+(?:[.,]\d{1,2})?", txt.replace("\u00a0", "").replace(" ", ""))
        return (_float(m.group(0)) if m else None), cur
    return None, None


def _first(d: dict, keys: tuple[str, ...]) -> Any:
    return next((d[k] for k in keys if d.get(k) not in (None, "", [], {})), None)


def products_from_embedded_state(html: str, base: str) -> list[dict]:
    """Produits présents dans les données JavaScript de la page (état React/Vue/Next, ex. Shein).

    On repère chaque objet JSON qui porte un nom de produit ET un prix ET une image : ce sont les
    vignettes produit que le site affiche lui-même. Aucune page protégée (captcha) n'est sollicitée.
    """
    import json as _json

    dec = _json.JSONDecoder()
    out, seen = [], set()
    for m in _KEY_RE.finditer(html or ""):
        if len(out) >= 60:
            break
        obj = None
        start = m.start()
        for _ in range(6):  # remonte aux « { » précédentes jusqu'à l'objet qui contient la clé
            start = html.rfind("{", 0, start)
            if start < 0:
                break
            try:
                cand, _end = dec.raw_decode(html, start)
            except ValueError:
                continue
            if isinstance(cand, dict) and m.group(1) in cand:
                obj = cand
                break
        if not obj:
            continue
        title = _plain(obj.get(m.group(1)), 240)
        price, cur = _price_of(_first(obj, _PRICE_KEYS))
        img = _first(obj, _IMG_KEYS)
        if isinstance(img, list):
            img = img[0] if img else None
        if isinstance(img, dict):
            img = img.get("src") or img.get("url")
        if not (title and price and isinstance(img, str)) or title.lower() in seen:
            continue
        seen.add(title.lower())
        old, cur2 = _price_of(_first(obj, _OLD_KEYS))
        url = _first(obj, _URL_KEYS)
        gid = obj.get("goods_id") or obj.get("productId") or obj.get("product_id") or obj.get("id")
        if not isinstance(url, str) and gid and "shein." in base:  # URL produit Shein : <nom>-p-<id>.html
            import unicodedata
            ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
            url = f"/{re.sub(r'[^A-Za-z0-9]+', '-', ascii_title).strip('-')}-p-{gid}.html"
        full_title = title
        if len(title) > 70:  # titres « SEO » interminables : on garde le début, le reste va dans la description
            cut = re.split(r"[,;(]|\s[-–]\s", title)[0].strip()
            title = cut if 15 <= len(cut) <= 70 else _plain(title, 70)
        out.append({
            "title": title,
            "summary": "",
            "description": _plain(obj.get("description") or obj.get("goods_desc") or full_title, 1500),
            "price": price,
            "compare_at_price": old if old and old > price else None,
            "currency": cur or cur2 or "EUR",
            "images": [_img_hd(urljoin(base, img))],
            "url": urljoin(base, url) if isinstance(url, str) else base,
            "brand": _plain(obj.get("brand") if isinstance(obj.get("brand"), str) else "") or None,
            "category": None,
            "in_stock": None,
        })
    return out


def _shopify_products(base: str, data: dict, currency: str | None) -> list[dict]:
    out = []
    for p in data.get("products", []):
        variants = p.get("variants") or [{}]
        prices = [_float(v.get("price")) for v in variants if _float(v.get("price"))]
        price = min(prices) if prices else None
        v0 = next((v for v in variants if _float(v.get("price")) == price), variants[0])
        compare = _float(v0.get("compare_at_price"))
        images = [_img_hd(i.get("src", "")) for i in (p.get("images") or []) if i.get("src")][:4]
        out.append({
            "title": _plain(p.get("title"), 240),
            "summary": _plain(p.get("body_html"), 160),
            "description": _plain(p.get("body_html"), 1500),
            "price": price,
            "compare_at_price": compare if compare and price and compare > price else None,
            "currency": currency,
            "images": images,
            "url": urljoin(base, f"/products/{p.get('handle')}") if p.get("handle") else None,
            "brand": _plain(p.get("vendor")) or None,
            "category": _plain(p.get("product_type")) or None,
            "in_stock": any(v.get("available") for v in variants) if any("available" in v for v in variants) else None,
        })
    return out


def _woo_products(data: list) -> list[dict]:
    out = []
    for p in data:
        pr = p.get("prices") or {}
        minor = int(pr.get("currency_minor_unit") or 2)
        div = 10 ** minor

        def _p(key: str) -> float | None:
            v = _float(pr.get(key))
            return round(v / div, 2) if v else None

        price, regular = _p("price"), _p("regular_price")
        cats = [c.get("name") for c in (p.get("categories") or []) if c.get("name")]
        out.append({
            "title": _plain(p.get("name"), 240),
            "summary": _plain(p.get("short_description") or p.get("description"), 160),
            "description": _plain(p.get("description"), 1500),
            "price": price,
            "compare_at_price": regular if regular and price and regular > price else None,
            "currency": pr.get("currency_code"),
            "images": [i.get("src") for i in (p.get("images") or []) if i.get("src")][:4],
            "url": p.get("permalink"),
            "brand": None,
            "category": _plain(cats[0]) if cats else None,
            "in_stock": p.get("is_in_stock"),
        })
    return out


def products_from_json_ld(pages: list[ExtractedPage]) -> list[dict]:
    out = []
    for page in pages:
        for it in _walk_json_ld(page.json_ld):
            if "product" not in _types(it) or not it.get("name"):
                continue
            offers = it.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            price = _float(offers.get("price") or offers.get("lowPrice"))
            imgs = it.get("image") or []
            if isinstance(imgs, (str, dict)):
                imgs = [imgs]
            imgs = [i.get("url") if isinstance(i, dict) else i for i in imgs]
            brand = it.get("brand")
            avail = str(offers.get("availability") or "").lower()
            out.append({
                "title": _plain(it.get("name"), 240),
                "summary": _plain(it.get("description"), 160),
                "description": _plain(it.get("description"), 1500),
                "price": price,
                "compare_at_price": None,
                "currency": offers.get("priceCurrency"),
                "images": [_img_hd(urljoin(page.url, i)) for i in imgs if isinstance(i, str) and i][:4],
                "url": urljoin(page.url, it.get("url") or page.url),
                "brand": _plain(brand.get("name") if isinstance(brand, dict) else brand) or None,
                "category": _plain(it.get("category")) or None,
                "in_stock": ("instock" in avail) if avail else None,
            })
    return out


async def _get_json(client: httpx.AsyncClient, url: str, retries: int = 2) -> Any:
    for attempt in range(retries + 1):
        try:
            r = await client.get(url, follow_redirects=True, timeout=8.0)
            if r.status_code == 429 and attempt < retries:
                await asyncio.sleep(2.0 * (attempt + 1))  # Shopify limite le débit : on patiente
                continue
            r.raise_for_status()
            return r.json()
        except Exception:
            if attempt >= retries:
                return None
    return None


async def _get_text(client: httpx.AsyncClient, url: str) -> str | None:
    try:
        r = await client.get(url, follow_redirects=True, timeout=6.0)
        r.raise_for_status()
        return r.text
    except Exception:
        return None


def _dedup_products(items: list[dict]) -> list[dict]:
    seen, out = set(), []
    for p in items:
        key = (p.get("title") or "").lower().strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def _rank_products(items: list[dict]) -> list[dict]:
    """Produits les plus « présentables » d'abord : avec photo, prix, description, en stock."""
    def score(p: dict) -> int:
        return (3 * bool(p.get("images")) + 2 * bool(p.get("price")) + bool(p.get("summary"))
                + (1 if p.get("in_stock") is not False else -2) + bool(p.get("compare_at_price")))
    ranked = sorted(items, key=score, reverse=True)
    # Variété : une catégorie à la fois (évite 10 « packs » d'affilée en tête de vitrine)
    buckets: dict[str, list[dict]] = {}
    for p in ranked:
        buckets.setdefault((p.get("category") or "").lower(), []).append(p)
    out: list[dict] = []
    while any(buckets.values()):
        for key in list(buckets):
            if buckets[key]:
                out.append(buckets[key].pop(0))
    return out


def _organization_info(pages: list[ExtractedPage]) -> dict[str, Any]:
    """Coordonnées et réseaux publiés en JSON-LD (Organization, LocalBusiness, Store…)."""
    info: dict[str, Any] = {"sameAs": [], "emails": [], "phones": [], "addresses": [], "hours": None, "logo": None}
    org_types = ("organization", "localbusiness", "store", "restaurant", "onlinestore", "corporation")
    for page in pages:
        for it in _walk_json_ld(page.json_ld):
            if not any(t in org_types or t.endswith("store") or t.endswith("business") for t in _types(it)):
                continue
            same = it.get("sameAs") or []
            info["sameAs"] += [same] if isinstance(same, str) else [s for s in same if isinstance(s, str)]
            if it.get("email"):
                info["emails"].append(str(it["email"]).replace("mailto:", "").strip())
            if it.get("telephone"):
                info["phones"].append(str(it["telephone"]).strip())
            addr = it.get("address")
            if isinstance(addr, dict):
                parts = [addr.get("streetAddress"), addr.get("postalCode"), addr.get("addressLocality")]
                line = " ".join(_plain(x) for x in parts if x)
                if line.strip():
                    info["addresses"].append(line.strip())
            elif isinstance(addr, str) and addr.strip():
                info["addresses"].append(_plain(addr))
            hours = it.get("openingHours")
            if hours and not info["hours"]:
                info["hours"] = ", ".join(hours) if isinstance(hours, list) else str(hours)
            logo = it.get("logo")
            if isinstance(logo, dict):
                logo = logo.get("url")
            if isinstance(logo, str) and logo and not info["logo"]:
                info["logo"] = urljoin(page.url, logo)
    return info


_SOCIAL_HOSTS = {
    "instagram.com": "instagram", "facebook.com": "facebook", "tiktok.com": "tiktok", "youtube.com": "youtube",
    "x.com": "twitter", "twitter.com": "twitter", "linkedin.com": "linkedin", "pinterest.": "pinterest",
}


_INDEX_TITLES = re.compile(r"^(news|blog|actualit[ée]s?|journal|articles?|le blog|nos actualit[ée]s|home|accueil)$", re.I)
_JOB_LINK = re.compile(r"(//(jobs|careers|carrieres|recrutement)\.|/(jobs?|careers?|carrieres?|recrutement|emplois?|offres-d-emploi)(/|\.rss|$))", re.I)
_LANG_SEG = re.compile(r"/(en|de|es|it|nl|pt|en-[a-z]{2})(?=/)", re.I)
_OG_IMAGE = re.compile(r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)', re.I)
_OG_IMAGE_REV = re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)', re.I)


async def _polish_articles(bundle: CollectedBundle, client: httpx.AsyncClient) -> None:
    """Actualités pertinentes : sans page d'index (« News »), sans doublon de langue, avec une image."""
    items = [i for i in bundle.rss_items if not _INDEX_TITLES.match((i.title or "").strip())
             and not _JOB_LINK.search(i.link or "") and not _JOB_LINK.search(i.source_url or "")]
    # Doublons de langue : même article en /en/… et en version française -> on garde la version française
    by_slug: dict[str, Any] = {}
    for it in items:
        link = it.link or ""
        slug = urlparse(link).path.rstrip("/").rsplit("/", 1)[-1].lower() if link else (it.title or "").lower()
        prev = by_slug.get(slug)
        if prev is None or (_LANG_SEG.search(urlparse(prev.link or "").path or "") and not _LANG_SEG.search(urlparse(link).path or "")):
            by_slug[slug] = it
    items = [it for it in items if by_slug.get(urlparse(it.link or "").path.rstrip("/").rsplit("/", 1)[-1].lower()
                                               if it.link else (it.title or "").lower()) is it]

    # Image de couverture des articles qui n'en ont pas (og:image de la page de l'article)
    async def _cover(it: Any) -> None:
        if it.image_url or not (it.link or "").startswith("http"):
            return
        page = await _get_text(client, it.link)
        m = page and (_OG_IMAGE.search(page) or _OG_IMAGE_REV.search(page))
        if m:
            img = urljoin(it.link, html_lib.unescape(m.group(1)))
            if not _JUNK_IMG.search(img):
                it.image_url = _img_hd(img)
    await asyncio.gather(*[_cover(it) for it in items[:15]], return_exceptions=True)
    bundle.rss_items = items


async def enrich_bundle(bundle: CollectedBundle, client: httpx.AsyncClient) -> dict[str, Any]:
    """Complète le bundle en place (produits, plateforme, blog, contact JSON-LD). Renvoie un résumé."""
    from src.collectors.web_extractor import parse_rss_xml

    site = bundle.primary_website
    summary: dict[str, Any] = {"platform": None, "products": 0, "blog_items": 0}
    if not site:
        return summary
    base = f"{urlparse(site).scheme or 'https'}://{urlparse(site).netloc or urlparse(site).path}"
    home_html = await _get_text(client, base) or ""

    platform, hints = detect_platform(home_html, bundle.pages)
    products: list[dict] = []
    source_url = base

    if platform == "shopify" or "cdn.shopify.com" in home_html:
        platform = "shopify"
        currency = None
        m = re.search(r'Shopify\.currency\s*=\s*\{[^}]*"active"\s*:\s*"([A-Z]{3})"', home_html)
        if m:
            currency = m.group(1)
        data = await _get_json(client, urljoin(base, "/products.json?limit=60"))
        if isinstance(data, dict):
            products = _shopify_products(base, data, currency or "EUR")
            source_url = urljoin(base, "/products.json")
    if not products and platform in (None, "woocommerce"):
        data = await _get_json(client, urljoin(base, "/wp-json/wc/store/v1/products?per_page=40"), retries=0)
        if isinstance(data, list) and data:
            platform = "woocommerce"
            products = _woo_products(data)
            source_url = urljoin(base, "/wp-json/wc/store/v1/products")
    if not products:
        products = products_from_json_ld(bundle.pages)
        if products and platform is None:
            platform = "generic_shop"
    if not products and home_html:  # boutique sur-mesure (Shein…) : vignettes produit embarquées dans la page
        products = products_from_embedded_state(home_html, base)
        if products:
            hints.append(f"{len(products)} produit(s) dans les données de la page")
            platform = platform or "custom_shop"

    products = _rank_products(_dedup_products([p for p in products if p.get("title")]))[:MAX_PRODUCTS]
    for p in products:
        p["source_url"] = source_url
    bundle.products = products
    bundle.shop_platform = platform
    bundle.shop_hints = hints
    summary.update(platform=platform, products=len(products), hints=hints)
    if products:
        bundle.sources.append(CollectedSource(
            url=source_url, category="website", status="ok",
            title=f"Catalogue {platform or 'boutique'} : {len(products)} produit(s)",
            snippet=", ".join(p["title"] for p in products[:5])[:200],
        ))

    # Blog : Shopify /blogs/news.atom, WordPress /feed — les articles du blog passent en tête des actualités
    feeds = ["/blogs/news.atom", "/blogs/journal.atom", "/blogs/blog.atom"] if platform == "shopify" else ["/feed", "/blog/feed"]
    for path in feeds:
        xml = await _get_text(client, urljoin(base, path))
        if xml and ("<rss" in xml[:500] or "<feed" in xml[:500]):
            items = parse_rss_xml(urljoin(base, path), xml, max_items=10)
            if items:
                known = {(i.link or "").rstrip("/") for i in items}
                bundle.rss_items = items + [i for i in bundle.rss_items if (i.link or "").rstrip("/") not in known]
                summary["blog_items"] = len(items)
                bundle.sources.append(CollectedSource(url=urljoin(base, path), category="rss", status="ok",
                                                      title=f"Blog : {len(items)} article(s)"))
                break

    await _polish_articles(bundle, client)

    # Visuels techniques (drapeaux de langue, icônes de paiement, sprites, SVG) : jamais des photos d'app
    bundle.images = [i for i in bundle.images if not _JUNK_IMG.search(i)]

    # Contact / réseaux / horaires publiés en JSON-LD
    org = _organization_info(bundle.pages)
    for link in org["sameAs"]:
        host = urlparse(link).netloc.lower()
        for marker, name in _SOCIAL_HOSTS.items():
            if marker in host:
                bundle.social_links.setdefault(name, link)
    for e in org["emails"]:
        if e not in bundle.contact_emails:
            bundle.contact_emails.append(e)
    for ph in org["phones"]:
        if ph not in bundle.contact_phones:
            bundle.contact_phones.append(ph)
    for a in org["addresses"]:
        if a not in bundle.addresses:
            bundle.addresses.append(a)
    if org["logo"] and org["logo"] not in bundle.logo_candidates:
        bundle.logo_candidates.insert(0, org["logo"])
    if org["hours"]:
        bundle.gemini_profile = bundle.gemini_profile or {}
        if not bundle.gemini_profile.get("opening_hours"):
            bundle.gemini_profile["opening_hours"] = org["hours"]
    return summary
