"""Construit une application GoodBarber professionnelle à partir du JSON collecté.

    python ai_app_builder.py [payload.json] [--plan-only] [--reuse-plan]

Étapes :
  0. Plan de conception par Gemini (design_director.py) -> app_plan.json
  1. Identité : nom, palette, typographie, header, boutons, menu
  2. Structure : rubriques (pages réutilisées/renommées, jamais supprimées), page « À propos »
  3. Contenus : purge des anciens contenus puis publication (collecté vs généré par IA)
  4. Mise en forme des rubriques : gabarits de liste, couleurs, polices, onglets (libellés + icônes)
  5. Accueil : bloc d'introduction + blocs de contenus
  6. Vérification, aperçu et rapport (deployment_report.json + RAPPORT_DEPLOIEMENT.md)
"""
from __future__ import annotations

import argparse
import html
import asyncio
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from design_director import DesignPlan, apply_overrides, build_tokens, choose_app_template, contrast, make_plan, readable_on
from payload_contract import (check_payload, effective_payload, normalize_payload, product_as_article,
                              social_network, video_embed)
from assistant_page import build_files as assistant_files, build_knowledge
from gb_mcp import GBMCP
from titles import tidy_contents
from illustrate import illustrate
from relevance import curate
from image_qa import FULL_WIDTH_TEMPLATES, THUMB_FORMAT, as_png_data_uri, best_cover, direct_image_url, logo_ink, review_images

load_dotenv()

HERE = Path(__file__).resolve().parent
MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "https://mcp.goodbarber.dev/v2/mcp").strip()
AI_LABEL = os.getenv("AI_LABEL", "1") != "0"
ASSISTANT_ENABLED = os.getenv("ASSISTANT_ENABLED", "1") == "1"  # page « Assistant » + bulle du header
ASSISTANT_AI = os.getenv("ASSISTANT_AI", "0") == "1"            # 0 (défaut) = recherche ; 1 = réponses Gemini (clé GEMINI à donner dans le studio)
ASSISTANT_NAME = "Assistant"
HEADER_USE_LOGO = os.getenv("HEADER_USE_LOGO", "1") == "1"  # logo dans le header quand il existe et reste lisible
AI_NOTE = "<p><em>Contenu rédigé avec l'aide de l'IA à partir d'informations publiques.</em></p>"

# clé du payload -> (type de page GoodBarber, type de contenu MCP)
SECTION_TYPES = {
    "articles": ("articles", "article"),
    "events": ("events", "event"),
    "places": ("map", "map"),
    "photos": ("photo_galleries", "photo"),
    "videos": ("videos", "video"),
    "products": ("articles", "article"),  # vitrine e-commerce : une rubrique d'articles « produits »
}
MANAGED_PAGE_TYPES = {"articles", "events", "map", "photo_galleries", "videos", "about_page"}

# Préférences de gabarits ; on garde la première valeur autorisée par le serveur.
LIST_TEMPLATES = {
    "visual": ["Visual Card", "Une Grid Visual", "Grid Visual", "Visual", "Ratio", "Immersive"],
    "editorial": ["Enriched Classic", "Une Story", "Enriched", "Split Enriched", "Visual Card"],
    "compact": ["Split Enriched", "Enriched", "Condensed", "Une Condensed", "Square"],
}
# Rubriques dont tous les contenus n'ont pas d'image : gabarits qui ne réservent pas de grande zone visuelle
# (la miniature latérale disparaît quand l'élément n'a pas d'image).
TEXT_LIST_TEMPLATES = ["Enriched Classic", "Enriched", "Split Enriched", "Condensed", "Une Condensed"]
# Rubrique « lieux » : seul « Split Enriched » affiche la carte (Enriched / Visual = liste seule).
MAP_LIST_TEMPLATES = ["Split Enriched"]
TEXT_ITEM_TEMPLATES = ["ToolBar Down Classic", "ToolBar Up Classic", "Classic"]
TEXT_HOME_TEMPLATES = ["Enriched", "Condensed", "Une Condensed"]
# Contenus envoyés en parallèle (suppression et publication sont indépendantes d'un contenu à l'autre).
# 1 = un par un, comme avant.
CONTENT_CONCURRENCY = max(1, int(os.getenv("CONTENT_CONCURRENCY", "4")))


async def gather_limited(coros: list[Any], limit: int = CONTENT_CONCURRENCY) -> list[Any]:
    """asyncio.gather avec au plus ``limit`` appels en vol ; résultats dans l'ordre des coroutines."""
    sem = asyncio.Semaphore(limit)

    async def one(c: Any) -> Any:
        async with sem:
            return await c
    return await asyncio.gather(*(one(c) for c in coros))


MORE_TAB_LABEL = "Plus"
# Gabarits où titre et textes sont posés SUR l'image (sous un dégradé) : texte clair obligatoire
BRAND_ICONS = re.compile(r"\b(amazon|ebay|paypal|apple|google|facebook|instagram|twitter|android|windows|etsy|shopify)\b", re.I)
OVERLAY_TEMPLATES = {"Slideshow", "Immersive", "Immersive Story", "Immersive Card Banner", "Full Banner"}
HOME_TEMPLATES = {
    "visual": ["Visual Cards", "Immersive Card Banner", "Une Story", "Enriched"],
    "editorial": ["Une Story", "Enriched", "Visual Cards"],
    "compact": ["Enriched", "Condensed", "Une Condensed"],
}


