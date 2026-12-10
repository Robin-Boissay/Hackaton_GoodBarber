import asyncio
import json
import os
import re
import time
from typing import Any
from dotenv import load_dotenv
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv()

# ---------- Contraste : texte et icônes lisibles sur n'importe quel fond ----------
DARK_TEXT, LIGHT_TEXT = "#111827", "#FFFFFF"


def _luminance(hex_: str) -> float:
    def ch(c: int) -> float:
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    """Rapport de contraste WCAG entre deux couleurs #RRGGBB (1 à 21)."""
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def text_on(bg: str) -> str:
    """Texte lisible sur bg : blanc ou gris très foncé, celui qui contraste le plus ; noir pur si aucun
    n'atteint 4,5:1 (teintes moyennes). Garantit au moins 4,5:1 sur toute couleur."""
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", bg or ""):
        return LIGHT_TEXT
    best = LIGHT_TEXT if contrast(LIGHT_TEXT, bg) >= contrast(DARK_TEXT, bg) else DARK_TEXT
    if contrast(best, bg) < 4.5 and contrast("#000000", bg) > contrast(best, bg):
        best = "#000000"
    return best


def muted_text_on(bg: str) -> str:
    """Texte secondaire (onglets inactifs) : le plus atténué qui garde au moins 3:1, sinon le texte plein."""
    fg = text_on(bg)
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", bg or ""):
        return "#CBD5E1"
    shades = ["#CBD5E1", "#E2E8F0", "#F1F5F9"] if fg == LIGHT_TEXT else ["#4B5563", "#374151", "#1F2937"]
    return next((c for c in shades if contrast(c, bg) >= 3), fg)


MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "https://mcp.goodbarber.dev/v2/4661777/mcp").strip()


