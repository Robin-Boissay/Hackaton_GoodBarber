"""Mesure de la direction artistique sur la page d'accueil rendue.

Au lieu de compter les codes couleur du CSS (bruit des thèmes et plugins), on lit les styles
réellement appliqués aux éléments qui portent la marque : en-tête, boutons, liens, titres.
On fait aussi des captures d'écran (bureau + mobile) pour le rapport et l'analyse visuelle.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from playwright.sync_api import Browser

from src.models.enriched import ColorSample, DesignSample, ImageCandidate
from .browser import Challenged, desktop, dismiss_cookies_patiently, mobile, open_page

ROLE_WEIGHT = {"header": 4.0, "button": 3.0, "heading": 2.0, "link": 1.5, "accent": 1.0}
GENERIC_FONTS = {"inherit", "initial", "sans-serif", "serif", "monospace", "system-ui", "-apple-system",
                 "blinkmacsystemfont", "segoe ui", "arial", "helvetica", "helvetica neue", "roboto",
                 "ui-sans-serif", "apple color emoji", "segoe ui emoji", "noto sans"}

MEASURE_JS = r"""
() => {
  const cs = e => getComputedStyle(e);
  const visible = e => { const r = e.getBoundingClientRect(), s = cs(e);
    return r.width > 4 && r.height > 4 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  const solid = c => c && c !== 'transparent' && !/rgba\(.*,\s*0\)$/.test(c);
  const effBg = e => { while (e) { const c = cs(e).backgroundColor; if (solid(c)) return c; e = e.parentElement; }
                       return 'rgb(255, 255, 255)'; };
  const header = [...document.querySelectorAll('header, [role=banner], #header, .header, #masthead, nav')]
                   .find(visible);
  const h = [...document.querySelectorAll('h1, h2, h3')].find(visible);
  const p = [...document.querySelectorAll('main p, article p, section p, p')].find(e => visible(e) && e.innerText.length > 40);
  const btnSel = 'a.btn, .btn, button, .button, .wp-block-button__link, .elementor-button, a[class*="button"], ' +
                 'a[class*="btn"], input[type=submit], [role=button]';
  const buttons = [...document.querySelectorAll(btnSel)].filter(visible).slice(0, 40).map(b => ({
     bg: cs(b).backgroundColor, color: cs(b).color, border: cs(b).borderTopColor,
     borderw: parseFloat(cs(b).borderTopWidth) || 0, radius: cs(b).borderTopLeftRadius,
     text: (b.innerText || '').trim().slice(0, 30), top: b.getBoundingClientRect().top + scrollY }));
  // Liens stylés en boutons (ex. « Create an app ») : le fond peut être sur l'élément, sur un pseudo-élément
  // ::before / ::after (boutons animés) ou sur un enfant qui le remplit.
  const paint = e => {
    for (const s of [cs(e), getComputedStyle(e, '::before'), getComputedStyle(e, '::after')]) {
      if (solid(s.backgroundColor)) return [s.backgroundColor, s.borderTopLeftRadius];
    }
    const r = e.getBoundingClientRect();
    for (const c of e.querySelectorAll('*')) {
      const cr = c.getBoundingClientRect(), s = cs(c);
      if (solid(s.backgroundColor) && cr.width * cr.height > 0.6 * r.width * r.height) return [s.backgroundColor, s.borderTopLeftRadius];
    }
    return null;
  };
  const filled = [...document.querySelectorAll('a, button, [class*=cta], [class*=btn]')].filter(visible)
                   .filter(e => { const r = e.getBoundingClientRect(); return r.width < 500 && r.height < 120 && r.height > 20; })
                   .map(e => [e, paint(e)]).filter(([, p]) => p).slice(0, 40)
                   .map(([b, p]) => ({ bg: p[0], color: cs(b).color, border: cs(b).borderTopColor, borderw: 0,
                     radius: p[1], text: (b.innerText || '').trim().slice(0, 30),
                     top: b.getBoundingClientRect().top + scrollY }));
  // Couleurs peintes sur le premier écran (fonds, bordures, icônes SVG) : là où la marque se voit.
  const fold = [];
  for (const e of [...document.querySelectorAll('body *')].slice(0, 2500)) {
    const r = e.getBoundingClientRect();
    if (r.top + scrollY > 900 || r.width < 4 || r.height < 4 || !visible(e)) continue;
    const s = cs(e);
    if (solid(s.backgroundColor)) fold.push(s.backgroundColor);
    if ((parseFloat(s.borderTopWidth) || 0) >= 1 && s.borderTopStyle !== 'none') fold.push(s.borderTopColor);
    if (e instanceof SVGElement) { if (s.fill && s.fill.startsWith('rgb')) fold.push(s.fill);
                                   if (s.stroke && s.stroke.startsWith('rgb')) fold.push(s.stroke); }
    if (fold.length > 400) break;
  }
  const links = [...document.querySelectorAll('main a, article a, section a, p a')].filter(visible)
                   .slice(0, 60).map(a => cs(a).color);
  const accents = [...document.querySelectorAll('section, footer, .hero, [class*=banner], [class*=highlight]')]
                   .filter(visible).slice(0, 40).map(e => cs(e).backgroundColor).filter(solid);
  const ctxOf = e => { const c = e.closest('header, footer, nav, [class*=logo], [id*=logo], [class*=partenaire], ' +
                       '[class*=partner], [class*=sponsor], [class*=footer], [class*=social], [class*=avatar]');
                       return c ? (c.tagName + ' ' + (c.className && c.className.baseVal === undefined ? c.className : '') + ' ' + (c.id || '')).toLowerCase() : ''; };
  const imgs = [...document.images].filter(i => i.naturalWidth > 0).map(i => { const r = i.getBoundingClientRect();
     return { url: i.currentSrc || i.src, w: i.naturalWidth, h: i.naturalHeight, top: r.top + scrollY,
              alt: i.alt || '', ctx: ctxOf(i) + ' ' + (i.className || '').toString().toLowerCase(), shown: r.width * r.height }; });
  const bgs = [...document.querySelectorAll('section, div, header, figure, a')].slice(0, 800).map(e => {
     const b = cs(e).backgroundImage, r = e.getBoundingClientRect();
     const m = b && b.match(/url\(["']?([^"')]+)["']?\)/);
     return (m && r.width > 500 && r.height > 250) ? { url: m[1], w: Math.round(r.width), h: Math.round(r.height),
       top: r.top + scrollY, alt: 'image de fond', ctx: 'hero', shown: r.width * r.height } : null; }).filter(Boolean);
  const hLink = header ? (header.querySelector('a, h1, span') || header) : null;
  return {
    header_bg: header ? effBg(header) : null,
    header_text: hLink ? cs(hLink).color : null,
    header_font_weight: hLink ? cs(hLink).fontWeight : null,
    body_bg: effBg(document.body), text_color: cs(p || document.body).color,
    heading_font: h ? cs(h).fontFamily : null,
    heading_font_weight: h ? cs(h).fontWeight : null,
    heading_color: h ? cs(h).color : null,
    body_font: cs(p || document.body).fontFamily,
    buttons: buttons.concat(filled), links, accents, fold, images: imgs.concat(bgs),
  };
}
"""


def rgb_to_hex(c: str | None) -> str | None:
    if not c:
        return None
    m = re.match(r"rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)(?:[,\s/]+([\d.]+))?", c)
    if not m:
        return c.lower() if c.startswith("#") else None
    if m.group(4) is not None and float(m.group(4)) < 0.5:
        return None
    return "#%02x%02x%02x" % tuple(int(m.group(i)) for i in (1, 2, 3))


def is_neutral(h: str) -> bool:
    """Blancs, noirs et gris : pas des couleurs de marque."""
    r, g, b = (int(h[i:i + 2], 16) for i in (1, 3, 5))
    return max(r, g, b) - min(r, g, b) < 18


def first_font(stack: str | None) -> str | None:
    for f in (stack or "").split(","):
        f = f.strip().strip("'\"")
        if f and f.lower() not in GENERIC_FONTS:
            return f
    return None


def _radius(values: list[str]) -> int | None:
    px = [float(v.replace("px", "")) for v in values if v and v.endswith("px")]
    if not px:
        return None
    px.sort()
    return int(min(px[len(px) // 2], 999))  # médiane ; 999 = « pilule »


# couleurs par défaut des navigateurs (liens sans style, liens visités) : jamais une couleur de marque
UA_DEFAULT_COLORS = {"#0000ee", "#551a8b", "#0000ff", "#ee0000", "#800080", "#0066cc", "#1a0dab", "#660099"}


def _font_weight(raw_w: object) -> int | None:
    if raw_w is None:
        return None
    s = str(raw_w).strip().lower()
    if s == "normal":
        return 400
    if s == "bold":
        return 700
    try:
        w = int(float(s))
        return w if 100 <= w <= 900 else None
    except (TypeError, ValueError):
        return None


def _pick_button_style(buttons: list[dict]) -> tuple[str | None, str | None]:
    counts: dict[tuple[str, str | None], int] = defaultdict(int)
    for b in buttons:
        bg = rgb_to_hex(b.get("bg"))
        if bg and not is_neutral(bg):
            counts[(bg, rgb_to_hex(b.get("color")))] += 1
    if not counts:
        for b in buttons:
            bg = rgb_to_hex(b.get("bg"))
            if bg:
                counts[(bg, rgb_to_hex(b.get("color")))] += 1
    if not counts:
        return None, None
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _pick_link_color(links: list[str]) -> str | None:
    counts: dict[str, int] = defaultdict(int)
    for c in links:
        h = rgb_to_hex(c)
        if h and not is_neutral(h) and h not in UA_DEFAULT_COLORS:
            counts[h] += 1
    return max(counts.items(), key=lambda kv: kv[1])[0] if counts else None


def summarize(raw: dict, url: str) -> DesignSample:
    weights: dict[tuple[str, str], float] = defaultdict(float)

    def add(color: str | None, role: str, w: float = 1.0):
        h = rgb_to_hex(color)
        if h and not is_neutral(h) and h not in UA_DEFAULT_COLORS:
            weights[(h, role)] += ROLE_WEIGHT[role] * w

    add(raw.get("header_bg"), "header", 2)
    add(raw.get("heading_color"), "heading")
    for b in raw.get("buttons", []):
        # un bouton loin sous le premier écran (sondage, widget) dit peu de la marque
        low = 1.0 if (b.get("top") or 0) < 1300 else 0.3
        add(b["bg"], "button", low)
        if b.get("borderw", 0) >= 1:
            add(b["border"], "button", 0.5 * low)
    for c in raw.get("links", []):
        add(c, "link", 0.3)
    for c in raw.get("accents", []):
        add(c, "accent", 0.5)
    for c in raw.get("fold", []):
        add(c, "accent", 0.25)

    # une couleur peut avoir plusieurs rôles : on cumule les poids et on garde le rôle le plus
    # révélateur de la marque (un orange présent sur les boutons ET les liens = couleur de bouton)
    priority = ["header", "button", "heading", "accent", "link"]
    merged: dict[str, ColorSample] = {}
    for (h, role), w in weights.items():
        if h in merged:
            merged[h].weight = round(merged[h].weight + w, 2)
            if priority.index(role) < priority.index(merged[h].role):
                merged[h].role = role
        else:
            merged[h] = ColorSample(hex=h, role=role, weight=round(w, 2))
    filled = [b["radius"] for b in raw.get("buttons", []) if rgb_to_hex(b["bg"])]
    btn_bg, btn_text = _pick_button_style(raw.get("buttons", []))
    return DesignSample(
        url=url, colors=sorted(merged.values(), key=lambda c: -c.weight)[:10],
        header_bg=rgb_to_hex(raw.get("header_bg")),
        header_text=rgb_to_hex(raw.get("header_text")),
        header_font_weight=_font_weight(raw.get("header_font_weight")),
        body_bg=rgb_to_hex(raw.get("body_bg")),
        text_color=rgb_to_hex(raw.get("text_color")),
        link_color=_pick_link_color(raw.get("links", [])),
        heading_font=first_font(raw.get("heading_font")),
        heading_font_weight=_font_weight(raw.get("heading_font_weight")),
        body_font=first_font(raw.get("body_font")),
        button_bg=btn_bg,
        button_text=btn_text,
        button_radius_px=_radius(filled),
    )


HIDE_ADS_JS = r"""
() => { for (const el of document.querySelectorAll(
  'iframe[src*="googlesyndication"], iframe[src*="doubleclick"], iframe[id^="google_ads"], ins.adsbygoogle, ' +
  '[id*="google_ads"], [class*="adsbygoogle"], [id^="div-gpt-ad"], [class*="advert"], [id*="advert"]'))
  el.style.setProperty("display", "none", "important"); }
"""


def measure_site(b: Browser, url: str, out_dir: Path) -> tuple[DesignSample | None, list[ImageCandidate], list[str], str | None]:
    """Mesure la DA de la page d'accueil affichée. Renvoie (design, images vues, logos vus, erreur)."""
    shots = out_dir / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    images: list[ImageCandidate] = []
    logos: list[str] = []
    ctx = desktop(b)
    try:
        page = open_page(ctx, url)
        dismiss_cookies_patiently(page)  # bandeaux qui apparaissent en retard
        raw = page.evaluate(MEASURE_JS)
        design = summarize(raw, page.url)
        page.evaluate(HIDE_ADS_JS)  # publicités tierces : elles ne font pas partie de la DA du client
        page.mouse.move(1, 1)  # pas d'effet de survol sur la capture
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(400)
        page.screenshot(path=str(shots / "site_desktop.png"))
        design.screenshot = "shots/site_desktop.png"
        for im in raw.get("images", []):
            if not im["url"].startswith("http"):
                continue
            if "logo" in (im["ctx"] + " " + im["alt"]).lower() and im["top"] < 400:
                logos.append(im["url"])
            images.append(ImageCandidate(
                url=im["url"], source="hero" if im["ctx"] == "hero" else "site",
                width=im["w"], height=im["h"], alt=im["alt"][:150], context=im["ctx"][:120], top=im["top"]))
        if not logos:  # pas de logo déclaré : le bandeau d'en-tête porte souvent la marque
            # seulement une image réellement affichée (pas une photo cachée d'un carrousel, ex. Corse Matin)
            banner = next((im for im in raw.get("images", []) if im["url"].startswith("http") and im.get("shown", 0) > 0
                           and im["top"] < 300 and im["w"] >= 300 and im["ctx"] != "hero"), None)
            if banner:
                logos.append(banner["url"])
    except Challenged:
        return None, [], [], (f"Bloqué : {url} présente une vérification anti-robot au navigateur. "
                              "Pas de capture ni de DA mesurée ; couleurs reprises du logo et du code du site.")
    except Exception as e:  # noqa: BLE001
        return None, [], [], f"Mesure de la DA impossible sur {url} : {e.__class__.__name__}"
    finally:
        ctx.close()

    mctx = mobile(b)
    try:
        mpage = open_page(mctx, url)
        dismiss_cookies_patiently(mpage)
        mpage.evaluate(HIDE_ADS_JS)
        mpage.evaluate("window.scrollTo(0, 0)")
        mpage.wait_for_timeout(400)
        mpage.screenshot(path=str(shots / "site_mobile.png"))
        design.screenshot_mobile = "shots/site_mobile.png"
    except Exception:  # noqa: BLE001 - la capture mobile est un bonus
        pass
    finally:
        mctx.close()
    return design, images, list(dict.fromkeys(logos)), None