class AppBuilder:
    def __init__(self, gb: GBMCP, plan: DesignPlan, payload: dict[str, Any], layout: dict[str, Any] | None = None):
        self.gb = gb
        self.layout = layout or {}                 # surcharges de mise en page venant du JSON
        self.overlay: set[str] = set()             # cibles dont le texte est posé sur l'image (audit : fond = dégradé)
        self.styled: dict[str, dict[str, Any]] = {}  # cibles dont on a réglé les couleurs (pour l'audit)
        self.contrast_fixes: list[dict[str, Any]] = []
        self.plan = plan
        self.payload = payload
        self.t = build_tokens(plan.palette, plan.menu_style)
        self.title_font = "Montserrat:700"
        self.header_font = "Montserrat:700"
        self.body_font = "Open Sans"
        self.page_ids: dict[str, str] = {}        # clé de rubrique ("articles", "about"…) -> id de page
        self.published: list[dict[str, Any]] = []  # journal des contenus publiés
        self.human: list[str] = []                 # interventions humaines à signaler
        self.steps: list[dict[str, Any]] = []
        self.header_logo: str | None = None          # logo effectivement placé dans le header
        self.about_template: str | None = None       # gabarit retenu pour la page « À propos »
        self.image_qa: dict[str, Any] = payload.get("_image_qa") or {}  # tailles / formes mesurées (image_qa.py)
        for r in (self.image_qa.get("removed") or [])[:10]:
            size = "x".join(map(str, r["size"])) if r.get("size") else "?"
            self.human.append(f"Image écartée (trop petite, {size} px) : « {r.get('title') or ''} » [{r.get('section')}] — "
                              "fournir un visuel d'au moins 480 px de large si elle est importante.")

    # ================================================================== utilitaires
    def _step(self, name: str, t0: float, **info: Any) -> None:
        self.steps.append({"step": name, "seconds": round(time.perf_counter() - t0, 2), **info})

    async def _apply(self, target: dict[str, Any], intent: str, resolver: Callable[[dict[str, Any]], Any],
                     *, skip_dict_current: bool = True) -> int:
        """Lit les adresses d'une cible et applique la valeur que donne ``resolver`` pour chacune."""
        if intent == "colors":
            self.styled[json.dumps(target, sort_keys=True)] = target
        changes = []
        for o in await self.gb.options(target, intent, fresh=True):
            if skip_dict_current and isinstance(o.get("current"), dict):
                continue  # réglage par sous-élément (actions du header…)
            value = resolver(o)
            if value is None or value == o.get("current"):
                continue
            ch: dict[str, Any] = {"intent": intent, "value": value}
            for k in ("role", "item", "detail"):
                if o.get(k):
                    ch[k] = o[k]
            changes.append(ch)
        return await self.gb.change(target, changes)

    def _color_surface(self, o: dict[str, Any]) -> str | None:
        """Couleurs d'une surface de contenu (liste, page d'un élément, bloc d'accueil)."""
        if o.get("detail") != "color":
            return None
        role, item, t = o.get("role"), (o.get("item") or ""), self.t
        if "shadow" in item:
            return None
        if role == "backgrounds":
            return "transparent" if item.startswith(("widget.", "header.")) else t["surface"]
        if role == "borders":
            return "transparent" if item.startswith(("widget.", "header.", "page.")) else t["border"]
        if role == "titles":
            return t["title"] if item == "header" else t["text"]
        if role == "texts":
            return t["text"] if item in ("text", "description") else t["text_muted"]
        if role == "icons":
            return t["text_muted"]
        if role == "buttons":  # boutons pleins : fond accent + texte contrasté ; boutons-icônes : accent lisible
            if item.endswith(".background"):
                return t["accent"]
            if item.endswith(".text"):
                return t["on_accent"]
            return t["accent_text"]
        if role == "active_state" or item in ("link", "view_all"):
            return t["accent_text"]
        if item == "caption":
            return t["text_muted"]
        return None

    def _fonts(self, o: dict[str, Any]) -> str | None:
        if o.get("detail") != "family":
            return None
        if o.get("role") == "titles":
            return self.title_font
        if o.get("role") == "texts":
            return self.body_font
        return None

    @staticmethod
    def _pick(allowed: list[str], prefs: list[str]) -> str | None:
        for p in prefs:
            if p in allowed:
                return p
        return None

    async def _resolve_font(self, family: str, weight: int | None, fallback: str) -> str:
        r = await self.gb.call("myapp_get_app", {"target": {"scope": "app", "part": "typography"},
                                                 "include": ["fonts"], "query": family}, quiet=True)
        fonts = r.data.get("fonts", []) if r.ok and isinstance(r.data, dict) else []
        match = next((f for f in fonts if f.get("family", "").lower() == family.lower()), None)
        if not match:
            print(f"    · police « {family} » indisponible -> {fallback}")
            return fallback
        if weight:
            weights = [int(w) for w in match.get("weights", []) if str(w).isdigit()]
            if weights:
                best = min(weights, key=lambda w: abs(w - weight))
                return f"{match['family']}:{best}"
        return match["family"]

    async def _icon(self, target: dict[str, Any], keyword: str) -> Any:
        r = await self.gb.call("myapp_get_app", {"target": target, "include": ["icons"], "query": keyword}, quiet=True)
        icons = r.data.get("icons", []) if r.ok and isinstance(r.data, dict) else []
        icons = [i for i in icons if not BRAND_ICONS.search(str(i.get("name") or ""))]  # jamais un logo de marque
        kw = keyword.lower()
        icons.sort(key=lambda i: (str(i.get("name") or "").lower() != kw, kw not in str(i.get("name") or "").lower()))
        return {"icon_id": icons[0]["icon_id"]} if icons else None

    def image_mode(self, key: str) -> str:
        """visual : tous les contenus ont une image ; mixed : une partie ; text : aucun."""
        items = (self.payload.get("contents") or {}).get(key) or []
        if key in ("photos", "videos") or not items:  # vidéos : vignette fournie par YouTube / Vimeo
            return "visual"
        with_img = sum(1 for it in items if it.get("image") or it.get("images") or it.get("thumbnail") or any(
            b.get("kind") == "photo" and b.get("image") for b in it.get("blocks", []) or []))
        return "visual" if with_img == len(items) else ("mixed" if with_img else "text")

    def forced(self, key: str, field: str, mode: str = "visual") -> str | None:
        """Gabarit imposé pour une rubrique (JSON ou template d'app), appliqué tel quel comme le prévoit
        le template ; ``mode`` n'est plus utilisé pour l'écarter."""
        return ((self.layout.get("templates") or {}).get(key) or {}).get(field)

    @property
    def modern(self) -> bool:
        return (self.layout.get("ui_preset") or "") == "modern_cards"

    def _modern_style(self, o: dict[str, Any]) -> Any:
        """Cartes flottantes : sans bordure, ombre douce, marges latérales (cartes centrées)."""
        item = o.get("item") or ""
        if item.endswith("border_thickness"):
            return 0
        if item.endswith("shadow.enabled"):
            return True
        if item.endswith("shadow.type"):
            return "Level 1"
        if item.endswith("custom_margins"):
            return True
        if "mobile_margin." in item:
            return 16 if item.endswith(("left", "right")) else 8
        return None

    async def _layout_of(self, target: dict[str, Any]) -> str | None:
        opts = await self.gb.options(target, "layout", fresh=True)
        return next((o.get("current") for o in opts if isinstance(o.get("current"), str)), None)

    async def _overlay_text(self, target: dict[str, Any]) -> int:
        """Gabarit à texte sur image : dégradé sombre depuis le bas + titres/textes/icônes en blanc."""
        lay = await self.gb.options(target, "layout", fresh=True)
        if not lay or lay[0].get("current") not in OVERLAY_TEMPLATES:
            return 0
        self.overlay.add(json.dumps(target, sort_keys=True))
        def light(o: dict[str, Any]) -> Any:
            item, role = o.get("item") or "", o.get("role")
            if item == "image_effect.opacity":
                return None  # régler cette couleur rebascule l'effet en « Opacity » (photo entière assombrie)
            if item.startswith("image_effect"):
                return {"color": "#000000", "opacity": 0.6}.get(o.get("detail"))
            if o.get("detail") != "color" or item.startswith(("header", "view_all", "widget")):
                return None  # le titre du bloc et « Voir tout » restent sur le fond de l'accueil
            if role in ("titles", "texts", "icons") or item in ("title", "author", "info_above", "info_below", "info_extra"):
                return "#FFFFFF"
            return None
        n = await self._apply(target, "colors", light)
        # effet en dernier : dégradé depuis le bas (le haut de la photo reste net, le texte reste lisible)
        return n + await self._apply(target, "style", lambda o: {"image_effect.type": "Gradient",
                                                                 "image_effect.gradient_direction": "From bottom"}.get(o.get("item")))

    async def _header_logo(self, header: dict[str, Any]) -> int:
        """Logo à la place du nom dans le header, s'il existe et reste lisible sur la couleur du header."""
        logo = direct_image_url((self.payload.get("visual_identity") or {}).get("logo_url"))
        bg = self.t["header_bg"]
        reason = None
        if not HEADER_USE_LOGO:
            reason = "désactivé (HEADER_USE_LOGO=0)"
        elif not (isinstance(logo, str) and logo.startswith("https://")):
            reason = "aucun logo collecté (URL https)"
        else:
            info = logo_ink(logo)
            if info is None:
                reason = "logo illisible ou inaccessible"
            elif contrast(info["ink"], info.get("background") or bg) < 2.0:
                reason = f"logo ({info['ink']}) peu visible sur le header ({bg})"
            elif not info["transparent"] and contrast(info["background"], bg) > 1.25:
                reason = f"logo sur fond opaque {info['background']} différent du header {bg} (effet « vignette »)"
        if reason is None:
            n = await self.gb.change(header, [{"intent": "logo", "value": logo}])
            if not n:  # format refusé (WebP…) : conversion en PNG
                png = as_png_data_uri(logo)
                if png:
                    n = await self.gb.change(header, [{"intent": "logo", "value": png}])
            if n:
                n += await self.gb.change(header, [{"intent": "visibility", "item": "title.strategy", "value": "Logo"}])
                self.header_logo = logo
                print("  ✓ logo affiché dans le header")
                return n
            reason = "logo refusé par GoodBarber"
        # pas de logo : nom de l'app (on retire un éventuel logo d'une génération précédente)
        cur = await self.gb.options(header, "logo", fresh=True)
        if cur and cur[0].get("current"):
            await self.gb.change(header, [{"intent": "logo", "value": None}])
        print(f"  · header : nom de l'app ({reason})")
        if "aucun logo" not in reason and "désactivé" not in reason:
            self.human.append(f"Header : nom affiché à la place du logo — {reason}.")
        return 0

    @staticmethod
    def _product_card(o: dict[str, Any]) -> bool | None:
        """Fiche produit : ni date de publication ni avatar d'auteur (sans objet pour un produit)."""
        return False if (o.get("item") or "") in ("info_above", "author") else None

    @staticmethod
    def _hide_thumbnail(o: dict[str, Any]) -> bool | None:
        return False if (o.get("item") or "").endswith("thumbnail") else None

    def _img_stats(self, key: str) -> dict[str, Any]:
        return (self.image_qa.get("sections") or {}).get(key) or {}

    def _fit_template(self, key: str, tpl: str | None, fallback: str, label: str) -> str | None:
        """Gabarit plein écran + images trop petites ou pas assez larges -> gabarit à cartes (pas d'image zoomée)."""
        st = self._img_stats(key)
        if tpl in FULL_WIDTH_TEMPLATES and st and not st.get("full_width_ok"):
            self.human.append(f"{label} : gabarit « {tpl} » remplacé par « {fallback} » — images trop petites ou peu "
                              f"panoramiques (largeur médiane {st.get('median_width')} px, forme dominante "
                              f"{st.get('dominant')}) : elles auraient été agrandies et recadrées.")
            print(f"    · {label} : « {tpl} » -> « {fallback} » (images {st.get('median_width')} px, {st.get('dominant')})")
            return fallback
        return tpl

    def _thumb_format(self, key: str) -> Callable[[dict[str, Any]], Any]:
        """Format de vignette calé sur la forme réelle des images (produits carrés -> Square, photos larges -> 4:3)."""
        fmt = THUMB_FORMAT.get(self._img_stats(key).get("dominant") or "")
        def resolver(o: dict[str, Any]) -> Any:
            if not fmt or not (o.get("item") or "").endswith("thumbnail.format"):
                return None
            allowed = (o.get("allowed") or {}).get("values") or []
            return fmt if not allowed or fmt in allowed else None
        return resolver

    async def _set_layout(self, target: dict[str, Any], prefs: list[str], forced: str | None = None, label: str = "") -> int:
        """Choisit le gabarit : ``forced`` (imposé par le JSON) s'il existe, sinon la 1re préférence autorisée."""
        n = 0
        for o in await self.gb.options(target, "layout", fresh=True):
            allowed = (o.get("allowed") or {}).get("values", [])
            if forced and forced not in allowed:
                self.human.append(f"Gabarit « {forced} » inconnu pour {label or target} ; valeurs possibles : "
                                  f"{', '.join(allowed)}. Choix automatique appliqué.")
                forced = None
            choice = forced or self._pick(allowed, prefs)
            if choice and choice != o.get("current"):
                ch = {"intent": "layout", "value": choice}
                if o.get("item"):
                    ch["item"] = o["item"]
                n += await self.gb.change(target, [ch])
        return n

    # ================================================================== 1. identité
    async def step_identity(self) -> None:
        t0 = time.perf_counter()
        print("\n🎨 [1/6] Identité visuelle")
        p, t = self.plan, self.t
        self.title_font = await self._resolve_font(p.fonts.title, p.fonts.title_weight, "Montserrat:700")
        self.body_font = await self._resolve_font(p.fonts.body, None, "Open Sans")
        self.header_font = (await self._resolve_font(p.fonts.title, p.fonts.header_weight, self.title_font)
                            if p.fonts.header_weight else self.title_font)
        if self.modern and not self.layout.get("menu_type"):
            self.layout["menu_type"] = "floating_tab_bar"

        await self.gb.change({"scope": "app", "part": "app_name"}, [{"intent": "name", "value": p.app_name}])
        if self.layout.get("menu_type"):
            opts = await self.gb.options({"scope": "menu"}, "menu_type", fresh=True)
            allowed = (opts[0].get("allowed") or {}).get("values", []) if opts else []
            if self.layout["menu_type"] in allowed:
                if opts[0].get("current") != self.layout["menu_type"]:
                    await self.gb.change({"scope": "menu"}, [{"intent": "menu_type", "value": self.layout["menu_type"]}])
            else:
                self.human.append(f"Type de menu « {self.layout['menu_type']} » inconnu ; valeurs : {', '.join(allowed)}.")
        if self.layout.get("header_layout"):
            await self._set_layout({"scope": "app", "part": "header"}, [], self.layout["header_layout"], "le header")

        palette_map = {
            "header.title": t["header_fg"], "header.background": t["header_bg"],
            "main.color_1": t["primary"], "main.color_2": t["accent"], "main.color_3": t["text"], "main.color_4": t["text_muted"],
            "basic.color_1": t["text"], "basic.color_2": t["text_muted"], "app.background": t["background"],
            "menu.background": t["menu_bg"], "menu.enabled": t["menu_active"], "menu.disabled": t["menu_inactive"],
            "list.separator": t["border"],
            "buttons.level1_text": t["on_accent"], "buttons.level1_background": t["accent"],
            "buttons.level2_text": t["accent_text"], "buttons.level2_background": "transparent",
            "buttons.level3_text": t["accent_text"], "button.text": t["on_accent"], "button.background": t["accent"],
        }
        n = await self._apply({"scope": "app", "part": "palette"}, "colors",
                              lambda o: palette_map.get(o.get("item")) if o.get("detail") == "color" else None)
        n += await self._apply({"scope": "app", "part": "background"}, "colors",
                               lambda o: {"background": t["background"], "separator": t["border"]}.get(o.get("item"))
                               if o.get("detail") == "color" else None)

        def typo(o: dict[str, Any]) -> str | None:
            if o.get("detail") != "family":
                return None
            return self.title_font if o.get("role") == "titles" else self.body_font
        n += await self._apply({"scope": "app", "part": "typography"}, "fonts", typo)

        header = {"scope": "app", "part": "header"}
        def header_colors(o: dict[str, Any]) -> str | None:
            if o.get("detail") != "color":
                return None
            item = o.get("item") or ""
            if item == "header.background":
                return t["header_bg"]
            if item == "header.border":
                return "transparent"
            if item in ("title", "description", "back_button.icon", "header.button_icon", "menu_button.icon"):
                return t["header_fg"]
            return None
        n += await self._apply(header, "colors", header_colors)
        n += await self.gb.change(header, [{"intent": "texts", "item": "title", "value": p.app_name[:30]}])
        n += await self._apply(header, "fonts", lambda o: (self.header_font if o.get("item") == "title" else self.body_font)
                               if o.get("detail") == "family" and o.get("item") in ("title", "description") else None)
        n += await self._header_logo(header)

        n += await self._apply({"scope": "app", "part": "buttons"}, "style",
                               lambda o: p.button_shape if o.get("item") == "buttons.shape" else None)

        if self.modern:
            radius = int(self.layout["corner_radius"] if self.layout.get("corner_radius") is not None else 16)
            n += await self._apply({"scope": "app", "part": "thumbnails"}, "style",
                                   lambda o: {"thumbnails.shape": "Custom", "thumbnails.corner_radius": radius}.get(o.get("item")))
            n += await self._apply({"scope": "app", "part": "spacing"}, "style", lambda o: {
                "margins.default_enabled": True,  # interrupteur envoyé seul et d'abord (cf. GBMCP.change)
                "inner_spacing": 16, "widgets_margins.mobile.left": 16, "widgets_margins.mobile.right": 16,
                "widgets_margins.mobile.top": 10, "widgets_margins.mobile.bottom": 10}.get(o.get("item")))
            n += await self._apply(header, "style", lambda o: "Centered" if o.get("item") == "title.alignment" else None)
        menu_map = {
            "background": t["menu_bg"], "link_title": t["menu_inactive"], "link_icon": t["menu_inactive"],
            "link_title.selected": t["menu_active"], "link_icon.selected": t["menu_active"],
            "selected_link.background": "transparent", "bar.separator": "transparent",
            "bar.border": t["border"] if p.menu_style == "light" else t["menu_bg"],
            "other_menu.background": t["surface"], "other_menu.link_title": t["text"], "other_menu.link_icon": t["text"],
            "other_menu.separator": t["border"], "other_menu.close_button": t["text"],
        }
        n += await self._apply({"scope": "menu", "part": "menu"}, "colors",
                               lambda o: menu_map.get(o.get("item")) if o.get("detail") == "color" else None)
        n += await self._apply({"scope": "menu", "part": "menu"}, "fonts",
                               lambda o: self.body_font if o.get("detail") == "family" else None)
        print(f"  ✓ {n} réglages — {t['primary']} / accent {t['accent']} sur {t['background']} ; "
              f"polices {self.title_font} + {self.body_font} ; menu {p.menu_style}")
        self._step("identity", t0, settings_changed=n)

    # ================================================================== 2. structure
    async def step_structure(self) -> None:
        t0 = time.perf_counter()
        print("\n🧭 [2/6] Rubriques et navigation")
        state = await self.gb.app_state()
        pages = state.get("pages", [])
        if not pages:  # lecture illisible : ne jamais créer à l'aveugle (risque de doublons)
            raise RuntimeError("État de l'application illisible (myapp_get_app) : arrêt pour éviter des doublons.")
        wanted = [(s.key, SECTION_TYPES[s.key][0], s.title) for s in self.plan.sections]
        wanted.append(("about", "about_page", self.plan.about_title))

        claimed: set[str] = set()
        for key, ptype, title in wanted:
            pool = [pg for pg in pages if pg.get("type") == ptype and pg["id"] not in claimed]
            pool.sort(key=lambda pg: (pg.get("name") != title, not pg.get("in_menu")))
            if pool:
                pg = pool[0]
                claimed.add(pg["id"])
                self.page_ids[key] = pg["id"]
                if pg.get("name") != title:
                    await self.gb.change({"scope": "page", "page": pg["id"]},
                                         [{"intent": "page_settings", "detail": "section.name", "value": title}])
                if not pg.get("published", True):
                    await self.gb.change({"scope": "page", "page": pg["id"]}, [{"intent": "visibility", "value": True}])
                print(f"  ↺ « {title} » ({ptype}) réutilise la page {pg['id']}")
            else:
                r = await self.gb.add({"kind": "page", "type": ptype, "name": title, "where": {"in_menu": True}})
                print(f"  ＋ « {title} » ({ptype}) {'créée' if r.ok else 'NON créée'}")

        # ids des pages créées
        state = await self.gb.app_state()
        for key, ptype, title in wanted:
            if key not in self.page_ids:
                match = [pg for pg in state.get("pages", []) if pg.get("type") == ptype and pg.get("name") == title
                         and pg["id"] not in claimed]
                if match:
                    self.page_ids[key] = match[-1]["id"]
                    claimed.add(match[-1]["id"])

        # pages gérées en trop : masquées et sorties du menu (non destructif, pas de confirmation requise)
        hidden = 0
        for pg in state.get("pages", []):
            if pg.get("type") in MANAGED_PAGE_TYPES and pg["id"] not in claimed:
                target = {"scope": "page", "page": pg["id"]}
                if pg.get("in_menu"):
                    await self.gb.change(target, [{"intent": "order", "value": {"menu": False, "position": 1}}])
                if pg.get("published"):
                    await self.gb.change(target, [{"intent": "visibility", "value": False}])
                hidden += 1
        if hidden:
            self.human.append(f"{hidden} ancienne(s) page(s) masquée(s) et sortie(s) du menu : à supprimer "
                              "depuis le back-office si souhaité (la suppression demande une confirmation humaine).")

        # ordre du menu : rubriques dans l'ordre du plan, « À propos » en dernier
        order = [s.key for s in self.plan.sections] + ["about"]
        for pos, key in enumerate(order, start=1):
            if key in self.page_ids:
                await self.gb.change({"scope": "page", "page": self.page_ids[key]},
                                     [{"intent": "order", "value": {"menu": True, "position": pos}}])
        print(f"  ✓ {len(self.page_ids)} rubriques en place, {hidden} page(s) superflue(s) masquée(s)")
        self._step("structure", t0, pages=self.page_ids, hidden=hidden)

    # ================================================================== 3. contenus
    async def _purge(self) -> int:
        removed = 0
        for ctype in ("article", "event", "map", "photo", "video"):
            for _ in range(10):
                r = await self.gb.call("content_get", {"type": ctype, "per_page": 100}, quiet=True)
                items = r.data.get("items", []) if r.ok and isinstance(r.data, dict) else []
                if not items:
                    break
                results = await gather_limited([
                    self.gb.call("content_remove", {"type": ctype, "target": "item", "content_id": int(it["id"])})
                    for it in items])
                ok = sum(rr.ok for rr in results)
                removed += ok
                if ok == 0:
                    break
        return removed

    async def _categories(self) -> dict[str, int]:
        """id de page -> id de la première catégorie de la section (l'id de section = l'id de page)."""
        cats: dict[str, int] = {}
        for ctype in ("article", "event", "map", "video"):
            r = await self.gb.call("content_get", {"type": "section", "section_type": ctype}, quiet=True)
            for s in (r.data or {}).get("sections", []) if r.ok else []:
                c = [x for x in s.get("categories", []) if x.get("id")]
                if c:
                    cats[str(s["id"])] = int(c[0]["id"])
        return cats

    @staticmethod
    def _blocks(raw: list[dict[str, Any]], ai: bool) -> list[dict[str, Any]]:
        out = []
        for b in raw or []:
            kind = b.get("kind")
            if kind in ("text", "quote") and b.get("text"):
                out.append({"kind": kind, "text": b["text"]})
            elif kind == "photo" and b.get("image"):
                blk = {"kind": "photo", "image": b["image"]}
                for k in ("caption", "alt_text", "is_thumbnail"):
                    if b.get(k) not in (None, ""):
                        blk[k] = b[k]
                out.append(blk)
            elif kind == "embed" and b.get("embed"):
                out.append({"kind": "embed", "embed": b["embed"]})
        photos = [b for b in out if b["kind"] == "photo"]
        if photos and not any(b.get("is_thumbnail") for b in photos):
            photos[0]["is_thumbnail"] = True  # l'image apparaît en miniature dans les listes
        if ai and AI_LABEL:
            out.append({"kind": "text", "text": AI_NOTE})
        return out[:10]

    async def _publish(self, args: dict[str, Any], item: dict[str, Any], section: str) -> dict[str, Any]:
        r = await self.gb.call("content_add", args)
        if not r.ok and r.code == "partially_done" and isinstance(r.data, dict):
            resume = (r.data.get("resume") or {}).get("arguments") or {}
            if resume:
                resume["blocks"] = [b for b in resume.get("blocks", []) if b.get("kind") != "photo"] or None
                if resume["blocks"] is None:
                    resume.pop("blocks")
                r = await self.gb.call("content_add", resume)
        print(f"    {'✓' if r.ok else '✗'} [{section}] {args.get('title') or item.get('title', '')[:60]}")
        has_image = any(isinstance(b, dict) and b.get("kind") == "photo" for b in (args.get("blocks") or [])) \
            or bool(args.get("player_embed"))  # vidéo : vignette fournie par l'hébergeur
        return {"section": section, "type": args.get("type"), "title": args.get("title") or item.get("title"),
                "image": has_image,
                "provenance": item.get("provenance", "collected"), "source": item.get("source_url"),
                "ok": r.ok, "error": None if r.ok else r.message}

    async def step_contents(self) -> None:
        t0 = time.perf_counter()
        print("\n📦 [3/6] Contenus")
        removed = await self._purge()
        print(f"  ✓ {removed} ancien(s) contenu(s) supprimé(s)")
        cats = await self._categories()
        contents = self.payload.get("contents", {}) or {}
        author = self.plan.app_name

        for sec in self.plan.sections:
            pid = self.page_ids.get(sec.key)
            items = contents.get(sec.key) or []
            if not pid or not items:
                continue
            ptype, ctype = SECTION_TYPES[sec.key]
            if ctype == "photo":
                # titre vide : GoodBarber afficherait « img_8 (mcms) » → nom de l'app
                photos = [{"image": p["image"], "title": (p.get("title") or self.plan.app_name)[:250], "description": p.get("description", "")}
                          for p in items if p.get("image")]
                for i in range(0, len(photos), 10):
                    chunk = photos[i:i + 10]
                    r = await self.gb.call("content_add", {"type": "photo", "section_id": int(pid), "photos": chunk})
                    for p, src in zip(chunk, items[i:i + 10]):
                        self.published.append({"section": sec.title, "type": "photo", "title": p["title"], "image": True,
                                               "provenance": src.get("provenance", "collected"), "source": src.get("source_url"),
                                               "ok": r.ok, "error": None if r.ok else r.message})
                    print(f"    {'✓' if r.ok else '✗'} [{sec.title}] {len(chunk)} photo(s)")
                continue
            cat = cats.get(str(pid))
            if not cat:
                self.human.append(f"Rubrique « {sec.title} » : catégorie introuvable, contenus non publiés.")
                continue
            jobs = []
            for it in items:
                if sec.key == "products":
                    it = product_as_article(it)
                title = (it.get("title") or "").strip()
                if not title:
                    continue
                ai = it.get("provenance") == "ai_generated"
                args: dict[str, Any] = {"type": ctype, "title": title[:250], "category_ids": [cat], "status": "published"}
                if it.get("summary"):
                    args["summary"] = it["summary"]
                blocks = self._blocks(it.get("blocks", []), ai)
                if blocks:
                    args["blocks"] = blocks
                if ctype == "article":
                    args["author"] = author
                    if it.get("date"):
                        args["date"] = it["date"]
                elif ctype == "event":
                    if not (it.get("starts_at") and it.get("ends_at")):
                        continue
                    args.update({k: it[k] for k in ("starts_at", "ends_at", "all_day", "address", "tickets_url", "event_url") if it.get(k) is not None})
                elif ctype == "video":
                    embed = video_embed(it)
                    if not embed:
                        self.human.append(f"Vidéo « {title} » : lien non reconnu (YouTube / Vimeo attendu), non publiée.")
                        continue
                    args.pop("blocks", None)
                    args.update({"player_embed": embed, "author": author})
                    if it.get("date"):
                        args["date"] = it["date"]
                elif ctype == "map":
                    if not isinstance(it.get("latitude"), (int, float)) or not isinstance(it.get("longitude"), (int, float)):
                        self.human.append(f"Lieu « {title} » sans coordonnées : non publié (le MCP interdit d'inventer des coordonnées).")
                        continue
                    args.update({k: it[k] for k in ("address", "latitude", "longitude", "phone", "email", "website") if it.get(k)})
                    args["pin_color"] = self.t["accent"]
                jobs.append(self._publish(args, it, sec.title))
            self.published.extend(await gather_limited(jobs))  # journal dans l'ordre du JSON

        await self._about_page()
        if contents.get("products"):
            self.human.append("Vitrine e-commerce : les produits renvoient vers le site du marchand (« Acheter en ligne »). "
                              "Panier et paiement intégrés à l'app : il faut une app GoodBarber eCommerce.")
        ok = sum(1 for p in self.published if p["ok"])
        print(f"  ✓ {ok}/{len(self.published)} contenus publiés")
        self._step("contents", t0, removed=removed, published=ok, failed=len(self.published) - ok)

    def _social_html(self) -> str:
        """Bloc « Suivez-nous » : un lien par réseau, avec l'audience quand la collecte l'a relevée."""
        raw = (self.payload.get("identity") or {}).get("social_links") or (self.payload.get("social_and_links") or {}).get("socials") or []
        if isinstance(raw, dict):  # ancien format {"instagram": "https://…"}
            raw = [{"name": social_network(u) or str(k).capitalize(), "url": u} for k, u in raw.items() if u]
        rows = []
        for s in raw:
            url = s.get("url") if isinstance(s, dict) else None
            if not (isinstance(url, str) and url.startswith("http")):
                continue
            name = s.get("name") or social_network(url) or "Lien"
            label = str(s.get("label") or "")
            extra = label.split(":", 1)[1].strip() if ":" in label else ""
            rows.append(f'<li><a href="{html.escape(url)}"><strong>{html.escape(name)}</strong></a>'
                        + (f" · {html.escape(extra)}" if extra else "") + "</li>")
        return "<h3>Suivez-nous</h3><ul>" + "".join(rows) + "</ul>" if rows else ""

    async def _about_page(self) -> None:
        pid = self.page_ids.get("about")
        if not pid:
            return
        r = await self.gb.call("content_get", {"type": "page", "content_id": int(pid), "with_blocks": True}, quiet=True)
        if r.ok and isinstance(r.data, dict):
            raw = r.data.get("blocks")
            blocks = raw.get("items", []) if isinstance(raw, dict) else raw if isinstance(raw, list) else []
            for b in blocks:
                bid = (b.get("block_id") or b.get("id")) if isinstance(b, dict) else None
                if bid:
                    await self.gb.call("content_remove", {"type": "page", "target": "block", "content_id": int(pid), "block_id": int(bid)}, quiet=True)
        blocks: list[dict[str, Any]] = []
        logo = (self.payload.get("visual_identity") or {}).get("logo_url")
        # Gabarit à bannière : la 1re photo de la page devient la bannière -> une vraie photo large et nette,
        # jamais le logo (petit, il serait agrandi et recadré). Sans photo adaptée : gabarit Classic.
        tpl = ((self.layout.get("templates") or {}).get("about") or {}).get("page_template")
        cover = best_cover(self.payload) if tpl in ("Banner", "Full Banner") else None
        if tpl in ("Banner", "Full Banner") and not cover:
            self.human.append(f"Page « {self.plan.about_title} » : gabarit « {tpl} » remplacé par « Classic » — "
                              "aucune photo assez large et nette pour la bannière (le logo aurait été agrandi).")
            print(f"    · « {self.plan.about_title} » : pas de photo de bannière adaptée -> gabarit Classic")
            tpl = "Classic"
        self.about_template = tpl
        if cover:
            blocks.append({"kind": "photo", "image": cover, "alt_text": self.plan.app_name})
        if self.plan.tagline:
            blocks.append({"kind": "quote", "text": self.plan.tagline})
        if not self.header_logo and isinstance(logo, str) and logo.startswith(("https://", "data:")) and tpl not in ("Banner", "Full Banner"):
            blocks.append({"kind": "photo", "image": logo, "alt_text": f"Logo {self.plan.app_name}"})
        blocks.append({"kind": "text", "text": self.plan.about_html + (AI_NOTE if AI_LABEL else "")})
        if self.plan.practical_info_html.strip():
            blocks.append({"kind": "text", "text": "<h3>Infos pratiques</h3>" + self.plan.practical_info_html})
        social = self._social_html()
        if social:
            blocks.append({"kind": "text", "text": social})
        r = await self.gb.call("content_add", {"type": "page", "content_id": int(pid), "blocks": blocks})
        if not r.ok and any(b["kind"] == "photo" for b in blocks):  # image refusée (URL expirée…) : on réessaie sans
            r = await self.gb.call("content_add", {"type": "page", "content_id": int(pid),
                                                   "blocks": [b for b in blocks if b["kind"] != "photo"]})
        self.published.append({"section": self.plan.about_title, "type": "page", "title": self.plan.about_title,
                               "provenance": "ai_generated (à partir des données collectées)", "source": "gemini",
                               "ok": r.ok, "error": None if r.ok else r.message})
        print(f"    {'✓' if r.ok else '✗'} [{self.plan.about_title}] présentation + infos pratiques")

    # ================================================================== 4. mise en forme des rubriques
    async def step_style_sections(self) -> None:
        t0 = time.perf_counter()
        print("\n🖌️ [4/6] Mise en forme des rubriques et des onglets")
        async def style_one(sec: Any) -> int:
            n = 0
            pid = self.page_ids.get(sec.key)
            if not pid:
                return 0
            mode = self.image_mode(sec.key)
            lst = {"scope": "page", "page": pid, "part": "list"}
            forced = {f: self.forced(sec.key, f, mode) for f in ("list_template", "item_template")}
            if sec.key == "places":  # la carte doit toujours être visible, quel que soit le style demandé
                prefs = MAP_LIST_TEMPLATES
            else:
                prefs = LIST_TEMPLATES[sec.list_style] if mode == "visual" else TEXT_LIST_TEMPLATES
            list_tpl = self._fit_template(sec.key, forced.get("list_template"), "Visual Card" if sec.key != "products" else "Grid Visual",
                                          f"Liste « {sec.title} »")
            n += await self._set_layout(lst, prefs, list_tpl, f"la liste « {sec.title} »")
            if mode != "text" and sec.key not in ("places", "videos"):
                n += await self._apply(lst, "style", self._thumb_format(sec.key))
            if sec.key == "places":  # ouvrir sur la carte (pas sur la liste)
                n += await self._apply(lst, "style", lambda o: False if o.get("item") == "level_2.list.first" else None)
            if mode == "text":  # aucune image : on masque l'emplacement de miniature (sinon carré gris vide)
                n += await self._apply(lst, "visibility", self._hide_thumbnail)
            if sec.key == "products":
                n += await self._apply(lst, "visibility", self._product_card)
            if forced.get("item_template") and sec.key != "photos":
                n += await self._set_layout({"scope": "page", "page": pid, "part": "item_page"}, [],
                                            forced["item_template"], f"la page détail « {sec.title} »")
            elif mode != "visual" and sec.key != "photos":
                n += await self._set_layout({"scope": "page", "page": pid, "part": "item_page"}, TEXT_ITEM_TEMPLATES)
                print(f"    · « {sec.title} » : contenus sans image ({mode}) -> gabarits sans grande zone d'image")
            for part in (("list",) if sec.key == "photos" else ("list", "item_page")):
                tgt = {"scope": "page", "page": pid, "part": part}
                n += await self._apply(tgt, "colors", self._color_surface)
                if part == "list":
                    n += await self._overlay_text(tgt)
                n += await self._apply(tgt, "fonts", self._fonts)
                if self.modern:
                    n += await self._apply(tgt, "style", self._modern_style)
            return n

        # une page par rubrique : réglages indépendants, envoyés en parallèle (même limite que les contenus)
        n = sum(await gather_limited([style_one(sec) for sec in self.plan.sections]))

        # page de présentation : fond clair, titre couleur de marque, texte foncé, sans bordure
        if self.page_ids.get("about"):
            ab = {"scope": "page", "page": self.page_ids["about"], "part": "list"}
            t = self.t
            def about_colors(o: dict[str, Any]) -> str | None:
                if o.get("detail") != "color":
                    return None
                item = o.get("item") or ""
                return {"background": t["surface"], "border": "transparent", "title": t["title"], "text": t["text"],
                        "caption": t["text_muted"], "link": t["accent_text"]}.get(item)
            n += await self._apply(ab, "colors", about_colors)
            n += await self._apply(ab, "fonts", self._fonts)
            page_tpl = self.about_template or ((self.layout.get("templates") or {}).get("about") or {}).get("page_template")
            if page_tpl:  # gabarit d'abord : les réglages ci-dessous s'appliquent au gabarit courant
                n += await self._set_layout(ab, [], page_tpl, "la page « À propos »")
                n += await self._apply(ab, "colors", about_colors)
            n += await self._apply(ab, "style", lambda o: {"border.thickness": 0, "title.alignment": "left"}.get(o.get("item")))

        # onglets : libellés courts + icônes cohérentes
        state = await self.gb.app_state()
        by_id = {pg["id"]: pg for pg in state.get("pages", [])}
        tabs = [(s.key, s.title, s.icon) for s in self.plan.sections] + [("about", self.plan.about_title, "info")]
        home = next((pg for pg in state.get("pages", []) if pg.get("type") == "home"), None)
        if home:
            tabs.insert(0, ("__home__", "Accueil", "home"))
        for key, label, icon in tabs:
            pg = home if key == "__home__" else by_id.get(self.page_ids.get(key, ""))
            for mid in (pg or {}).get("menu_items", [])[:1]:
                tgt = {"scope": "menu_item", "item": str(mid)}
                if key == "__home__":  # pour les rubriques, le libellé de l'onglet EST le nom de la page
                    n += await self.gb.change(tgt, [{"intent": "texts", "item": "item.title", "value": label}])
                icon_val = await self._icon(tgt, icon)
                if icon_val:
                    n += await self.gb.change(tgt, [{"intent": "icons", "item": "item", "value": icon_val}])
        n += await self._label_more_tab()
        print(f"  ✓ {n} réglages de rubriques/onglets appliqués")
        self._step("style_sections", t0, settings_changed=n)

    async def _label_more_tab(self) -> int:
        """Onglet « plus » (menu trop long) : GoodBarber lui laisse un libellé technique (« GBPANELAPP_12 »)."""
        zones = ((await self.gb.app_state()).get("menu") or {}).get("zones") or {}
        n = 0
        for it in zones.get("main") or []:
            if it.get("type") == "more_tab":
                tgt = {"scope": "menu_item", "item": str(it["id"])}
                n += await self.gb.change(tgt, [{"intent": "texts", "item": "item.title", "value": MORE_TAB_LABEL}])
        return n

    # ================================================================== 5. accueil
    async def _add_home_block(self, add: dict[str, Any]) -> dict[str, Any] | None:
        """Ajoute un bloc d'accueil et renvoie sa cible par id (GoodBarber ignore le nom donné)."""
        before = {b["id"] for b in (await self.gb.app_state()).get("home_blocks", [])}
        r = await self.gb.add({"kind": "home_block", **add})
        if not r.ok:
            return None
        new = [b for b in (await self.gb.app_state()).get("home_blocks", []) if b["id"] not in before]
        return {"scope": "home_block", "item": str(new[-1]["id"]), "part": "block"} if new else None

    async def step_home(self) -> None:
        t0 = time.perf_counter()
        print("\n🏠 [5/6] Page d'accueil")
        state = await self.gb.app_state()
        for b in state.get("home_blocks", []):
            r = await self.gb.remove({"scope": "home_block", "item": str(b["id"])})
            if r.ok and isinstance(r.data, dict) and r.data.get("pending"):
                self.human.append(f"Suppression du bloc d'accueil « {b.get('name')} » à confirmer dans le back-office.")
        t, p = self.t, self.plan

        intro = await self._add_home_block({"type": "about", "name": "Introduction"})
        if intro is None:
            self.human.append("Bloc d'introduction de l'accueil non créé.")
            intro = {"scope": "home_block", "item": "Texte", "part": "block"}
        await self.gb.change(intro, [
            {"intent": "texts", "item": "title", "value": p.home_intro_title},
            {"intent": "texts", "item": "description", "value": p.home_intro_text},
            {"intent": "style", "item": "content.alignment", "role": "alignment", "value": "left"},
            {"intent": "style", "item": "widget.border_thickness", "role": "element_style", "value": 0},
        ])
        def intro_colors(o: dict[str, Any]) -> str | None:
            if o.get("detail") != "color":
                return None
            item = o.get("item") or ""
            if item == "widget.background":
                return t["primary"]
            if o.get("role") == "borders":
                return "transparent"
            if item in ("title", "description") or o.get("role") in ("titles", "texts"):
                return t["on_primary"]
            if "button" in item:
                return t["on_accent"] if item.endswith(".text") else t["accent"]
            return None
        await self._apply(intro, "colors", intro_colors)
        await self._apply(intro, "fonts", self._fonts)
        if self.modern:
            await self._apply(intro, "style", lambda o: "center" if o.get("item") == "content.alignment" else self._modern_style(o))
        # le bloc « about » n'accepte pas de lien : on masque son bouton d'action
        await self.gb.change(intro, [{"intent": "visibility", "item": "button", "value": False}])

        added = 1
        home_order = self.layout.get("home_order")
        if home_order:  # le template d'app fixe les blocs de l'accueil et leur ordre
            by_key = {s.key: s for s in p.sections}
            home_secs = [by_key[k] for k in home_order if k in by_key]
        else:
            home_secs = [s for s in p.sections if s.show_on_home]
        for sec in home_secs:
            pid = self.page_ids.get(sec.key)
            if not (pid and (self.payload.get("contents") or {}).get(sec.key)):
                continue
            blk = await self._add_home_block({"type": "content", "name": sec.home_title, "source": pid})
            if blk is None:
                continue
            added += 1
            mode = self.image_mode(sec.key)
            prefs = HOME_TEMPLATES[sec.list_style] if mode == "visual" else TEXT_HOME_TEMPLATES
            if sec.key == "places":
                prefs = ["MapView", *prefs]  # une vraie carte plutôt qu'une liste de lieux
            home_forced = self._fit_template(sec.key, self.forced(sec.key, "home_template", mode),
                                             "Visual Cards", f"Accueil « {sec.home_title} »")
            await self._set_layout(blk, prefs, home_forced, f"le bloc d'accueil « {sec.home_title} »")
            if mode != "text" and sec.key not in ("places", "videos"):
                await self._apply(blk, "style", self._thumb_format(sec.key))
            if mode == "text":
                await self._apply(blk, "visibility", self._hide_thumbnail)
            if sec.key == "products":
                await self._apply(blk, "visibility", self._product_card)
            await self.gb.change(blk, [{"intent": "texts", "item": "header.title", "value": sec.home_title}])
            home_tpl = await self._layout_of(blk)
            count = "6" if sec.key == "photos" else ("5" if home_tpl == "Slideshow" else "3")
            await self._apply(blk, "page_settings", lambda o: count if o.get("detail") == "items.count" else
                              ("Writing date" if o.get("detail") == "items.sort" and sec.key == "articles" else None))
            await self._apply(blk, "colors", self._color_surface)
            await self._overlay_text(blk)
            await self._apply(blk, "fonts", self._fonts)
            if self.modern:
                await self._apply(blk, "style", self._modern_style)
            print(f"  ✓ bloc « {sec.home_title} »" + (f" ({home_tpl})" if home_tpl else ""))
        print(f"  ✓ {added} bloc(s) d'accueil composé(s)")
        self._step("home", t0, blocks=added)

    # ================================================================== assistant (questions-réponses)
    async def _read_studio_file(self, sid: str, path: str) -> str | None:
        """Relit un fichier de la session studio. Réponse : « N<tab>texte » par ligne, coupée au-delà de ~20 000
        caractères (« [cut: …] ») : on lit par petites plages, réduites tant que la réponse est coupée."""
        lines: list[str] = []
        total, span = None, 40
        while total is None or len(lines) < total:
            start = len(lines) + 1
            g = await self.gb.call("studio_get", {"session_id": sid, "what": "file", "path": path,
                                                  "start_line": start, "end_line": start + span - 1}, quiet=True)
            if not g.ok:
                return None
            if "[cut:" in g.text:
                if span == 1:
                    return None  # ligne trop longue pour être relue en entier
                span = max(1, span // 2)
                continue
            m = re.search(r"lines \d+-\d+ of (\d+)", g.text)
            got = [t for n, t in re.findall(r"^ *(\d+)\t(.*)$", g.text, re.M) if int(n) >= start]
            if not m or not got:
                return "\n".join(lines) if lines else None
            total = int(m.group(1))
            lines += got
        return "\n".join(lines)

    async def _replace_big_file(self, sid: str, path: str, content: str):
        """Remplace un gros fichier que le studio refuse de réécrire d'un bloc : premier morceau -> nouveau contenu
        + marqueur unique, puis « marqueur + morceau suivant » -> marqueur (toujours unique), puis retrait du marqueur."""
        old = await self._read_studio_file(sid, path)
        if not old:
            return await self.gb.call("studio_edit_file", {"session_id": sid, "path": path, "content": content}, quiet=True)
        chunks, cur = [], ""
        for ln in old.split("\n"):
            if cur and len(cur) + len(ln) > 6000:
                chunks.append(cur); cur = ""
            cur += ln + "\n"
        chunks.append(cur.rstrip("\n"))
        mark = "/*__gb_replace__*/"
        edit = lambda o, n: self.gb.call("studio_edit_file", {"session_id": sid, "path": path,  # noqa: E731
                                                              "old_text": o, "new_text": n}, quiet=True)
        w = await edit(chunks[0], content + mark)
        for ch in chunks[1:]:
            if not w.ok:
                return w
            w = await edit(mark + ch, mark)
        return await edit(mark, "") if w.ok else w

    async def _write_assistant(self, pid: str, files: dict[str, str]) -> tuple[bool, str]:
        """Écrit les 4 fichiers de la page dans le studio et enregistre. Ferme toujours la session."""
        r = await self.gb.call("studio_open_page", {"page_id": pid})
        sid = (r.data or {}).get("session_id") if r.ok and isinstance(r.data, dict) else None
        if not sid:
            return False, r.message
        saved = False
        try:
            for path in ("index.html", "style.css", "app.js", "manifest.json"):
                w = await self.gb.call("studio_edit_file", {"session_id": sid, "path": path, "content": files[path]}, quiet=True)
                if not w.ok and "studio_edit_file" in w.message:  # gros fichier existant : réécriture entière refusée
                    w = await self._replace_big_file(sid, path, files[path])
                if not w.ok:
                    return False, f"{path} : {w.message}"
            sv = await self.gb.call("studio_save", {"session_id": sid, "not_done": "",
                                                    "summary": f"Assistant qui répond aux questions sur {self.plan.app_name} "
                                                               "à partir des données de l'app."})
            if sv.code == "save_pending":  # l'enregistrement continue : on redemande son issue
                for _ in range(6):
                    await asyncio.sleep(10)
                    sv = await self.gb.call("studio_save", {"session_id": sid, "not_done": "", "summary": "Assistant"}, quiet=True)
                    if sv.code != "save_pending":
                        break
            saved = sv.ok
            return sv.ok, sv.text if sv.ok else sv.message
        finally:
            if not saved:
                await self.gb.call("studio_close", {"session_id": sid}, quiet=True)

    async def step_assistant(self) -> None:
        """Page « Assistant » (Custom code) + bulle de conversation du header qui l'ouvre."""
        if not ASSISTANT_ENABLED:
            return
        t0 = time.perf_counter()
        print("\n💬 Assistant (questions-réponses sur les données de l'app)")
        find = lambda st: next((pg for pg in st.get("pages", []) if pg.get("type") == "custom_code"  # noqa: E731
                                and pg.get("name") == ASSISTANT_NAME), None)
        page = find(await self.gb.app_state())
        if page is not None:
            # page d'un envoi précédent : la recréer vide est plus rapide que réécrire son gros app.js par morceaux
            # (le studio refuse de réécrire d'un bloc un fichier de plus de ~18 000 caractères)
            r = await self.gb.remove({"scope": "page", "page": str(page["id"])}, with_children=True)
            if r.ok and find(await self.gb.app_state()) is None:
                page = None
        if page is None:
            r = await self.gb.add({"kind": "page", "type": "custom_code", "name": ASSISTANT_NAME, "where": {"in_menu": False}})
            page = find(await self.gb.app_state()) if r.ok else None
        if page is None:
            self.human.append("Assistant : la page « Custom code » n'a pas pu être créée.")
            return
        pid = str(page["id"])
        kb = build_knowledge(self.payload, self.plan.app_name, self.plan.about_html, self.plan.practical_info_html)
        mode = "IA (Gemini)" if ASSISTANT_AI else "recherche"
        ok, info = await self._write_assistant(pid, assistant_files(kb, self.t, self.title_font, self.body_font, use_ai=ASSISTANT_AI))
        if not ok and "page_busy" in info:  # page ouverte ailleurs (studio du back-office, autre session)
            self.human.append("Assistant : page « Assistant » ouverte dans une autre session du studio (back-office ou "
                              "session interrompue) ; fermez-la ou attendez 30 min, puis relancez le déploiement.")
            print("  ⚠ page « Assistant » occupée par une autre session du studio : non mise à jour")
            return
        if not ok and ASSISTANT_AI:
            # le plus souvent : la clé Gemini n'est pas encore enregistrée dans le back-office -> mode recherche
            self.human.append("Assistant : mode recherche (sans IA) — GoodBarber n'a pas encore la clé Gemini, et seule une "
                              "personne peut la donner. Dans le back-office, ouvrez la page « Assistant » dans le studio et "
                              "demandez : « Active les réponses IA avec Gemini (clé GEMINI, generativelanguage.googleapis.com, "
                              "en-tête x-goog-api-key) » ; le studio demande alors la clé. Relancez ensuite le déploiement : "
                              "l'assistant passera en mode IA.")
            mode = "recherche (sans IA)"
            ok, info = await self._write_assistant(pid, assistant_files(kb, self.t, self.title_font, self.body_font, use_ai=False))
        if not ok:
            self.human.append(f"Assistant : page non enregistrée — {info[:400]}")
            print(f"  ✗ page « {ASSISTANT_NAME} » non enregistrée : {info[:200]}")
            return
        print(f"  ✓ page « {ASSISTANT_NAME} » : {len(kb['docs'])} fiches de connaissance, mode {mode}")

        # bulle du header : la 1re action du header ouvre l'assistant (créée si l'app n'en a pas)
        header = {"scope": "app", "part": "header"}
        def action_ids(opts: list[dict[str, Any]]) -> list[str]:
            cur = next((o.get("current") for o in opts if o.get("item") == "action"), None)
            return list(cur) if isinstance(cur, dict) else []
        ids = action_ids(await self.gb.options(header, "link", fresh=True))
        if not ids:
            await self.gb.add({"kind": "header_action", "source": pid})
            ids = action_ids(await self.gb.options(header, "link", fresh=True))
        if not ids:
            self.human.append("Assistant : bouton du header non créé ; ajoutez une action « Assistant » au header dans le back-office.")
        else:
            tgt = {**header, "element": f"action:{ids[0]}"}
            n = await self.gb.change(tgt, [{"intent": "link", "item": "action", "value": {"page": pid}}])
            await self.gb.change(tgt, [{"intent": "texts", "item": "action.title", "value": "Assistant"}])
            icon = await self._icon(tgt, "chat")
            if icon:
                await self.gb.change(tgt, [{"intent": "link", "item": "action.icon", "value": icon}])
            print(f"  {'✓' if n else '⚠'} bulle du header -> « {ASSISTANT_NAME} »")
        self.published.append({"section": ASSISTANT_NAME, "type": "custom_code", "title": ASSISTANT_NAME,
                               "provenance": "généré à partir des données collectées", "source": f"{len(kb['docs'])} fiches",
                               "ok": ok, "error": None if ok else info})
        self._step("assistant", t0, docs=len(kb["docs"]), mode=mode)

    # ================================================================== contrôle qualité des contrastes
    _BG_FALLBACKS = ("cell.background", "level_2.cell.background", "page.background", "background",
                     "widget.background", "toolbar.background", "header.background")

    async def audit_contrast(self) -> int:
        """Relit chaque cible stylée, associe chaque texte/icône à son fond réel et corrige si illisible.

        Règle d'association : « X.text » / « X.icon » -> « X.background » ; sinon le fond de carte/page de la
        cible ; un fond transparent renvoie au fond de l'app. Seuils : 4.5:1 (texte), 3:1 (boutons, icônes).
        """
        fixed = 0
        app_bg = self.t["background"]
        for target in list(self.styled.values()):
            opts = await self.gb.options(target, "colors", fresh=True)
            cur = {o.get("item"): o.get("current") for o in opts if o.get("detail") == "color" and o.get("item")}
            def solid(v: Any) -> str | None:
                return v.upper() if isinstance(v, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", v) else None
            is_overlay = json.dumps(target, sort_keys=True) in self.overlay
            def background_for(item: str) -> str:
                if is_overlay and not item.startswith(("header", "view_all", "widget")):
                    return solid(cur.get("image_effect.gradient")) or "#000000"  # texte posé sur l'image assombrie
                base = item.rsplit(".", 1)[0] if "." in item else ""
                for cand in ([f"{base}.background"] if base else []) + [
                        (item.split(".")[0] + "." + b) if item.startswith("level_2.") else b for b in self._BG_FALLBACKS]:
                    if cand in cur and cand != item:
                        bg = solid(cur[cand])
                        if bg:
                            return bg
                        if cur[cand] == "transparent":
                            break
                return app_bg
            changes = []
            for o in opts:
                item, role = o.get("item") or "", o.get("role")
                fg = solid(o.get("current"))
                if o.get("detail") != "color" or not fg or role in ("backgrounds", "borders") or item.endswith(".background") \
                        or "shadow" in item or "separator" in item:
                    continue
                if role not in ("titles", "texts", "icons", "buttons", "active_state") and item not in ("link", "caption", "view_all"):
                    continue
                bg = background_for(item)
                need = 3.0 if role in ("buttons", "icons", "active_state") else 4.5
                ratio = contrast(fg, bg)
                if ratio < need:
                    new = readable_on(bg, fg, need)
                    ch = {"intent": "colors", "detail": "color", "value": new, "item": item}
                    if role:
                        ch["role"] = role
                    changes.append(ch)
                    self.contrast_fixes.append({"target": target, "item": item, "before": fg, "background": bg,
                                                "ratio_before": round(ratio, 2), "after": new})
            if changes:
                fixed += await self.gb.change(target, changes)
        return fixed

    # ================================================================== 6. vérification + rapport
    async def step_verify(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        print("\n🔎 [6/6] Vérification")
        fixed = await self.audit_contrast()
        print(f"  {'✓ aucun' if not fixed else f'⚠ {fixed}'} problème de contraste {'détecté' if not fixed else 'corrigé automatiquement'} "
              f"({len(self.styled)} écrans contrôlés)")
        state = await self.gb.app_state()
        by_id = {pg["id"]: pg for pg in state.get("pages", [])}
        checks = []
        cats = await self._categories()
        for key, pid in self.page_ids.items():
            pg = by_id.get(pid, {})
            count = None
            ctype = SECTION_TYPES.get(key, (None, None))[1]
            if ctype == "photo":
                r = await self.gb.call("content_get", {"type": "photo", "section_id": int(pid), "per_page": 100}, quiet=True)
                count = len((r.data or {}).get("items", [])) if r.ok else None
            elif ctype and cats.get(pid):
                r = await self.gb.call("content_get", {"type": ctype, "category_ids": [cats[pid]], "per_page": 100}, quiet=True)
                count = len((r.data or {}).get("items", [])) if r.ok else None
            checks.append({"section": key, "page": pg.get("name"), "id": pid, "published": pg.get("published"),
                           "in_menu": pg.get("in_menu"), "items": count, "layouts": pg.get("layouts") or {}})
            print(f"  {'✓' if pg.get('published') and pg.get('in_menu') else '⚠'} {pg.get('name')} — "
                  f"{'menu' if pg.get('in_menu') else 'hors menu'}, {count if count is not None else '-'} élément(s)")

        r = await self.gb.call("myapp_get_preview", {"device": "phone"}, quiet=True)
        urls = (re.findall(r"https://[^\s\"'<>)\\]*/preview/[^\s\"'<>)\\]+", r.text or "")
                or re.findall(r"https://[^\s\"'<>)\\]+", r.text or ""))
        preview = urls[0] if urls else None
        print(f"  📱 Aperçu : {preview or r.text[:200]}")
        self.human.insert(0, "Cliquer sur « Publier » dans le back-office GoodBarber : les changements de design restent "
                             "en brouillon (visibles dans l'aperçu) tant qu'ils ne sont pas publiés ; les contenus sont déjà en ligne.")
        self._step("verify", t0)
        # pages restées dans le menu sans être les nôtres (reste de la boutique de démonstration…)
        ours = set(self.page_ids.values()) | {pg["id"] for pg in state.get("pages", []) if pg.get("type") == "home"}
        zones = (state.get("menu") or {}).get("zones") or {}
        foreign = [it.get("label") for z in zones.values() for it in z or []
                   if it.get("type") == "link" and it.get("page") and it.get("page") not in ours]
        return {"checks": checks, "preview_url": preview, "home_blocks": [b.get("name") for b in state.get("home_blocks", [])],
                "foreign_in_menu": foreign}


# ====================================================================== rapport
def write_reports(payload_path: str, payload: dict[str, Any], plan: DesignPlan, usage: dict[str, Any],
                  b: AppBuilder | None, verify: dict[str, Any], elapsed: float) -> None:
    t = build_tokens(plan.palette, plan.menu_style)
    tele = payload.get("telemetry", {}) or {}
    collector_cost = float((tele.get("llm_usage") or {}).get("estimated_cost_usd") or 0)
    report = {
        "status": "completed",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "payload": payload_path,
        "app": {"name": plan.app_name, "preview_url": verify.get("preview_url"), "pages": b.page_ids if b else {}},
        "design_plan": plan.model_dump(),
        "design_tokens": t,
        "contrast_ratios": {k: round(contrast(t[k], t["surface"]), 2) for k in ("text", "text_muted", "title", "accent_text")}
        | {"header": round(contrast(t["header_fg"], t["header_bg"]), 2), "menu_active": round(contrast(t["menu_active"], t["menu_bg"]), 2)},
        "llm_usage_design": usage,
        "published_contents": b.published if b else [],
        "contrast_fixes": b.contrast_fixes if b else [],
        "collected_style": payload.get("_collected_style"),
        "layout_overrides": b.layout if b else {},
        "verification": verify,
        "steps": b.steps if b else [],
        "human_interventions": b.human if b else [],
        "mcp": {"tool_calls": len(b.gb.trace) if b else 0, "refusals": b.gb.refusals if b else []},
        "duration_seconds": elapsed,
        "cost_estimate_usd": {"design_llm": usage.get("estimated_cost_usd", 0), "collection_llm": collector_cost,
                              "total": round(usage.get("estimated_cost_usd", 0) + collector_cost, 5)},
    }
    (HERE / "deployment_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    if b:
        (HERE / "ai_deployment_trace.json").write_text(json.dumps(
            {"status": "completed", "payload": payload_path, "duration_seconds": elapsed,
             "total_tool_calls": len(b.gb.trace), "trace": b.gb.trace}, indent=2, ensure_ascii=False), encoding="utf-8")

    pub = report["published_contents"]
    n_ai = sum(1 for x in pub if str(x["provenance"]).startswith("ai"))
    lines = [
        f"# Rapport de déploiement — {plan.app_name}",
        f"*{report['generated_at']} · payload `{payload_path}` · durée {elapsed}s · {report['mcp']['tool_calls']} appels MCP*",
        "",
        f"**Aperçu mobile :** {verify.get('preview_url') or 'voir myapp_get_preview'}",
        "",
        "## Conception (Gemini · " + f"{usage.get('model')} · mode {usage.get('mode')})",
        f"- **Accroche :** {plan.tagline}",
        f"- **Registre :** {plan.style_register} · **Publics :** {', '.join(plan.audiences)}",
        f"- **Identité :** {plan.rationale_identity}",
        f"- **Structure :** {plan.rationale_structure}",
        f"- **Palette :** primaire `{t['primary']}` · accent `{t['accent']}` · fond `{t['background']}` · texte `{t['text']}`",
        f"- **Contrastes (WCAG) :** " + ", ".join(f"{k} {v}:1" for k, v in report["contrast_ratios"].items()),
        f"- **Polices :** {b.title_font if b else plan.fonts.title} / {b.body_font if b else plan.fonts.body}",
        "",
        "## Rubriques",
        "| Rubrique | Onglet | Gabarit | Accueil | Éléments |",
        "| --- | --- | --- | --- | --- |",
    ]
    counts = {c["section"]: c.get("items") for c in verify.get("checks", [])}
    for s in plan.sections:
        lines.append(f"| {s.title} | {s.menu_label} | {s.list_style} | {'oui' if s.show_on_home else 'non'} | {counts.get(s.key, '-')} |")
    lines += ["", "## Contenus publiés (collecté vs généré)", "| Rubrique | Titre | Provenance | Statut |", "| --- | --- | --- | --- |"]
    for x in pub:
        lines.append(f"| {x['section']} | {str(x['title'])[:70]} | {x['provenance']} | {'✅' if x['ok'] else '❌ ' + str(x['error'])[:60]} |")
    lines += ["", f"Contenus générés/rédigés par IA : **{n_ai}** · collectés : **{len(pub) - n_ai}**. "
              + ("Les contenus IA portent une mention visible dans l'application." if AI_LABEL else ""), "",
              "## Interventions humaines", *[f"- {h}" for h in (b.human if b else [])], "",
              "## Coût et temps",
              f"- Conception Gemini : {usage.get('prompt_tokens')} + {usage.get('completion_tokens')} tokens ≈ {usage.get('estimated_cost_usd', 0)} $",
              f"- Collecte (payload) : ≈ {collector_cost} $ · **Total ≈ {report['cost_estimate_usd']['total']} $**",
              f"- Durée de déploiement : {elapsed}s ({', '.join(f'{s['step']} {s['seconds']}s' for s in report['steps'])})",
              f"- Refus MCP rattrapés/ignorés : {len(report['mcp']['refusals'])} (détail dans deployment_report.json)"]
    (HERE / "RAPPORT_DEPLOIEMENT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ====================================================================== main
async def list_styles() -> None:
    """Affiche les valeurs utilisables dans design_overrides, lues en direct dans l'application."""
    npx = "npx.cmd" if os.name == "nt" else "npx"
    async with Client(stdio_client(StdioServerParameters(command=npx, args=["-y", "mcp-remote", MCP_SERVER_URL]))) as client:
        gb = GBMCP(client)
        def values(opts: list[dict[str, Any]]) -> list[str]:
            return (opts[0].get("allowed") or {}).get("values", []) if opts else []
        print("menu_type      :", ", ".join(values(await gb.options({"scope": "menu"}, "menu_type"))))
        print("header_layout  :", ", ".join(values(await gb.options({"scope": "app", "part": "header"}, "layout"))))
        print("button_shape   : Square, Rounded, Round   ·   menu_style : light, brand")
        state = await gb.app_state()
        key_of: dict[str, str] = {}
        for k, v in SECTION_TYPES.items():
            key_of.setdefault(v[0], k)  # « articles » : rubrique d'actus (les produits utilisent le même type de page)
        done = set()
        for pg in state.get("pages", []):
            key = key_of.get(pg.get("type"))
            if not key or key in done or not pg.get("published"):
                continue
            done.add(key)
            print(f"\nsections.{key} :")
            print("  list_template :", ", ".join(values(await gb.options({"scope": "page", "page": pg["id"], "part": "list"}, "layout"))))
            if key != "photos":
                print("  item_template :", ", ".join(values(await gb.options({"scope": "page", "page": pg["id"], "part": "item_page"}, "layout"))))
            blk = next((b for b in state.get("home_blocks", []) if b.get("page") == pg["id"]), None)
            if blk:
                print("  home_template :", ", ".join(values(await gb.options({"scope": "home_block", "item": str(blk["id"]), "part": "block"}, "layout"))))
        missing = set(SECTION_TYPES) - done
        if missing:
            print(f"\n(rubriques absentes de l'app, gabarits non lisibles : {', '.join(sorted(missing))})")


def check_only(payload_path: str) -> None:
    path = Path(payload_path)
    if not path.is_absolute() and not path.exists():
        path = HERE / payload_path
    payload, notes = normalize_payload(json.loads(path.read_text(encoding="utf-8-sig")))
    for n in notes:
        print(f"ℹ {n}")
    errors, warns = check_payload(payload)
    for e in errors:
        print(f"✗ {e}")
    for w in warns:
        print(f"⚠ {w}")
    print(f"{'❌' if errors else '✅'} {path.name} : {len(errors)} erreur(s), {len(warns)} avertissement(s)")


async def main(payload_path: str, plan_only: bool, reuse_plan: bool, brief: str | None = None) -> None:
    t0 = time.perf_counter()
    path = Path(payload_path)
    if not path.is_absolute() and not path.exists():
        path = HERE / payload_path
    payload, notes = normalize_payload(json.loads(path.read_text(encoding="utf-8-sig")))
    for n in notes:
        print(f"  ℹ {n}")
    if brief:
        payload["design_brief"] = brief
    print(f"📂 Payload : {path.name} — {payload.get('identity', {}).get('app_name')}")

    errors, warns = check_payload(payload)
    for w in warns:
        print(f"  ⚠ JSON : {w}")
    if errors:
        for e in errors:
            print(f"  ✗ JSON : {e}")
        raise SystemExit("❌ Le JSON ne respecte pas le format (voir FORMAT_JSON.md) : génération annulée.")
    payload, style = effective_payload(payload)
    payload["_collected_style"] = style
    if os.getenv("TIDY_TITLES", "1") != "0":  # titres d'onglet / criés / génériques -> titres d'app lisibles
        payload["contents"], title_notes = tidy_contents(payload.get("contents") or {},
                                                         (payload.get("identity") or {}).get("app_name", ""))
        for n in title_notes:
            print(f"  ✎ Titres — {n}")
    ident = payload.get("identity") or {}
    if os.getenv("CURATE", "1") != "0":  # pages de navigation, rubriques creuses, images répétées
        payload["contents"], cur_notes = curate(payload.get("contents") or {}, ident.get("website"),
                                                   ident.get("app_name", ""))
        for n in cur_notes:
            print(f"  ✂ Pertinence — {n}")
    if os.getenv("ILLUSTRATE", "1") != "0":  # contenu sans photo : une photo liée du client, sinon aucune
        logo = (payload.get("visual_identity") or {}).get("logo_url") or ident.get("logo_url")
        payload["contents"], img_notes = illustrate(payload.get("contents") or {}, logo, ident.get("app_name", ""))
        for n in img_notes:
            print(f"  🖼 Images — {n}")
    print("🎨 Charte fournie par la collecte : " + (json.dumps(style, ensure_ascii=False) if style
          else "aucune -> identité proposée par Gemini"))

    tpl_name, tpl_why = choose_app_template(payload)
    print(f"🧩 Template d'app : « {tpl_name} » ({tpl_why})")
    if not plan_only:
        print("🖼️ Contrôle des images (taille réelle, variantes HD)…")
        qa = review_images(payload)
        payload["_image_qa"] = qa
        if not qa.get("enabled"):
            print("  · Pillow absent : contrôle des images ignoré (pip install pillow)")
        for key, st in qa.get("sections", {}).items():
            print(f"  ✓ {key} : {st['measured']} image(s), largeur médiane {st['median_width']} px, forme {st['dominant']}")
        if qa.get("removed"):
            print(f"  ⚠ {len(qa['removed'])} image(s) trop petite(s) écartée(s) (floues une fois agrandies)")
    plan_file = HERE / "app_plan.json"
    if payload.get("design_brief"):
        print(f"📝 Brief de style : « {str(payload['design_brief'])[:160]} »"
              + ("  (ignoré : --reuse-plan réutilise le plan existant)" if reuse_plan and plan_file.exists() else ""))
    if reuse_plan and plan_file.exists():
        saved_name = json.loads(plan_file.read_text(encoding="utf-8")).get("plan", {}).get("app_name", "")
        app_name = (payload.get("identity") or {}).get("app_name", "")
        if saved_name.strip().lower() != str(app_name).strip().lower()[:30]:
            print(f"  ⚠ app_plan.json concerne « {saved_name} », pas « {app_name} » : nouveau plan Gemini.")
            reuse_plan = False
    if reuse_plan and plan_file.exists():
        saved = json.loads(plan_file.read_text(encoding="utf-8"))
        plan, usage = DesignPlan.model_validate(saved["plan"]), {**saved["usage"], "mode": "reused"}
        print("🧠 Plan de conception réutilisé (app_plan.json)")
    else:
        print("🧠 Conception de l'application par Gemini…")
        plan, usage = make_plan(payload)
        usage["design_brief"] = payload.get("design_brief") or None
        plan_file.write_text(json.dumps({"plan": plan.model_dump(), "usage": usage}, indent=2, ensure_ascii=False), encoding="utf-8")
    plan, layout = apply_overrides(plan, payload)
    if layout:
        print(f"🎛️ Style imposé par le JSON (design_overrides) : {json.dumps(layout, ensure_ascii=False)}")
    print(f"  ✓ {plan.app_name} — « {plan.tagline} » — rubriques : {', '.join(s.title for s in plan.sections)} "
          f"[{usage.get('mode')}, {usage.get('model')}]")
    if plan_only:
        print(json.dumps(plan.model_dump(), indent=2, ensure_ascii=False))
        print(json.dumps(build_tokens(plan.palette, plan.menu_style), indent=2))
        return

    npx = "npx.cmd" if os.name == "nt" else "npx"
    params = StdioServerParameters(command=npx, args=["-y", "mcp-remote", MCP_SERVER_URL])
    async with Client(stdio_client(params)) as client:
        gb = GBMCP(client)
        b = AppBuilder(gb, plan, payload, layout)
        await b.step_identity()
        await b.step_structure()
        await b.step_contents()
        await b.step_style_sections()
        await b.step_home()
        await b.step_assistant()
        verify = await b.step_verify()
    elapsed = round(time.perf_counter() - t0, 1)
    write_reports(str(path.name), payload, plan, usage, b, verify, elapsed)
    print(f"\n🎉 Application « {plan.app_name} » générée en {elapsed}s — {len(gb.trace)} appels MCP, "
          f"{len(gb.refusals)} refus gérés. Rapport : RAPPORT_DEPLOIEMENT.md")
    for h in b.human:
        print(f"  👤 {h}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Génère une application GoodBarber depuis un payload JSON.")
    ap.add_argument("payload", nargs="?", default="goodbarber_payload.json")
    ap.add_argument("--plan-only", action="store_true", help="Affiche le plan Gemini sans toucher à l'application.")
    ap.add_argument("--reuse-plan", action="store_true", help="Réutilise app_plan.json (démo reproductible, sans appel Gemini).")
    ap.add_argument("--list-styles", action="store_true", help="Liste les gabarits/menus utilisables dans design_overrides.")
    ap.add_argument("--check", action="store_true", help="Contrôle seulement le format du JSON (aucun appel réseau).")
    ap.add_argument("--brief", help="Consigne de style pour Gemini ; remplace design_brief du JSON le temps d'un essai.")
    a = ap.parse_args()
    if a.check:
        check_only(a.payload)
        raise SystemExit(0)
    asyncio.run(list_styles() if a.list_styles else main(a.payload, a.plan_only, a.reuse_plan, a.brief))
