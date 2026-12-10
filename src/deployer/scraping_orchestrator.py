"""Orchestrateur pour les apps issues de la collecte : hérite de GoodBarberOrchestrator (orchestrator.py,
inchangé) et remplace les étapes qui ne passaient pas sur le serveur MCP GoodBarber.

- reset_app : myapp_remove attend {"target": {"scope", "page"|"item"}} (et non {"remove": {"kind"}}),
  les entrées de menu sont sous menu.zones ; les pages que GoodBarber garde (boutique, compte, panier…)
  sont sorties du menu et masquées quand c'est permis.
- configure_socials_and_links : les pages instagram_link / web_page ne peuvent pas être créées par MCP
  (« missing_option ») ; on passe par deux blocs d'accueil : « social » (réseau + adresse) et
  « navigation » (site, téléphone, e-mail).
- build_dynamic_sections_and_content : retire les blocs d'accueil en double (une page crée déjà son bloc).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote_plus

from from_scraping import _contrast
from orchestrator import GoodBarberOrchestrator

KEEP_TYPES = {"home", "settings", "terms"}
PROTECTED_PAGES = {"home", "terms and conditions of sale", "privacy policy", "settings"}
NETWORKS = {"instagram_link": "Instagram", "facebook_link": "Facebook", "x_link": "X",
            "tiktok_link": "TikTok", "threads_link": "Threads", "whatsapp_link": "WhatsApp"}


def _pretty_phone(phone: str) -> str:
    """0495540248 → 04 95 54 02 48 (numéros français à 10 chiffres) ; sinon inchangé."""
    digits = re.sub(r"\D", "", phone)
    return " ".join(digits[i:i + 2] for i in range(0, 10, 2)) if len(digits) == 10 and digits[0] == "0" else phone


DARK, LIGHT = "#111827", "#FFFFFF"


def _on(bg: str) -> str:
    """Couleur de texte et d'icône lisible sur bg : blanc ou gris très foncé, celle qui contraste le plus ;
    noir pur si aucun des deux n'atteint 4,5:1 (teintes moyennes), ce qui garantit au moins 4,58:1."""
    best = LIGHT if _contrast(LIGHT, bg) >= _contrast(DARK, bg) else DARK
    if _contrast(best, bg) < 4.5 and _contrast("#000000", bg) > _contrast(best, bg):
        best = "#000000"
    return best


def _muted_on(bg: str) -> str:
    """Texte secondaire (onglets inactifs) : le plus atténué qui garde un contraste ≥ 3, sinon le texte plein."""
    fg = _on(bg)
    shades = ["#CBD5E1", "#E2E8F0", "#F1F5F9"] if fg == LIGHT else ["#4B5563", "#374151", "#1F2937"]
    return next((c for c in shades if _contrast(c, bg) >= 3), fg)


