"""Contrat du JSON échangé entre le groupe « collecte » et le builder GoodBarber.

Le builder ne va chercher AUCUNE donnée lui-même : tout vient du JSON (format décrit dans FORMAT_JSON.md
et goodbarber_payload.schema.json). Ce module :
  - ``check_payload``     : contrôle le JSON reçu (erreurs bloquantes / avertissements) ;
  - ``collected_style``   : traduit la charte relevée par la collecte (visual_identity) en réglages de design ;
  - ``effective_payload`` : fusionne  design_overrides (choix imposés) > charte collectée > Gemini.
"""
from __future__ import annotations

import re
from html import escape as _esc
from typing import Any

HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
PROVENANCES = {"collected", "ai_generated", "user_input"}
SECTIONS = ("articles", "events", "places", "photos", "videos", "products")


# ----------------------------------------------------------------------------- charte collectée -> design
def collected_style(payload: dict[str, Any]) -> dict[str, Any]:
    """visual_identity (rempli par la collecte) -> fragment de design_overrides."""
    vi = payload.get("visual_identity") or {}
    header, buttons, fonts_in = vi.get("header") or {}, vi.get("buttons") or {}, vi.get("fonts") or {}

    def hx(v: Any) -> str | None:
        return v.upper() if isinstance(v, str) and HEX.match(v) else None

    palette = {k: v for k, v in {
        "primary": hx(vi.get("primary_hex")),
        # l'accent pilote les boutons : la couleur de bouton du site prime
        "accent": hx(buttons.get("background_hex")) or hx(vi.get("secondary_hex")) or hx(vi.get("link_hex")),
        "background": hx(vi.get("background_hex")),
        "surface": hx(vi.get("surface_hex")),
        "text": hx(vi.get("text_primary_hex")),
        "text_muted": hx(vi.get("text_secondary_hex")),
        "header_bg": hx(header.get("background_hex")),
        "header_fg": hx(header.get("text_hex")),
    }.items() if v}
    fonts = {k: v for k, v in {
        "title": fonts_in.get("title") or vi.get("font_title"),          # font_title : ancien format accepté
        "title_weight": fonts_in.get("title_weight"),
        "body": fonts_in.get("body") or vi.get("font_body"),
        "header_weight": header.get("font_weight"),
    }.items() if v}
    out: dict[str, Any] = {}
    if palette:
        out["palette"] = palette
    if fonts:
        out["fonts"] = fonts
    r = buttons.get("radius_px")
    if isinstance(r, (int, float)):
        out["button_shape"] = "Square" if r <= 2 else ("Round" if r >= 18 else "Rounded")
    return out


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """Fusion récursive ; une valeur null/absente dans ``over`` ne remplace rien."""
    out = dict(base)
    for k, v in (over or {}).items():
        if v is None:
            continue
        out[k] = _merge(out.get(k) or {}, v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def effective_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Retourne (payload dont design_overrides = charte collectée + choix imposés, charte collectée)."""
    style = collected_style(payload)
    if not style:
        return payload, {}
    eff = dict(payload)
    eff["design_overrides"] = _merge(style, payload.get("design_overrides") or {})
    return eff, style


# ----------------------------------------------------------------------------- contrôle du JSON
def check_payload(p: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Retourne (erreurs bloquantes, avertissements)."""
    errors: list[str] = []
    warns: list[str] = []
    ident = p.get("identity") or {}
    if not (ident.get("app_name") or "").strip():
        errors.append("identity.app_name est obligatoire.")
    elif len(ident["app_name"]) > 30:
        warns.append("identity.app_name dépasse 30 caractères : il sera tronqué.")

    tpl_name = p.get("app_template") or (p.get("design_overrides") or {}).get("app_template")
    if tpl_name:
        from design_director import load_app_templates
        known = sorted((load_app_templates().get("templates") or {}).keys())
        if tpl_name not in known:
            errors.append(f"app_template = {tpl_name!r} inconnu ; templates disponibles : {', '.join(known)}.")

    brief = p.get("design_brief")
    if brief is not None and not isinstance(brief, str):
        errors.append("design_brief doit être un texte (ou null).")
    elif isinstance(brief, str) and len(brief) > 2000:
        warns.append("design_brief dépasse 2000 caractères : il sera tronqué.")

    vi = p.get("visual_identity") or {}
    for path, v in _walk(vi, "visual_identity"):
        if path.endswith("_hex") and v is not None and not (isinstance(v, str) and HEX.match(v)):
            errors.append(f"{path} = {v!r} : attendu #RRGGBB.")
    logo = vi.get("logo_url")
    if logo and not str(logo).startswith(("https://", "data:image/")):
        warns.append("visual_identity.logo_url doit être une URL https:// publique ou une data URI.")

    contents = p.get("contents") or {}
    if not any(contents.get(k) for k in SECTIONS):
        errors.append("contents est vide : au moins une rubrique (articles, events, places, photos, videos, products) doit avoir du contenu.")
    for k in contents:
        if k not in SECTIONS:
            warns.append(f"contents.{k} : rubrique inconnue, ignorée (attendu : {', '.join(SECTIONS)}).")
    for i, it in enumerate(contents.get("articles") or []):
        _common(it, f"contents.articles[{i}]", errors, warns)
    for i, it in enumerate(contents.get("events") or []):
        _common(it, f"contents.events[{i}]", errors, warns)
        if not (it.get("starts_at") and it.get("ends_at")):
            errors.append(f"contents.events[{i}] : starts_at et ends_at obligatoires (RFC 3339 avec fuseau).")
        for f in ("starts_at", "ends_at"):
            if it.get(f) and not _rfc3339(it[f]):
                errors.append(f"contents.events[{i}].{f} = {it[f]!r} : format attendu 2026-12-12T20:00:00+01:00.")
    for i, it in enumerate(contents.get("places") or []):
        _common(it, f"contents.places[{i}]", errors, warns)
        if not isinstance(it.get("latitude"), (int, float)) or not isinstance(it.get("longitude"), (int, float)):
            warns.append(f"contents.places[{i}] : latitude/longitude manquantes -> lieu non publié.")
        if not it.get("address"):
            errors.append(f"contents.places[{i}] : address obligatoire.")
    for i, it in enumerate(contents.get("products") or []):
        path = f"contents.products[{i}]"
        if not (it.get("title") or "").strip():
            errors.append(f"{path} : title obligatoire.")
        for f in ("price", "compare_at_price"):
            if it.get(f) is not None and _price(it[f]) is None:
                errors.append(f"{path}.{f} = {it[f]!r} : nombre attendu (ex. 29.9 ou \"29,90\").")
        if it.get("price") is None:
            warns.append(f"{path} : price absent -> produit affiché sans prix.")
        if not any(str(u).startswith(("https://", "data:image/")) for u in (it.get("images") or [])):
            warns.append(f"{path} : aucune image https:// -> fiche produit sans photo.")
        if not str(it.get("url") or "").startswith("http"):
            warns.append(f"{path} : url absente -> pas de bouton « Acheter en ligne ».")
        _provenance(it, path, warns)
    for i, it in enumerate(contents.get("videos") or []):
        if not (it.get("title") or "").strip():
            errors.append(f"contents.videos[{i}] : title obligatoire.")
        if not (it.get("video_url") or it.get("embed")):
            errors.append(f"contents.videos[{i}] : video_url (YouTube, Vimeo) ou embed (<iframe>) obligatoire.")
        elif it.get("video_url") and not video_embed(it):
            warns.append(f"contents.videos[{i}] : {it['video_url']} n'est pas une URL YouTube/Vimeo reconnue -> vidéo ignorée.")
        _provenance(it, f"contents.videos[{i}]", warns)
    for i, it in enumerate(contents.get("photos") or []):
        if not it.get("image"):
            errors.append(f"contents.photos[{i}] : image obligatoire (URL https:// ou data URI).")
        _provenance(it, f"contents.photos[{i}]", warns)
    return errors, warns


def _common(it: dict[str, Any], path: str, errors: list[str], warns: list[str]) -> None:
    if not (it.get("title") or "").strip():
        errors.append(f"{path} : title obligatoire.")
    if it.get("date") and not _rfc3339(it["date"]):
        errors.append(f"{path}.date = {it['date']!r} : format attendu 2026-12-10T17:22:00+01:00.")
    for j, b in enumerate(it.get("blocks") or []):
        kind = b.get("kind")
        if kind not in ("text", "photo", "quote", "embed"):
            errors.append(f"{path}.blocks[{j}].kind = {kind!r} : attendu text, photo, quote ou embed.")
        elif kind == "photo" and not b.get("image"):
            errors.append(f"{path}.blocks[{j}] : un bloc photo doit avoir image.")
    _provenance(it, path, warns)


def _provenance(it: dict[str, Any], path: str, warns: list[str]) -> None:
    if it.get("provenance") not in PROVENANCES:
        warns.append(f"{path}.provenance = {it.get('provenance')!r} : attendu collected, ai_generated ou user_input "
                     "(sert à distinguer collecté / généré).")


def _price(v: Any) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if isinstance(v, str):
        s = re.sub(r"[^\d,.\-]", "", v).replace(",", ".")
        if s.count(".") > 1:  # 1.299.90 -> 1299.90
            head, _, tail = s.rpartition(".")
            s = head.replace(".", "") + "." + tail
        try:
            return float(s)
        except ValueError:
            return None
    return None


def format_price(v: Any, currency: str | None = "EUR") -> str | None:
    """29.9 -> « 29,90 € » (format français)."""
    n = _price(v)
    if n is None:
        return None
    sym = {"EUR": "€", "USD": "$", "GBP": "£", "CHF": "CHF"}.get((currency or "EUR").upper(), currency or "€")
    txt = f"{n:,.2f}".replace(",", " ").replace(".", ",")
    return f"{txt} {sym}" if sym != "$" else f"{sym}{txt}"


def product_as_article(it: dict[str, Any]) -> dict[str, Any]:
    """Produit (vitrine e-commerce) -> élément de rubrique : photos, prix (barré si promo), description,
    bouton « Acheter en ligne ». Rien n'est inventé : un champ absent n'est pas affiché."""
    from html import escape
    cur = it.get("currency") or "EUR"
    price, old = format_price(it.get("price"), cur), format_price(it.get("compare_at_price"), cur)
    if old and price and (_price(it.get("compare_at_price")) or 0) <= (_price(it.get("price")) or 0):
        old = None  # un « ancien prix » inférieur au prix n'est pas une promo
    imgs = [u for u in (it.get("images") or []) if str(u).startswith(("https://", "data:image/"))][:6]
    blocks: list[dict[str, Any]] = [{"kind": "photo", "image": u, "alt_text": (it.get("title") or "")[:120],
                                     "is_thumbnail": i == 0} for i, u in enumerate(imgs)]
    head = ""
    if price:
        head += f"<p><strong>{escape(price)}</strong>" + (f" &nbsp;<s>{escape(old)}</s>" if old else "") + "</p>"
    facts = [x for x in (it.get("brand"), it.get("category"),
                         {True: "En stock", False: "Rupture de stock"}.get(it.get("in_stock"))) if x]
    if facts:
        head += "<p>" + " · ".join(escape(str(x)) for x in facts) + "</p>"
    desc = it.get("description_html") or "".join(f"<p>{escape(x.strip())}</p>"
                                                  for x in str(it.get("description") or "").split("\n") if x.strip())
    url = str(it.get("url") or "")
    cta = f'<p><a href="{escape(url)}"><strong>Acheter en ligne</strong></a></p>' if url.startswith("http") else ""
    if head or desc or cta:
        blocks.append({"kind": "text", "text": head + desc + cta})
    summary = " · ".join(x for x in ((price + (f" au lieu de {old}" if old else "")) if price else None,
                                     it.get("summary")) if x)
    return {"title": it.get("title"), "summary": summary or None, "blocks": blocks,
            "provenance": it.get("provenance"), "source_url": it.get("source_url") or url or None}


def video_embed(it: dict[str, Any]) -> str | None:
    """Lecteur <iframe> d'une vidéo YouTube / Vimeo (ou ``embed`` fourni tel quel)."""
    if it.get("embed"):
        return it["embed"]
    u = str(it.get("video_url") or "")
    m = re.search(r"(?:youtube\.com/(?:watch\?v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{6,})", u)
    if m:
        src = f"https://www.youtube.com/embed/{m.group(1)}"
    else:
        m = re.search(r"vimeo\.com/(?:video/)?(\d+)", u)
        if not m:
            return None
        src = f"https://player.vimeo.com/video/{m.group(1)}"
    return (f'<iframe width="100%" height="315" src="{src}" title="{_esc(str(it.get("title") or "Vidéo")[:80])}" '
            'frameborder="0" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" '
            'allowfullscreen></iframe>')


def _rfc3339(v: Any) -> bool:
    return isinstance(v, str) and bool(re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?([+-]\d{2}:\d{2}|Z)$", v))


def _walk(obj: Any, path: str):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, f"{path}.{k}")
    elif not isinstance(obj, list):
        yield path, obj


# ----------------------------------------------------------------------------- format « sections » de la collecte
# La collecte peut livrer un format plat (app_name à la racine, liste ``sections`` avec ``items``).
# ``normalize_payload`` le convertit vers le format du builder (identity / visual_identity / contents),
# sans rien inventer : un champ absent reste absent.
_ARTICLE_TYPES = {"articles", "article", "news", "actualites", "blog", "rss", "press", "services", "offers", "offres",
                  "faq", "custom", "text", "content"}
_EVENT_TYPES = {"events", "event", "agenda", "calendar"}
_PLACE_TYPES = {"contact", "map", "maps", "places", "place", "locations", "lieux"}
_PHOTO_TYPES = {"photos", "photo", "gallery", "galerie", "photo_galleries", "images"}
_VIDEO_TYPES = {"videos", "video", "youtube", "vimeo"}
_PRODUCT_TYPES = {"products", "product", "shop", "boutique", "catalog", "catalogue", "store", "ecommerce"}


def is_sections_format(p: dict[str, Any]) -> bool:
    return isinstance(p.get("sections"), list) and "contents" not in p and "identity" not in p


def _prov(it: dict[str, Any], sec: dict[str, Any]) -> str:
    origin = ((it.get("provenance") or {}).get("origin") or (sec.get("provenance") or {}).get("origin") or "")
    return {"collected": "collected", "hybrid": "collected", "generated": "ai_generated",
            "ai_generated": "ai_generated", "user_input": "user_input"}.get(str(origin).lower(), "collected")


def _src(it: dict[str, Any]) -> str | None:
    urls = (it.get("provenance") or {}).get("source_urls") or []
    return it.get("external_url") or next((u for u in urls if str(u).startswith("http")), None)


def _html(text: Any) -> str:
    import html as _h
    parts = [x.strip() for x in re.split(r"\n\s*\n|\n", str(text or "")) if x.strip()]
    return "".join(f"<p>{_h.escape(x, quote=False)}</p>" for x in parts)


def _date(v: Any) -> str | None:
    if not isinstance(v, str) or not v.strip():
        return None
    v = v.strip().replace(" ", "T")
    if re.match(r"^\d{4}-\d{2}-\d{2}$", v):
        v += "T00:00:00Z"
    if re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(\.\d+)?$", v):
        v = re.sub(r"\.\d+$", "", v) + "Z"
    v = re.sub(r"\.\d+(?=[Z+-])", "", v)
    return v if _rfc3339(v) else None


def _num(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


_SOCIAL_HOSTS = {"instagram.com": "Instagram", "facebook.com": "Facebook", "youtube.com": "YouTube", "youtu.be": "YouTube",
                 "linkedin.com": "LinkedIn", "x.com": "X", "twitter.com": "X", "tiktok.com": "TikTok",
                 "threads.net": "Threads", "pinterest.": "Pinterest", "whatsapp.com": "WhatsApp"}
_PLACEHOLDER_IMG = re.compile(r"(placeholder|no[-_]?image|default[-_.]|/thumbnail\.)", re.I)


def social_network(url: Any) -> str | None:
    u = str(url or "").lower()
    return next((name for host, name in _SOCIAL_HOSTS.items() if host in u), None)


def _link_label(url: str) -> str:
    net = social_network(url)
    return f"Voir sur {net}" if net else "En savoir plus sur le site"


def _is_google_font(name: Any) -> bool:
    """« Montserrat », « Open Sans » : oui ; « mundial-demibold » (police privée du site) : non."""
    return isinstance(name, str) and bool(re.match(r"^[A-Z][A-Za-z0-9]+( [A-Z0-9][A-Za-z0-9]*)*$", name.strip()))


def normalize_payload(p: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Format « sections » -> format builder. Retourne (payload, notes de conversion).

    Tout ce qui est exploitable est repris : textes, images publiques, dates, liens sources, vidéos, réseaux
    sociaux (avec leurs chiffres), contact, coordonnées GPS, charte. Rien n'est inventé.
    """
    if not is_sections_format(p):
        return p, []
    notes: list[str] = ["JSON au format « sections » (collecte) converti automatiquement vers le format builder."]
    secs = [s for s in p["sections"] if isinstance(s, dict)]
    unreachable: list[str] = []

    def img(it: dict[str, Any]) -> str | None:
        u = str(it.get("image_url") or "")
        if not u:
            return None
        if u.startswith("data:image/"):
            return u
        if not u.startswith("https://"):
            unreachable.append(u)  # http://localhost… : GoodBarber ne peut pas aller la chercher
            return None
        return None if _PLACEHOLDER_IMG.search(u) else u

    def common(it: dict[str, Any], sec: dict[str, Any], link: bool = True) -> dict[str, Any]:
        blocks: list[dict[str, Any]] = []
        if img(it):
            blocks.append({"kind": "photo", "image": img(it), "alt_text": (it.get("title") or "")[:120], "is_thumbnail": True})
        text = _html(it.get("body")) or (_html(it.get("summary")) if not it.get("body") else "")
        url = it.get("external_url")
        if link and url:
            text += f'<p><a href="{url}">{_link_label(url)}</a></p>'
        if text:
            blocks.append({"kind": "text", "text": text})
        summary = it.get("summary") or (str(it.get("body") or "").strip().split("\n")[0][:200] or None)
        out = {"title": (it.get("title") or "").strip()[:250], "summary": summary,
               "blocks": blocks, "provenance": _prov(it, sec), "source_url": _src(it)}
        return {k: v for k, v in out.items() if v not in (None, [], "")}

    contact = p.get("contact") or {}
    socials: dict[str, dict[str, Any]] = {}
    for k, url in (p.get("social_links") or {}).items():
        if url:
            name = social_network(url) or str(k).capitalize()
            socials[name] = {"name": name, "url": url}
    identity: dict[str, Any] = {
        "app_name": p.get("app_name"), "sector": p.get("suggested_sector") or p.get("sector") or p.get("entity_type"),
        "tagline": p.get("tagline"), "website": contact.get("website") or p.get("website"),
        "contact": {k: contact.get(k) for k in ("address", "phone", "email", "opening_hours") if contact.get(k)},
        "activity_summary": p.get("activity_summary"), "target_audiences": p.get("target_audiences"),
        "tone": p.get("tone"), "about_blocks": [],
    }
    contents: dict[str, list[dict[str, Any]]] = {k: [] for k in SECTIONS}
    for sec in secs:
        st = str(sec.get("section_type") or sec.get("id") or "").lower()
        items = [it for it in sec.get("items") or [] if isinstance(it, dict)]
        if st == "home":
            if items:
                identity["home_intro"] = {"title": items[0].get("title"), "text": items[0].get("body") or items[0].get("summary")}
                if img(items[0]):
                    identity["cover_image"] = img(items[0])
        elif st in ("about", "cms_about", "presentation"):
            for it in items:
                net = social_network(it.get("external_url"))
                if net:  # « Instagram : 62K abonnés » -> chiffre rattaché au réseau
                    entry = socials.setdefault(net, {"name": net, "url": it["external_url"]})
                    entry["label"] = it.get("title")
                elif it.get("body") or it.get("summary"):
                    identity["about_blocks"].append({"kind": "text", "text": _html(it.get("body") or it.get("summary")),
                                                     "title": it.get("title"), "provenance": _prov(it, sec),
                                                     "source_url": _src(it)})
        elif st in ("social", "social_links", "links"):
            for it in items:
                url = it.get("external_url")
                if url:
                    name = social_network(url) or (it.get("title") or "Lien")
                    socials.setdefault(name, {"name": name, "url": url})
        elif st in _PRODUCT_TYPES:
            for it in items:
                if not it.get("title"):
                    continue
                imgs = [img(it)] if img(it) else []
                imgs += [u for u in (it.get("images") or []) if str(u).startswith(("https://", "data:image/"))]
                pr = {"title": it["title"].strip()[:250], "summary": it.get("summary"),
                      "description": it.get("body") or it.get("description"),
                      "price": it.get("price"), "compare_at_price": it.get("compare_at_price") or it.get("old_price"),
                      "currency": it.get("currency"), "images": list(dict.fromkeys(imgs)),
                      "url": it.get("external_url") or it.get("url"), "brand": it.get("brand"),
                      "category": it.get("category") or (it.get("tags") or [None])[0], "in_stock": it.get("in_stock"),
                      "provenance": _prov(it, sec), "source_url": _src(it)}
                contents["products"].append({k: v for k, v in pr.items() if v not in (None, [], "")})
        elif st in _VIDEO_TYPES:
            for it in items:
                url = it.get("external_url") or it.get("video_url")
                if not url and not it.get("embed"):
                    continue
                v = common(it, sec, link=False)
                v.pop("blocks", None)
                v.update({k: x for k, x in {"video_url": url, "embed": it.get("embed"),
                                            "thumbnail": img(it), "date": _date(it.get("date_iso"))}.items() if x})
                contents["videos"].append(v)
        elif st in _EVENT_TYPES:
            for it in items:
                ev = common(it, sec)
                ev["starts_at"], ev["ends_at"] = _date(it.get("date_iso")), _date(it.get("end_date_iso") or it.get("date_iso"))
                loc = it.get("location") or {}
                if loc.get("address"):
                    ev["address"] = loc["address"]
                if it.get("external_url"):
                    ev["event_url"] = it["external_url"]
                if ev["starts_at"] and ev["ends_at"]:
                    contents["events"].append(ev)
                else:
                    notes.append(f"Événement « {ev.get('title')} » ignoré : date absente ou illisible.")
        elif st in _PLACE_TYPES:
            for it in items:
                loc = it.get("location") or {}
                if not loc.get("address"):
                    continue
                pl = common(it, sec)
                pl["address"] = loc["address"]
                lat = _num(loc.get("latitude", loc.get("lat")))
                lon = _num(loc.get("longitude", loc.get("lon", loc.get("lng"))))
                if lat is not None and lon is not None:
                    pl["latitude"], pl["longitude"] = lat, lon
                for k in ("phone", "email"):
                    if contact.get(k):
                        pl[k] = contact[k]
                if contact.get("website") or it.get("external_url"):
                    pl["website"] = contact.get("website") or it.get("external_url")
                contents["places"].append(pl)
        elif st in _PHOTO_TYPES:
            for it in items:
                if img(it):
                    contents["photos"].append({k: v for k, v in {
                        "image": img(it), "title": it.get("title"), "description": it.get("summary"),
                        "provenance": _prov(it, sec), "source_url": _src(it)}.items() if v})
        elif st in _ARTICLE_TYPES:
            for it in items:
                art = common(it, sec)
                d = _date(it.get("date_iso"))
                if d:
                    art["date"] = d
                if art.get("title"):
                    contents["articles"].append(art)
        else:
            notes.append(f"Rubrique « {sec.get('title')} » (type {st!r}) non prise en charge : ignorée.")
    # actus et vidéos : les plus récentes d'abord, les pages sans date ensuite
    for k in ("articles", "videos"):
        contents[k].sort(key=lambda x: x.get("date") or "", reverse=True)
    if socials:
        identity["social_links"] = list(socials.values())
    if unreachable:
        notes.append(f"{len(unreachable)} image(s) non publique(s) ignorée(s) (ex. {unreachable[0][:70]}) : "
                     "GoodBarber ne peut lire que des URL https:// publiques ou des data URI.")

    vi_in = p.get("visual_identity") or {}

    def hx(v: Any) -> str | None:
        return v.upper() if isinstance(v, str) and HEX.match(v) else None
    bg = hx(vi_in.get("background_color"))
    primary = hx(vi_in.get("primary_color"))
    # couleur des boutons : celle du site si relevée, sinon la couleur de marque la plus lisible sur fond clair
    candidates = [c for c in (hx(vi_in.get("button_bg")), hx(vi_in.get("link_color")), hx(vi_in.get("secondary_color")),
                              hx(vi_in.get("accent_color"))) if c and c != primary]
    from design_director import contrast  # import local : évite une dépendance circulaire au chargement
    accent = hx(vi_in.get("button_bg")) or (max(candidates, key=lambda c: contrast(c, bg or "#FFFFFF")) if candidates else None)
    title_font = vi_in.get("font_suggestion") if _is_google_font(vi_in.get("font_suggestion")) else None
    body_font = vi_in.get("body_font") if _is_google_font(vi_in.get("body_font")) else None
    vi = {
        "source": "collecte (format sections)",
        "logo_url": vi_in.get("logo_url"),
        "primary_hex": primary,
        "secondary_hex": accent,
        "background_hex": bg if bg and bg != "#FFFFFF" else None,  # blanc pur : fond légèrement teinté choisi par Gemini
        "text_primary_hex": hx(vi_in.get("text_color")),
        "link_hex": hx(vi_in.get("link_color")),
        "brand_colors": [c for c in (hx(x) for x in vi_in.get("palette") or []) if c],
        "header": {"background_hex": hx(vi_in.get("header_bg")), "text_hex": hx(vi_in.get("header_text")),
                   "font_weight": vi_in.get("header_font_weight")},
        "buttons": {"background_hex": hx(vi_in.get("button_bg")), "text_hex": hx(vi_in.get("button_text")),
                    "radius_px": vi_in.get("button_radius_px")},
        "fonts": {"title": title_font, "title_weight": vi_in.get("heading_font_weight"), "body": body_font},
        "notes": {k: vi_in.get(k) for k in ("palette_theme", "font_suggestion", "body_font", "header_style",
                                            "secondary_color", "accent_color") if vi_in.get(k)},
    }
    for grp in ("header", "buttons", "fonts"):
        vi[grp] = {k: v for k, v in vi[grp].items() if v is not None}
    out = {
        "schema_version": "1.1.0",
        "source_format": f"sections {p.get('schema_version', '?')}",
        "identity": {k: v for k, v in identity.items() if v not in (None, [], {}, "")},
        "visual_identity": {k: v for k, v in vi.items() if v not in (None, [], {}, "")},
        "contents": {k: v for k, v in contents.items() if v},
        "telemetry": {"metrics": p.get("metrics"), "verification": p.get("verification")},
    }
    for k in ("app_template", "design_brief", "design_overrides", "execution_id"):
        if k in p:
            out[k] = p[k]
    places_wo = [x["title"] for x in contents["places"] if "latitude" not in x]
    if places_wo:
        notes.append(f"{len(places_wo)} lieu(x) sans coordonnées GPS (non publiés sur la carte) : {', '.join(places_wo)}. "
                     "L'adresse reste visible dans la page de présentation.")
    for w in (p.get("verification") or {}).get("warnings") or []:
        notes.append(f"Collecte : {w}")
    return out, notes