class GoodBarberOrchestrator:
    def __init__(self, client: Client):
        self.client = client
        self.report: dict[str, Any] = {
            "status": "pending",
            "preview_info": None,
            "timings_seconds": {},
            "steps_executed": [],
            "created_items": [],
            "warnings": [],
            "errors": []
        }

    async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        await asyncio.sleep(0.25)
        res = await self.client.call_tool(name, args)
        if hasattr(res, "content") and res.content:
            txt = res.content[0].text
            try:
                return json.loads(txt)
            except json.JSONDecodeError:
                return {"raw": txt}
        return res

    @staticmethod
    def _is_refused(res: Any) -> str | None:
        if isinstance(res, dict):
            raw = res.get("raw", "")
            if isinstance(raw, str) and raw.startswith("Refused"):
                return raw
            if "error" in res:
                return json.dumps(res["error"], ensure_ascii=False)
        return None

    async def _confirm_if_pending(self, tool_name: str, res: Any) -> Any:
        """Confirme automatiquement toute action demandant un jeton 'pending'."""
        if isinstance(res, dict):
            pending_id = res.get("pending") or res.get("pending_id")
            if pending_id:
                return await self.call_tool(tool_name, {"pending": pending_id})
            raw = res.get("raw", "")
            if isinstance(raw, str) and "pending" in raw:
                m = re.search(r'"pending"\s*:\s*"([A-Za-z0-9_-]{22})"', raw)
                if m:
                    return await self.call_tool(tool_name, {"pending": m.group(1)})
        return res

    async def reset_app(self):
        """Étape 0 : Purge complète des contenus et de la structure précédente (zéro doublon)."""
        t0 = time.perf_counter()
        print("\n🧹 [0/5] Purge complète de l'application avant reconstruction...")

        # 1. Suppression de tous les contenus existants (en paginant si besoin)
        for ctype in ("article", "event", "map", "photo"):
            deleted_count = 0
            for _ in range(5):
                res_list = await self.call_tool("content_get", {"type": ctype})
                items = (
                    res_list
                    if isinstance(res_list, list)
                    else res_list.get("items", res_list.get(f"{ctype}s", []))
                )
                if not isinstance(items, list) or not items:
                    break
                for it in items:
                    item_id = it.get("id")
                    if not item_id:
                        continue
                    rm_res = await self.call_tool("content_remove", {"type": ctype, "content_id": item_id})
                    if self._is_refused(rm_res):
                        rm_res = await self.call_tool("content_remove", {"type": ctype, "id": item_id})
                    await self._confirm_if_pending("content_remove", rm_res)
                    deleted_count += 1
            if deleted_count:
                print(f"  ✓ {deleted_count} ancien(s) élément(s) '{ctype}' supprimé(s)")

        # 2. Suppression de tous les blocs Home, éléments de menu et pages non système
        protected_pages = {"Home", "Terms and conditions of sale", "Privacy policy"}
        app_state = await self.call_tool("myapp_get_app", {})
        if isinstance(app_state, dict):
            for blk in app_state.get("home_blocks", []):
                blk_id = blk.get("id") or blk.get("name")
                if blk_id:
                    rm_b = await self.call_tool("myapp_remove", {"remove": {"kind": "home_block", "item": str(blk_id)}})
                    await self._confirm_if_pending("myapp_remove", rm_b)

            menu_data = app_state.get("menu", {})
            if isinstance(menu_data, dict):
                for zone_items in menu_data.values():
                    if isinstance(zone_items, list):
                        for m_item in zone_items:
                            m_id = m_item.get("id") if isinstance(m_item, dict) else m_item
                            m_name = m_item.get("name", "") if isinstance(m_item, dict) else ""
                            if m_id and m_name not in protected_pages:
                                rm_m = await self.call_tool("myapp_remove", {"remove": {"kind": "menu_item", "item": str(m_id)}})
                                await self._confirm_if_pending("myapp_remove", rm_m)

            for page in app_state.get("pages", []):
                p_name = page.get("name") or page.get("title")
                p_id = page.get("id")
                if p_name and p_name not in protected_pages:
                    rm_p = await self.call_tool("myapp_remove", {"remove": {"kind": "page", "page": str(p_id or p_name)}})
                    await self._confirm_if_pending("myapp_remove", rm_p)
                    print(f"  ✓ Page supprimée : {p_name}")

        self.report["steps_executed"].append("reset_app")
        self.report["timings_seconds"]["reset"] = round(time.perf_counter() - t0, 2)

    async def apply_full_brand_identity(self, blueprint: dict[str, Any]):
        """Étape 1 : Applique la charte graphique complète (nom, logo, palette complète, fond, polices)."""
        t0 = time.perf_counter()
        identity = blueprint.get("identity", {})
        visual = blueprint.get("visual_identity", {})

        app_name = identity.get("app_name", "Mon Application")[:30]
        logo_url = identity.get("logo_url")

        primary = visual.get("primary_hex", "#1E3A8A")
        secondary = visual.get("secondary_hex", primary)
        bg_hex = visual.get("background_hex", "#FFFFFF")
        surface_hex = visual.get("surface_hex", "#F8FAFC")
        text_primary = visual.get("text_primary_hex", "#0F172A")
        text_secondary = visual.get("text_secondary_hex", "#475569")
        menu_bg = visual.get("menu_bg_hex", primary)
        menu_active = visual.get("menu_active_hex", secondary)

        font_title = visual.get("font_title") or visual.get("font_family")
        font_body = visual.get("font_body") or font_title

        print(f"\n🎨 [1/4] Application de la charte graphique complète ('{app_name}')...")

        # 1. Nom de l'application
        res_name = await self.call_tool("myapp_change", {
            "target": {"scope": "app", "part": "app_name"},
            "changes": [{"intent": "name", "value": app_name}]
        })
        if not self._is_refused(res_name):
            self.report["steps_executed"].append("myapp_change_name")
            print(f"  ✓ Nom : {app_name}")

        # 2. Logo Header
        if logo_url:
            res_logo = await self.call_tool("myapp_change", {
                "target": {"scope": "app", "part": "header"},
                "changes": [{"intent": "logo", "value": logo_url}]
            })
            if not self._is_refused(res_logo):
                self.report["steps_executed"].append("myapp_change_logo")
                print("  ✓ Logo d'en-tête appliqué")
            else:
                self.report["warnings"].append(f"Logo ignoré (URL non acceptée) : {logo_url}")

        # 3. Palette globale (Header, Fond d'app, Menu, Boutons, Textes, Accents)
        palette_changes = [
            {"intent": "colors", "item": "main.color_1", "detail": "color", "value": primary},
            {"intent": "colors", "item": "main.color_2", "detail": "color", "value": secondary},
            {"intent": "colors", "item": "basic.color_1", "detail": "color", "value": text_primary},
            {"intent": "colors", "item": "basic.color_2", "detail": "color", "value": text_secondary},
            {"intent": "colors", "item": "app.background", "detail": "color", "value": bg_hex},
            {"intent": "colors", "item": "header.background", "detail": "color", "value": primary},
            {"intent": "colors", "item": "header.title", "detail": "color", "value": text_on(primary)},
            {"intent": "colors", "item": "menu.background", "detail": "color", "value": menu_bg},
            {"intent": "colors", "item": "menu.enabled", "detail": "color", "value": menu_active},
            {"intent": "colors", "item": "menu.disabled", "detail": "color", "value": muted_text_on(menu_bg)},
            {"intent": "colors", "item": "buttons.level1_background", "detail": "color", "value": primary},
            {"intent": "colors", "item": "buttons.level1_text", "detail": "color", "value": text_on(primary)},
            {"intent": "colors", "item": "button.background", "detail": "color", "value": secondary},
            {"intent": "colors", "item": "button.text", "detail": "color", "value": text_on(secondary)}
        ]
        res_pal = await self.call_tool("myapp_change", {
            "target": {"scope": "app", "part": "palette"},
            "changes": palette_changes
        })
        err_pal = self._is_refused(res_pal)
        if err_pal:
            self.report["warnings"].append(f"Palette : {err_pal}")
            print(f"  ⚠️ Palette : {err_pal}")
        else:
            self.report["steps_executed"].append("myapp_change_full_palette")
            print(f"  ✓ Palette complète appliquée (Primaire {primary}, Fond {bg_hex}, Accent {secondary})")

        # 4. Arrière-plan global de l'application (Background)
        await self.call_tool("myapp_change", {
            "target": {"scope": "app", "part": "background"},
            "changes": [{"intent": "colors", "detail": "color", "value": bg_hex}]
        })

        # 5. Typographie (Titres & Corps de texte)
        if font_title:
            font_changes = [{"intent": "fonts", "role": "titles", "detail": "family", "value": font_title}]
            if font_body:
                font_changes.append({"intent": "fonts", "role": "texts", "detail": "family", "value": font_body})
            res_font = await self.call_tool("myapp_change", {
                "target": {"scope": "app", "part": "typography"},
                "changes": font_changes
            })
            err_font = self._is_refused(res_font)
            if err_font:
                self.report["warnings"].append(f"Typographie : {err_font}")
                print(f"  ⚠️ Police : {err_font}")
            else:
                self.report["steps_executed"].append("myapp_change_typography")
                print(f"  ✓ Polices appliquées : Titres='{font_title}', Textes='{font_body}'")

        self.report["timings_seconds"]["app_design"] = round(time.perf_counter() - t0, 2)

    async def configure_socials_and_links(self, blueprint: dict[str, Any]):
        """Étape 2 : Configure les réseaux sociaux et liens externes sans polluer le menu principal."""
        print("\n🔗 [2/4] Configuration des réseaux sociaux et liens externes...")
        social_cfg = blueprint.get("social_and_links", {})
        socials = social_cfg.get("socials", [])
        ext_links = social_cfg.get("external_links", [])

        # Création des pages réseaux sociaux (hors TabBar principale, reliées au bloc social de l'accueil)
        for soc in socials:
            soc_type = soc.get("type", "instagram_link")
            soc_name = soc.get("name", "Réseau Social")
            soc_url = soc.get("url")
            if not soc_url:
                continue
            res_page = await self.call_tool("myapp_add", {
                "add": {
                    "kind": "page",
                    "type": soc_type,
                    "name": soc_name,
                    "where": {"in_menu": False}
                }
            })
            if not self._is_refused(res_page):
                await self.call_tool("myapp_change", {
                    "target": {"scope": "page", "page": soc_name, "part": "settings"},
                    "changes": [{"intent": "link", "value": {"url": soc_url}}]
                })
                print(f"  ✓ Réseau social configuré : {soc_name} -> {soc_url}")

        if socials:
            res_soc_blk = await self.call_tool("myapp_add", {
                "add": {
                    "kind": "home_block",
                    "type": "social",
                    "name": "Réseaux officiels"
                }
            })
            if not self._is_refused(res_soc_blk):
                self.report["steps_executed"].append("add_social_block")

        # Liens externes (ex: Billetterie, Boutique, Réservation selon le secteur)
        for lnk in ext_links:
            lnk_name = lnk.get("name", "En savoir plus")
            lnk_url = lnk.get("url")
            if not lnk_url:
                continue
            res_lnk = await self.call_tool("myapp_add", {
                "add": {
                    "kind": "page",
                    "type": "web_page",
                    "name": lnk_name,
                    "where": {"in_menu": True}
                }
            })
            if not self._is_refused(res_lnk):
                await self.call_tool("myapp_change", {
                    "target": {"scope": "page", "page": lnk_name, "part": "settings"},
                    "changes": [{"intent": "link", "value": {"url": lnk_url}}]
                })
                await self.call_tool("myapp_add", {
                    "add": {
                        "kind": "menu_item",
                        "type": "link",
                        "name": lnk_name,
                        "source": lnk_name
                    }
                })
                print(f"  ✓ Lien externe ajouté : {lnk_name} -> {lnk_url}")

    async def build_dynamic_sections_and_content(self, blueprint: dict[str, Any]):
        """Étape 3 : Génère dynamiquement l'architecture selon les données disponibles (agnostique au secteur)."""
        t0 = time.perf_counter()
        print("\n📦 [3/4] Construction dynamique des rubriques et injection des contenus...")
        contents = blueprint.get("contents", {})

        # Si le JSON fournit une liste 'sections' sur-mesure, on l'utilise ; sinon fallback générique
        sections_plan = blueprint.get("sections") or [
            {"key": "articles", "page_type": "articles", "content_type": "article", "title": "Actualités", "show_in_menu": True, "show_on_home": True},
            {"key": "events", "page_type": "events", "content_type": "event", "title": "Agenda", "show_in_menu": True, "show_on_home": True},
            {"key": "places", "page_type": "map", "content_type": "map", "title": "Carte & Lieux", "show_in_menu": True, "show_on_home": False},
            {"key": "photos", "page_type": "photo_galleries", "content_type": "photo", "title": "Galerie", "show_in_menu": True, "show_on_home": True},
        ]

        for sec_cfg in sections_plan:
            json_key = sec_cfg["key"]
            items = contents.get(json_key, [])
            if not items:
                # Si aucune donnée extraite pour cette rubrique, on ne crée pas de page vide !
                continue

            page_type = sec_cfg["page_type"]
            content_type = sec_cfg["content_type"]
            sec_title = sec_cfg["title"]
            in_menu = sec_cfg.get("show_in_menu", True)
            on_home = sec_cfg.get("show_on_home", True)

            print(f"  ➕ Création de la rubrique '{sec_title}' ({len(items)} élément(s))...")
            add_res = await self.call_tool("myapp_add", {
                "add": {
                    "kind": "page",
                    "type": page_type,
                    "name": sec_title,
                    "where": {"in_menu": in_menu}
                }
            })
            if self._is_refused(add_res):
                self.report["errors"].append(f"Refus création section {sec_title}: {add_res}")
                continue

            if in_menu:
                await self.call_tool("myapp_add", {
                    "add": {
                        "kind": "menu_item",
                        "type": "link",
                        "name": sec_title,
                        "source": sec_title
                    }
                })
            if on_home:
                await self.call_tool("myapp_add", {
                    "add": {
                        "kind": "home_block",
                        "type": "content",
                        "name": sec_title,
                        "source": sec_title
                    }
                })

            # Attente active d'indexation de la section créée
            target_section = None
            for _ in range(6):
                await asyncio.sleep(1.0)
                sec_res = await self.call_tool("content_get", {
                    "type": "section",
                    "section_type": content_type
                })
                all_secs = sec_res if isinstance(sec_res, list) else sec_res.get("sections", [])
                matching = [s for s in all_secs if s.get("title") == sec_title]
                if matching:
                    target_section = matching[0]
                    break

            if not target_section:
                self.report["warnings"].append(f"Section '{sec_title}' non indexée à temps.")
                continue

            sec_id = target_section.get("id")
            cats = target_section.get("categories", [])
            cat_id = cats[0].get("id") if cats else None

            if content_type == "photo" and sec_id:
                photos_payload = [
                    {
                        "image": p["image"],
                        "title": p.get("title", ""),
                        "description": p.get("description", ""),
                        "status": "published"
                    }
                    for p in items[:15]
                ]
                # GoodBarber accepte au plus 10 photos par appel : au-delà, tout le lot est refusé
                published = 0
                for k in range(0, len(photos_payload), 10):
                    batch = photos_payload[k:k + 10]
                    res = await self.call_tool("content_add", {
                        "type": "photo",
                        "section_id": sec_id,
                        "photos": batch
                    })
                    if err := self._is_refused(res):
                        self.report["warnings"].append(f"Photos {k + 1}-{k + len(batch)} refusées : {err[:200]}")
                    else:
                        published += len(batch)
                    self.report["created_items"].append({"type": "photo_batch", "count": len(batch), "res": res})
                photos_payload = photos_payload[:published]
                print(f"  ✓ {len(photos_payload)} photo(s) publiée(s) dans '{sec_title}'")

            elif cat_id:
                for item in items:
                    payload: dict[str, Any] = {
                        "type": content_type,
                        "title": item["title"][:250],
                        "category_ids": [cat_id],
                        "summary": item.get("summary", ""),
                        "status": "published",
                        "blocks": item.get("blocks", [])[:10]
                    }
                    if content_type == "article" and item.get("date"):
                        payload["date"] = item["date"]
                    elif content_type == "event":
                        payload["starts_at"] = item["starts_at"]
                        payload["ends_at"] = item["ends_at"]
                        payload["all_day"] = item.get("all_day", False)
                        if item.get("address"):
                            payload["address"] = item["address"]
                    elif content_type == "map":
                        payload["address"] = item["address"]
                        payload["latitude"] = item["latitude"]
                        payload["longitude"] = item["longitude"]
                        if item.get("phone"):
                            payload["phone"] = item["phone"]
                        if item.get("website"):
                            payload["website"] = item["website"]

                    res = await self.call_tool("content_add", payload)

                    # Reprise automatique sans image si le serveur distant bloque le téléchargement (HTTP 422)
                    if isinstance(res, dict) and res.get("error", {}).get("code") == "partially_done":
                        resume_args = res.get("resume", {}).get("arguments", {})
                        text_only_blocks = [
                            b for b in resume_args.get("blocks", []) if b.get("kind") != "photo"
                        ]
                        if text_only_blocks:
                            resume_args["blocks"] = text_only_blocks
                            res = await self.call_tool("content_add", resume_args)
                            self.report["warnings"].append(
                                f"Média externe bloqué (HTTP 422) sur '{item['title']}', texte publié via resume."
                            )

                    self.report["created_items"].append({
                        "type": content_type,
                        "title": item["title"],
                        "provenance": item.get("provenance", "unknown"),
                        "res": res
                    })
                    print(f"  ✓ [{content_type}] Publié : {item['title']}")

        self.report["timings_seconds"]["sections_and_content"] = round(time.perf_counter() - t0, 2)

    async def generate_preview(self):
        """Étape 4 : Génère l'aperçu mobile de l'application."""
        print("\n📱 [4/4] Génération de l'aperçu mobile...")
        preview = await self.call_tool("myapp_get_preview", {"device": "phone"})
        self.report["preview_info"] = preview
        self.report["steps_executed"].append("myapp_get_preview")
        print("  ✓ Aperçu généré !")

    async def run(self, blueprint_path: str = "mock_blueprint.json", clean_first: bool = True):
        total_start = time.perf_counter()
        with open(blueprint_path, "r", encoding="utf-8") as f:
            blueprint = json.load(f)

        if clean_first:
            await self.reset_app()

        await self.apply_full_brand_identity(blueprint)
        await self.configure_socials_and_links(blueprint)
        await self.build_dynamic_sections_and_content(blueprint)
        await self.generate_preview()

        self.report["status"] = "completed"
        self.report["timings_seconds"]["total"] = round(time.perf_counter() - total_start, 2)

        with open("deployment_report.json", "w", encoding="utf-8") as f:
            json.dump(self.report, f, indent=2, ensure_ascii=False)

        print(f"\n🎉 Déploiement complet terminé en {self.report['timings_seconds']['total']}s !")


async def main():
    npx_cmd = "npx.cmd" if os.name == "nt" else "npx"
    server_params = StdioServerParameters(
        command=npx_cmd,
        args=["-y", "mcp-remote", MCP_SERVER_URL]
    )
    transport = stdio_client(server_params)
    async with Client(transport) as client:
        orch = GoodBarberOrchestrator(client=client)
        await orch.run("mock_blueprint.json", clean_first=True)


if __name__ == "__main__":
    asyncio.run(main())