class ScrapingOrchestrator(GoodBarberOrchestrator):

    author: str | None = None  # nom affiché comme auteur des articles (sinon : le compte GoodBarber connecté)

    async def run(self, blueprint_path: str = "mock_blueprint.json", clean_first: bool = True):
        import json
        with open(blueprint_path, encoding="utf-8") as f:
            self.author = (json.load(f).get("identity") or {}).get("app_name")
        await super().run(blueprint_path, clean_first)

    async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        # GoodBarber signe les articles du nom du compte connecté au MCP : on met celui du client.
        if name == "content_add" and args.get("type") == "article" and self.author and "author" not in args:
            args = {**args, "author": self.author[:255]}
        return await super().call_tool(name, args)

    # ---------- outils ----------
    async def _change(self, target: dict[str, Any], changes: list[dict[str, Any]]) -> str | None:
        """myapp_change ; renvoie le refus éventuel. Si le serveur demande des requêtes séparées, les envoie une à une."""
        res = await self._confirm_if_pending("myapp_change", await self.call_tool(
            "myapp_change", {"target": target, "changes": changes}))
        err = self._is_refused(res)
        if err and "separate_request" in err and len(changes) > 1:
            errs = [await self._change(target, [c]) for c in changes]
            return next((e for e in errs if e), None)
        return err

    async def _remove(self, target: dict[str, Any], label: str) -> bool:
        args: dict[str, Any] = {"target": target}
        if target.get("scope") == "page":
            args["with_children"] = True
        res = await self._confirm_if_pending("myapp_remove", await self.call_tool("myapp_remove", args))
        err = self._is_refused(res)
        raw = res.get("raw", "") if isinstance(res, dict) else ""
        if err or (raw and not raw.startswith("Removed")):
            print(f"  · {label} non supprimé : {(err or raw)[:160]}")
            return False
        print(f"  ✓ Supprimé : {label}")
        return True

    async def _app(self) -> dict[str, Any]:
        state = await self.call_tool("myapp_get_app", {})
        return state if isinstance(state, dict) else {}

    async def _new_home_block(self, block_type: str, name: str) -> str | None:
        """Ajoute un bloc d'accueil et renvoie son id (GoodBarber peut ignorer le nom donné)."""
        before = {str(b.get("id")) for b in (await self._app()).get("home_blocks", [])}
        res = await self.call_tool("myapp_add", {"add": {"kind": "home_block", "type": block_type, "name": name}})
        if self._is_refused(res):
            self.report["warnings"].append(f"Bloc {block_type} : {self._is_refused(res)}")
            return None
        new = [b for b in (await self._app()).get("home_blocks", [])
               if str(b.get("id")) not in before and b.get("type") == block_type]
        return str(new[0]["id"]) if new else None

    async def _block_links(self, block_id: str) -> list[str]:
        info = await self.call_tool("myapp_get_app", {
            "target": {"scope": "home_block", "item": block_id, "part": "block"}, "intent": "link"})
        refs: list[str] = []
        for el in info.get("elements", []) if isinstance(info, dict) else []:
            refs += [e["ref"].split(":", 1)[1] for e in el.get("elements", []) if e.get("ref", "").startswith("link:")]
        return refs

    async def _link_slots(self, block_id: str, n: int) -> list[str]:
        """Renvoie n identifiants de liens du bloc, en ajoutant ceux qui manquent."""
        links = await self._block_links(block_id)
        while len(links) < n:
            await self.call_tool("myapp_add", {"add": {"kind": "block_link", "in": block_id}})
            again = await self._block_links(block_id)
            if len(again) == len(links):  # ajout refusé
                break
            links = again
        return links[:n]

    # ---------- étape 1 ----------
    async def apply_full_brand_identity(self, blueprint: dict[str, Any]):
        await super().apply_full_brand_identity(blueprint)
        # orchestrator.py écrit du blanc sur la couleur principale (en-tête, boutons) : illisible sur un
        # jaune ou un pastel. On relit la palette et on choisit, pour chaque fond, un texte qui contraste.
        info = await self.call_tool("myapp_get_app", {"target": {"scope": "app", "part": "palette"}, "intent": "colors"})
        cur = {o["item"]: o.get("current") for o in (info.get("options", []) if isinstance(info, dict) else [])}
        pairs = [("header.title", "header.background", _on), ("buttons.level1_text", "buttons.level1_background", _on),
                 ("button.text", "button.background", _on), ("menu.disabled", "menu.background", _muted_on)]
        changes = []
        for text, bg, pick in pairs:
            b = cur.get(bg)
            if isinstance(b, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", b) and cur.get(text) != pick(b):
                changes.append({"intent": "colors", "item": text, "detail": "color", "value": pick(b)})
        if changes:
            err = await self._change({"scope": "app", "part": "palette"}, changes)
            print(f"  {'⚠️' if err else '✓'} Contrastes corrigés : {', '.join(c['item'] for c in changes)}"
                  + (f" ({err[:120]})" if err else ""))

    # ---------- étape 0 ----------
    async def reset_app(self):
        await self._purge_contents()
        print("  Purge de la structure (pages, blocs, menu)…")
        removed: set[str] = set()
        pages = (await self._app()).get("pages", [])
        for page in sorted(pages, key=lambda p: p.get("folder") is not None):  # dossiers d'abord
            p_id, p_name = str(page.get("id") or ""), page.get("name") or ""
            if (not p_id or page.get("type") in KEEP_TYPES or p_name.lower() in PROTECTED_PAGES
                    or page.get("folder") in removed):
                continue
            if await self._remove({"scope": "page", "page": p_id}, f"page « {p_name} »"):
                removed.add(p_id)
                continue
            # Page gardée par GoodBarber : hors du menu (requête seule), puis masquée si permis.
            if page.get("in_menu"):
                err = await self._change({"scope": "page", "page": p_id},
                                         [{"intent": "order", "value": {"menu": False, "position": 99}}])
                if err:
                    self.report["warnings"].append(f"« {p_name} » reste dans le menu : {err[:200]}")
                    continue
            hidden = not await self._change({"scope": "page", "page": p_id}, [{"intent": "visibility", "value": False}])
            print(f"    → « {p_name} » gardée par GoodBarber, hors du menu{' et masquée' if hidden else ''}")

        state = await self._app()
        await self._clean_header(state)
        for blk in state.get("home_blocks", []):
            if blk.get("id"):
                await self._remove({"scope": "home_block", "item": str(blk["id"])}, f"bloc « {str(blk.get('name', '')).strip()} »")
        home_ids = {str(p.get("id")) for p in state.get("pages", []) if p.get("type") == "home"}
        for items in ((state.get("menu") or {}).get("zones") or {}).values():
            for it in items if isinstance(items, list) else []:
                if it.get("type") != "link" or str(it.get("page")) in home_ids:
                    continue
                if not await self._remove({"scope": "menu_item", "item": str(it.get("id"))}, f"menu « {it.get('label')} »"):
                    # une entrée liée à une page part avec sa page : on sort la page du menu
                    await self._change({"scope": "page", "page": str(it.get("page"))},
                                       [{"intent": "order", "value": {"menu": False, "position": 99}}])
        self.report["steps_executed"].append("reset_app")

    async def _clean_header(self, state: dict[str, Any]) -> None:
        """Actions d'en-tête héritées du modèle (panier de la boutique, recherche vers une page supprimée)."""
        pages = {str(p.get("id")): p.get("type") for p in state.get("pages", [])}
        info = await self.call_tool("myapp_get_app", {"target": {"scope": "app", "part": "header"}, "intent": "link"})
        if not isinstance(info, dict):
            return
        targets = next((o.get("current") or {} for o in info.get("options", []) if o.get("item") == "action"), {})
        for action_id, target in targets.items():
            page = str((target or {}).get("page") or "")
            if page and (page not in pages or str(pages[page]).startswith(("shop", "customer"))
                         or pages[page] == "shopping_bag"):
                await self._remove({"scope": "app", "part": "header", "element": f"action:{action_id}"},
                                   f"action d'en-tête vers la page {page}")

    async def _purge_contents(self):
        """Contenus : content_remove exige target « item » (absent de la purge d'origine, d'où des doublons)."""
        print("\n🧹 [0/5] Purge complète de l'application avant reconstruction...")
        for ctype in ("article", "event", "map", "photo"):
            n = 0
            for _ in range(50):  # 20 éléments par page de content_get
                res = await self.call_tool("content_get", {"type": ctype})
                items = res.get("items", []) if isinstance(res, dict) else res if isinstance(res, list) else []
                done = 0
                for it in items:
                    if not it.get("id"):
                        continue
                    rm = await self._confirm_if_pending("content_remove", await self.call_tool(
                        "content_remove", {"type": ctype, "target": "item", "content_id": int(it["id"])}))
                    if err := self._is_refused(rm):
                        self.report["warnings"].append(f"{ctype} {it['id']} non supprimé : {err[:200]}")
                    else:
                        done += 1
                n += done
                if not done:  # plus rien, ou tout est refusé : on ne boucle pas pour rien
                    break
            if n:
                print(f"  ✓ {n} élément(s) '{ctype}' supprimé(s)")

    # ---------- étape 2 ----------
    async def configure_socials_and_links(self, blueprint: dict[str, Any]):
        print("\n🔗 [2/4] Réseaux sociaux et liens (blocs d'accueil)...")
        cfg = blueprint.get("social_and_links", {})
        socials = [s for s in cfg.get("socials", []) if s.get("url") and s.get("type") in NETWORKS]

        if socials and (blk := await self._new_home_block("social", "Réseaux sociaux")):
            for link_id, soc in zip(await self._link_slots(blk, len(socials)), socials):
                err = await self._change({"scope": "home_block", "item": blk, "part": "block", "element": f"link:{link_id}"},
                                         [{"intent": "link", "item": "link.network", "value": NETWORKS[soc["type"]]},
                                          {"intent": "texts", "item": "link.url", "value": soc["url"]}])
                if err:
                    self.report["warnings"].append(f"Réseau {soc['name']} : {err[:200]}")
                else:
                    print(f"  ✓ {soc['name']} → {soc['url']}")
            self.report["steps_executed"].append("social_block")

        # Site, téléphone, e-mail, itinéraire : tuiles à icône d'un bloc « navigation »
        contact = blueprint.get("identity", {}).get("contact", {})
        links: list[tuple[str, str, str, dict[str, str]]] = []  # titre, description, icône, cible
        for lnk in cfg.get("external_links", []):
            if lnk.get("url"):
                links.append((lnk.get("name", "Site officiel")[:30], "Voir le site", "globe", {"url": lnk["url"]}))
        if contact.get("phone"):
            links.append(("Appeler", _pretty_phone(contact["phone"]), "phone", {"phone": contact["phone"]}))
        if contact.get("email"):
            links.append(("Écrire", "Par e-mail", "mail", {"email": contact["email"]}))
        if contact.get("address"):
            maps = "https://www.google.com/maps/search/?api=1&query=" + quote_plus(contact["address"])
            links.append(("Itinéraire", contact["address"][:40], "map", {"url": maps}))
        if links and (blk := await self._new_home_block("navigation", "Contact")):
            # modèle à icônes : le modèle par défaut (Visual) affiche une grande case grise sans image
            await self._change({"scope": "home_block", "item": blk, "part": "block"},
                               [{"intent": "layout", "value": "Grid with icon"}])
            # tuiles sur la couleur principale : icônes et textes lisibles (blanc par défaut)
            primary = blueprint.get("visual_identity", {}).get("primary_hex")
            if primary and re.fullmatch(r"#[0-9A-Fa-f]{6}", primary):
                fg = _on(primary)
                await self._change({"scope": "home_block", "item": blk, "part": "block"}, [
                    {"intent": "colors", "role": "backgrounds", "item": "cell.background", "detail": "color", "value": primary},
                    {"intent": "colors", "role": "icons", "item": "icon", "detail": "color", "value": fg},
                    {"intent": "colors", "role": "titles", "item": "link_title", "detail": "color", "value": fg},
                    {"intent": "colors", "role": "texts", "item": "link_description", "detail": "color", "value": fg}])
            for link_id, (title, desc, icon, value) in zip(await self._link_slots(blk, len(links)), links):
                target = {"scope": "home_block", "item": blk, "part": "block", "element": f"link:{link_id}"}
                err = await self._change(target, [{"intent": "link", "item": "link", "value": value},
                                                  {"intent": "texts", "item": "link.title", "value": title},
                                                  {"intent": "texts", "item": "link.description", "value": desc}])
                await self._change(target, [{"intent": "link", "item": "link.icon", "value": icon}])
                if err:
                    self.report["warnings"].append(f"Lien {title} : {err[:200]}")
                else:
                    print(f"  ✓ {title} → {next(iter(value.values()))}")
            self.report["steps_executed"].append("contact_block")

    # ---------- étape 3 ----------
    async def build_dynamic_sections_and_content(self, blueprint: dict[str, Any]):
        await super().build_dynamic_sections_and_content(blueprint)
        # Une page de contenu crée déjà son bloc d'accueil : on retire ceux ajoutés en plus.
        seen: set[str] = set()
        blocks = (await self._app()).get("home_blocks", [])
        # contenus d'abord : les blocs réseaux et contact passent en bas de l'accueil
        for blk in blocks:
            if blk.get("type") in ("social", "navigation"):
                await self._change({"scope": "home_block", "item": str(blk["id"])},
                                   [{"intent": "order", "value": {"position": len(blocks)}}])
        for blk in blocks:
            if blk.get("type") != "content" or not blk.get("page"):
                continue
            if blk["page"] in seen:
                await self._remove({"scope": "home_block", "item": str(blk["id"])}, f"bloc en double « {blk.get('name')} »")
            seen.add(blk["page"])
