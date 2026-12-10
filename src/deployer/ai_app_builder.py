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

MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "https://mcp.goodbarber.dev/v2/4661777/mcp").strip()


class FullAppBuilder:
    def __init__(self, client: Client):
        self.client = client
        self.trace: list[dict[str, Any]] = []

    async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        await asyncio.sleep(0.2)
        res = await self.client.call_tool(name, args)
        raw_text = res.content[0].text if (hasattr(res, "content") and res.content) else str(res)
        self.trace.append({"tool": name, "args": args, "result_preview": raw_text[:350]})
        try:
            return json.loads(raw_text)
        except json.JSONDecodeError:
            return {"raw": raw_text}

    @staticmethod
    def _is_refused(res: Any) -> bool:
        if isinstance(res, dict):
            raw = res.get("raw", "")
            if isinstance(raw, str) and raw.startswith("Refused"):
                return True
            if "error" in res:
                return True
        return False

    async def _confirm_pending(self, tool_name: str, res: Any) -> Any:
        if isinstance(res, dict):
            pending_id = res.get("pending") or res.get("pending_id")
            if pending_id:
                return await self.call_tool(tool_name, {"pending": pending_id})
            raw = res.get("raw", "")
            if isinstance(raw, str):
                m = re.search(r'"pending"\s*:\s*"([A-Za-z0-9_-]{22})"', raw)
                if m:
                    return await self.call_tool(tool_name, {"pending": m.group(1)})
        return res

    async def _purge_all_home_blocks(self):
        """Supprime 100% des blocs présents sur la Home."""
        state = await self.call_tool("myapp_get_app", {})
        if not isinstance(state, dict):
            return 0
        blocks = state.get("home_blocks", [])
        count = 0
        for b in blocks:
            bid = b.get("id") if isinstance(b, dict) else b
            if bid:
                rm = await self.call_tool("myapp_remove", {"target": {"scope": "home_block", "part": "block", "item": str(bid)}})
                await self._confirm_pending("myapp_remove", rm)
                count += 1
        return count

    async def _auto_fix_contrast(self, target: dict[str, Any], surface_hex: str, text_primary: str, text_secondary: str, accent: str):
        """Lit toutes les adresses de couleurs d'un composant (list, item_page, home_block) et élimine le blanc-sur-blanc ou fond sombre."""
        info = await self.call_tool("myapp_get_app", {"target": target, "intent": "colors"})
        if not isinstance(info, dict):
            return
        options = info.get("options", [])
        changes = []
        for opt in options:
            item = opt.get("item")
            role = opt.get("role")
            detail = opt.get("detail", "color")
            label = (opt.get("label") or "").lower()
            key = f"{item or ''} {role or ''} {label}".lower()

            val = None
            if any(k in key for k in ("background", "card", "cell", "box", "container")):
                val = surface_hex
            elif any(k in key for k in ("button", "link", "more", "badge", "accent", "tag", "icon", "active")):
                val = accent
            elif any(k in key for k in ("header", "title", "heading", "name")):
                val = text_primary
            elif any(k in key for k in ("text", "summary", "subtitle", "desc", "info", "date", "author", "meta", "caption")):
                val = text_secondary
            elif any(k in key for k in ("border", "separator", "divider", "line")):
                val = "#E5E7EB"

            if val:
                change_obj: dict[str, Any] = {"intent": "colors", "detail": detail, "value": val}
                if item:
                    change_obj["item"] = item
                if role:
                    change_obj["role"] = role
                changes.append(change_obj)

        if changes:
            await self.call_tool("myapp_change", {"target": target, "changes": changes})

    async def step_1_clean_slate(self):
        """Purge intégrale des contenus, blocs Home, menus et pages non système."""
        print("\n🧹 [1/4] Nettoyage complet de l'application...")

        for ctype in ("article", "event", "map", "photo"):
            for _ in range(6):
                res = await self.call_tool("content_get", {"type": ctype})
                items = res if isinstance(res, list) else res.get("items", res.get(f"{ctype}s", []))
                if not isinstance(items, list) or not items:
                    break
                for it in items:
                    cid = it.get("id")
                    if cid:
                        rm = await self.call_tool("content_remove", {"type": ctype, "id": cid})
                        if self._is_refused(rm):
                            rm = await self.call_tool("content_remove", {"type": ctype, "content_id": cid})
                        await self._confirm_pending("content_remove", rm)
            print(f"  ✓ Contenus '{ctype}' purgés")

        removed_blocks = await self._purge_all_home_blocks()
        print(f"  ✓ {removed_blocks} bloc(s) d'accueil supprimé(s)")

        protected_pages = {"Home", "Terms and conditions of sale", "Privacy policy"}
        state = await self.call_tool("myapp_get_app", {})
        if isinstance(state, dict):
            menu = state.get("menu", {})
            if isinstance(menu, dict):
                zones = menu.get("zones", menu)
                for zone_items in zones.values():
                    if isinstance(zone_items, list):
                        for mi in zone_items:
                            mid = mi.get("id") if isinstance(mi, dict) else mi
                            mname = (mi.get("label") or mi.get("name") or "") if isinstance(mi, dict) else ""
                            if mid and mname not in protected_pages:
                                rm_m = await self.call_tool("myapp_remove", {"target": {"scope": "menu_item", "item": str(mid)}})
                                await self._confirm_pending("myapp_remove", rm_m)

            for p in state.get("pages", []):
                pname = p.get("name") or p.get("title")
                pid = p.get("id")
                if pname and pname not in protected_pages and pid:
                    rm_p = await self.call_tool("myapp_remove", {"target": {"scope": "page", "page": str(pid)}})
                    await self._confirm_pending("myapp_remove", rm_p)
            print("  ✓ Anciennes pages et menus nettoyés")

    async def step_2_apply_brand_and_theme(self, blueprint: dict[str, Any]):
        """Applique la charte institutionnelle sobre de museudiacorsica.corsica."""
        print("\n🎨 [2/4] Application de la charte graphique Museu di a Corsica...")
        identity = blueprint.get("identity", {})
        visual = blueprint.get("visual_identity", {})

        app_name = identity.get("app_name", "Museu di a Corsica")[:30]
        primary = visual.get("primary_hex", "#18181B")
        secondary = visual.get("secondary_hex", "#9E1B32")
        bg_hex = visual.get("background_hex", "#F6F5F2")
        text_primary = visual.get("text_primary_hex", "#111827")
        text_secondary = visual.get("text_secondary_hex", "#4B5563")
        menu_bg = visual.get("menu_bg_hex", primary)
        menu_active = visual.get("menu_active_hex", "#E11D48")
        font_title = visual.get("font_title", "Montserrat")
        font_body = visual.get("font_body", "Open Sans")

        await self.call_tool("myapp_change", {
            "target": {"scope": "app", "part": "app_name"},
            "changes": [{"intent": "name", "value": app_name}]
        })
        await self.call_tool("myapp_change", {
            "target": {"scope": "app", "part": "header"},
            "changes": [
                {"intent": "logo", "value": None},
                {"intent": "texts", "item": "title", "value": app_name},
                {"intent": "visibility", "item": "title", "value": True}
            ]
        })

        # Lecture de toutes les options exactes de la palette pour les mettre à jour proprement
        pal_info = await self.call_tool("myapp_get_app", {"target": {"scope": "app", "part": "palette"}})
        pal_changes = [
            {"intent": "colors", "item": "main.color_1", "detail": "color", "value": primary},
            {"intent": "colors", "item": "main.color_2", "detail": "color", "value": secondary},
            {"intent": "colors", "item": "main.color_3", "detail": "color", "value": text_primary},
            {"intent": "colors", "item": "main.color_4", "detail": "color", "value": text_secondary},
            {"intent": "colors", "item": "basic.color_1", "detail": "color", "value": text_primary},
            {"intent": "colors", "item": "basic.color_2", "detail": "color", "value": text_secondary},
            {"intent": "colors", "item": "app.background", "detail": "color", "value": bg_hex},
            {"intent": "colors", "item": "header.background", "detail": "color", "value": primary},
            {"intent": "colors", "item": "header.title", "detail": "color", "value": "#FFFFFF"},
            {"intent": "colors", "item": "menu.background", "detail": "color", "value": menu_bg},
            {"intent": "colors", "item": "menu.enabled", "detail": "color", "value": menu_active},
            {"intent": "colors", "item": "menu.disabled", "detail": "color", "value": "#9CA3AF"},
            {"intent": "colors", "item": "list.separator", "detail": "color", "value": "#E5E7EB"},
            {"intent": "colors", "item": "buttons.level1_background", "detail": "color", "value": secondary},
            {"intent": "colors", "item": "buttons.level1_text", "detail": "color", "value": "#FFFFFF"},
            {"intent": "colors", "item": "button.background", "detail": "color", "value": secondary},
            {"intent": "colors", "item": "button.text", "detail": "color", "value": "#FFFFFF"}
        ]
        await self.call_tool("myapp_change", {"target": {"scope": "app", "part": "palette"}, "changes": pal_changes})

        await self.call_tool("myapp_change", {
            "target": {"scope": "app", "part": "background"},
            "changes": [{"intent": "colors", "detail": "color", "value": bg_hex}]
        })
        await self.call_tool("myapp_change", {
            "target": {"scope": "app", "part": "typography"},
            "changes": [
                {"intent": "fonts", "role": "titles", "detail": "family", "value": font_title},
                {"intent": "fonts", "role": "texts", "detail": "family", "value": font_body}
            ]
        })
        print(f"  ✓ Charte appliquée : '{app_name}' ({primary} / {secondary} sur fond {bg_hex})")

    async def step_3_build_sections_and_content(self, blueprint: dict[str, Any]):
        """Crée les rubriques, corrige toutes les 12 adresses de couleurs de chaque liste et publie les contenus."""
        print("\n📦 [3/4] Création des rubriques, stylisation complète et publication des contenus...")
        contents = blueprint.get("contents", {})
        sections_plan = blueprint.get("sections", [])
        visual = blueprint.get("visual_identity", {})

        surface_hex = visual.get("surface_hex", "#FFFFFF")
        bg_hex = visual.get("background_hex", "#F6F5F2")
        text_primary = visual.get("text_primary_hex", "#111827")
        text_secondary = visual.get("text_secondary_hex", "#4B5563")
        secondary = visual.get("secondary_hex", "#9E1B32")

        for sec_cfg in sections_plan:
            json_key = sec_cfg["key"]
            items = contents.get(json_key, [])
            if not items:
                continue

            page_type = sec_cfg["page_type"]
            content_type = sec_cfg["content_type"]
            sec_title = sec_cfg["title"]
            in_menu = sec_cfg.get("show_in_menu", True)

            add_res = await self.call_tool("myapp_add", {
                "add": {"kind": "page", "type": page_type, "name": sec_title, "where": {"in_menu": in_menu}}
            })
            if self._is_refused(add_res):
                continue

            # Correction automatique de TOUTES les adresses de couleurs de la liste et de la page détail
            await self._auto_fix_contrast(
                {"scope": "page", "page": sec_title, "part": "list"},
                surface_hex, text_primary, text_secondary, secondary
            )
            await self._auto_fix_contrast(
                {"scope": "page", "page": sec_title, "part": "item_page"},
                bg_hex, text_primary, text_secondary, secondary
            )

            target_sec = None
            for _ in range(6):
                await asyncio.sleep(0.8)
                sec_res = await self.call_tool("content_get", {"type": "section", "section_type": content_type})
                all_secs = sec_res if isinstance(sec_res, list) else sec_res.get("sections", [])
                matching = [s for s in all_secs if s.get("title") == sec_title]
                if matching:
                    target_sec = matching[0]
                    break

            if not target_sec:
                continue

            sec_id = target_sec.get("id")
            cats = target_sec.get("categories", [])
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
                await self.call_tool("content_add", {
                    "type": "photo",
                    "section_id": sec_id,
                    "photos": photos_payload
                })
                print(f"  ✓ [{sec_title}] {len(photos_payload)} photos publiées")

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
                    if isinstance(res, dict) and res.get("error", {}).get("code") == "partially_done":
                        resume_args = res.get("resume", {}).get("arguments", {})
                        resume_args["blocks"] = [b for b in resume_args.get("blocks", []) if b.get("kind") != "photo"]
                        await self.call_tool("content_add", resume_args)
                    print(f"  ✓ [{sec_title}] Publié : {item['title']}")

    async def step_4_build_clean_home_and_socials(self, blueprint: dict[str, Any]):
        """Reconstruit une page d'accueil unique (sans aucun doublon auto-généré) avec contrastes parfaits."""
        print("\n🏛️ [4/4] Assemblage de la page d'accueil éditoriale (sans doublon ni blanc-sur-blanc)...")
        identity = blueprint.get("identity", {})
        visual = blueprint.get("visual_identity", {})
        social_cfg = blueprint.get("social_and_links", {})
        sections_plan = blueprint.get("sections", [])
        contents = blueprint.get("contents", {})

        app_name = identity.get("app_name", "Museu di a Corsica")
        tagline = identity.get("tagline", "Musée de la Corse & Citadelle de Corti")
        primary = visual.get("primary_hex", "#18181B")
        secondary = visual.get("secondary_hex", "#9E1B32")
        surface_hex = visual.get("surface_hex", "#FFFFFF")
        text_primary = visual.get("text_primary_hex", "#111827")
        text_secondary = visual.get("text_secondary_hex", "#4B5563")

        # 1. Purge des blocs auto-générés lors de la création des pages pour repartir d'une Home vierge
        await self._purge_all_home_blocks()

        # 2. Pages réseaux sociaux & liens officiels
        for soc in social_cfg.get("socials", []):
            stype = soc.get("type", "instagram_link")
            sname = soc.get("name", "Réseau")
            surl = soc.get("url")
            if surl:
                res_p = await self.call_tool("myapp_add", {
                    "add": {"kind": "page", "type": stype, "name": sname, "where": {"in_menu": False}}
                })
                if not self._is_refused(res_p):
                    await self.call_tool("myapp_change", {
                        "target": {"scope": "page", "page": sname, "part": "settings"},
                        "changes": [{"intent": "link", "value": {"url": surl}}]
                    })

        first_ext_page = None
        for lnk in social_cfg.get("external_links", []):
            lname = lnk.get("name", "Infos Pratiques")
            lurl = lnk.get("url")
            if lurl:
                res_l = await self.call_tool("myapp_add", {
                    "add": {"kind": "page", "type": "web_page", "name": lname, "where": {"in_menu": False}}
                })
                if not self._is_refused(res_l):
                    await self.call_tool("myapp_change", {
                        "target": {"scope": "page", "page": lname, "part": "settings"},
                        "changes": [{"intent": "link", "value": {"url": lurl}}]
                    })
                    if not first_ext_page:
                        first_ext_page = lname

        # 3. Bloc Hero d'accueil ('about')
        hero_img = "https://picsum.photos/id/1040/1200/700.jpg"
        await self.call_tool("myapp_add", {
            "add": {"kind": "home_block", "type": "about", "name": "Citadelle de Corti"}
        })
        await self.call_tool("myapp_change", {
            "target": {"scope": "home_block", "item": "Citadelle de Corti", "part": "block"},
            "changes": [
                {"intent": "images", "detail": "image", "value": hero_img},
                {"intent": "texts", "item": "title", "value": app_name},
                {"intent": "texts", "item": "subtitle", "value": tagline},
                {"intent": "colors", "role": "backgrounds", "detail": "color", "value": primary},
                {"intent": "colors", "role": "titles", "detail": "color", "value": "#FFFFFF"},
                {"intent": "colors", "role": "texts", "detail": "color", "value": "#E5E7EB"}
            ]
        })
        if first_ext_page:
            await self.call_tool("myapp_add", {
                "add": {"kind": "block_link", "in": "Citadelle de Corti", "name": first_ext_page, "source": first_ext_page}
            })

        # 4. Blocs de contenu uniques + correction exhaustive de toutes leurs couleurs
        for sec_cfg in sections_plan:
            if not contents.get(sec_cfg["key"]) or not sec_cfg.get("show_on_home", True):
                continue
            sec_title = sec_cfg["title"]
            await self.call_tool("myapp_add", {
                "add": {"kind": "home_block", "type": "content", "name": sec_title, "source": sec_title}
            })
            await self._auto_fix_contrast(
                {"scope": "home_block", "item": sec_title, "part": "block"},
                surface_hex, text_primary, text_secondary, secondary
            )
            print(f"  ✓ Bloc unique '{sec_title}' ajouté et contrasté sur toutes ses adresses")

        # 5. Bloc Réseaux sociaux en pied d'accueil
        if social_cfg.get("socials"):
            await self.call_tool("myapp_add", {
                "add": {"kind": "home_block", "type": "social", "name": "Suivez le Musée"}
            })
            await self._auto_fix_contrast(
                {"scope": "home_block", "item": "Suivez le Musée", "part": "block"},
                surface_hex, text_primary, text_secondary, secondary
            )

        preview = await self.call_tool("myapp_get_preview", {"device": "phone"})
        print("  📱 Aperçu mobile prêt :", preview)


async def main():
    t0 = time.perf_counter()
    with open("mock_blueprint.json", "r", encoding="utf-8") as f:
        blueprint = json.load(f)

    npx_cmd = "npx.cmd" if os.name == "nt" else "npx"
    server_params = StdioServerParameters(command=npx_cmd, args=["-y", "mcp-remote", MCP_SERVER_URL])

    async with Client(stdio_client(server_params)) as client:
        builder = FullAppBuilder(client)
        await builder.step_1_clean_slate()
        await builder.step_2_apply_brand_and_theme(blueprint)
        await builder.step_3_build_sections_and_content(blueprint)
        await builder.step_4_build_clean_home_and_socials(blueprint)

        elapsed = round(time.perf_counter() - t0, 2)
        with open("ai_deployment_trace.json", "w", encoding="utf-8") as f:
            json.dump({"status": "completed", "duration_seconds": elapsed, "total_tool_calls": len(builder.trace), "trace": builder.trace}, f, indent=2, ensure_ascii=False)
        print(f"\n🎉 Application complète générée en {elapsed}s !")


if __name__ == "__main__":
    asyncio.run(main())