"""Passerelle MCP GoodBarber : appels outillés, lecture des refus, découpage et reprise automatiques.

Le serveur MCP GoodBarber répond soit en JSON, soit par un texte de la forme
``Refused (code): message Details: {...} Next step: ...``. Cette classe normalise ces
réponses en ``ToolResult`` et applique les règles du serveur (un changement d'image seul
dans son appel, 20 changements maximum, etc.) pour que l'orchestrateur n'ait pas à le faire.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

# Changements qui doivent partir seuls dans leur appel myapp_change (règle du serveur).
_ALONE_INTENTS = {"images", "logo", "copy_design", "app_style", "menu_type", "look"}
_REFUSAL_RE = re.compile(r"^Refused \((?P<code>[a-z_]+)\):\s*(?P<msg>.*)", re.S)


@dataclass
class ToolResult:
    ok: bool
    data: Any = None
    text: str = ""
    code: str | None = None
    details: dict[str, Any] | None = None

    @property
    def message(self) -> str:
        return self.text.split("Details:")[0].strip()[:300]


def _parse(text: str) -> ToolResult:
    m = _REFUSAL_RE.match(text.strip())
    if m:
        details = None
        idx = text.find("Details: ")
        if idx >= 0:
            try:
                details, _ = json.JSONDecoder().raw_decode(text[idx + len("Details: "):])
            except json.JSONDecodeError:
                details = None
        return ToolResult(False, None, text, m.group("code"), details)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Le serveur peut préfixer le JSON d'un avertissement (« Next step: Changed outside… »).
        data = None
        for m in re.finditer(r"^[\[{]", text, re.M):
            try:
                data, _ = json.JSONDecoder().raw_decode(text[m.start():])
                break
            except json.JSONDecodeError:
                continue
        if data is None:
            return ToolResult(True, {"raw": text}, text)
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        err = data["error"]
        return ToolResult(False, data, text, err.get("code", "error"), err)
    return ToolResult(True, data, text)


@dataclass
class GBMCP:
    client: Any
    pause: float = 0.05
    trace: list[dict[str, Any]] = field(default_factory=list)
    refusals: list[dict[str, Any]] = field(default_factory=list)
    _opt_cache: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    # ------------------------------------------------------------------ appels bruts
    async def call(self, tool: str, args: dict[str, Any], *, quiet: bool = False) -> ToolResult:
        await asyncio.sleep(self.pause)
        t0 = time.perf_counter()
        try:
            res = await self.client.call_tool(tool, args)
            text = res.content[0].text if getattr(res, "content", None) else str(res)
        except Exception as exc:  # transport / protocole
            text = f"Refused (transport_error): {exc}"
        result = _parse(text)
        self.trace.append({
            "tool": tool,
            "args": _shrink(args),
            "ok": result.ok,
            "code": result.code,
            "ms": round((time.perf_counter() - t0) * 1000),
            "result_preview": text[:400],
        })
        if not result.ok:
            self.refusals.append({"tool": tool, "args": _shrink(args), "code": result.code, "message": result.message})
            if not quiet:
                print(f"    ⚠ {tool} refusé ({result.code}) : {result.message[:160]}")
        return result

    # ------------------------------------------------------------------ lecture
    async def app_state(self) -> dict[str, Any]:
        r = await self.call("myapp_get_app", {})
        return r.data if r.ok and isinstance(r.data, dict) else {}

    async def options(self, target: dict[str, Any], intent: str | None = None, *, fresh: bool = False) -> list[dict[str, Any]]:
        """Adresses modifiables d'une cible (``options`` de myapp_get_app)."""
        key = json.dumps([target, intent], sort_keys=True, ensure_ascii=False)
        if not fresh and key in self._opt_cache:
            return self._opt_cache[key]
        args: dict[str, Any] = {"target": target}
        if intent:
            args["intent"] = intent
        r = await self.call("myapp_get_app", args, quiet=True)
        opts = r.data.get("options", []) if r.ok and isinstance(r.data, dict) else []
        self._opt_cache[key] = opts
        return opts

    def forget(self, target: dict[str, Any] | None = None) -> None:
        if target is None:
            self._opt_cache.clear()
            return
        prefix = json.dumps([target], sort_keys=True, ensure_ascii=False)[:-1]
        for k in [k for k in self._opt_cache if k.startswith(prefix)]:
            del self._opt_cache[k]

    # ------------------------------------------------------------------ écriture
    async def change(self, target: dict[str, Any], changes: list[dict[str, Any]], label: str = "") -> int:
        """Applique des changements ; découpe et reprend un par un en cas de refus. Retourne le nb appliqué."""
        changes = [c for c in changes if c is not None]
        if not changes:
            return 0
        # Interrupteurs à envoyer avant les réglages qui en dépendent (ex. custom_margins puis les marges)
        # (margins.default_enabled : sinon les marges sont refusées en « margins_disabled »)
        switches = [c for c in changes if str(c.get("item", "")).endswith(("custom_margins", "default_enabled"))]
        alone = [c for c in changes if c.get("intent") in _ALONE_INTENTS and c not in switches]
        batch = [c for c in changes if c.get("intent") not in _ALONE_INTENTS and c not in switches]
        applied = 0
        for c in switches:
            applied += await self._send(target, [c], label)
        for c in alone:
            applied += await self._send(target, [c], label)
        for i in range(0, len(batch), 20):
            applied += await self._send(target, batch[i:i + 20], label)
        self.forget(target)
        return applied

    async def _send(self, target: dict[str, Any], changes: list[dict[str, Any]], label: str) -> int:
        r = await self.call("myapp_change", {"target": target, "changes": changes}, quiet=len(changes) > 1)
        if r.ok:
            return len(changes)
        if len(changes) == 1:
            return 0
        if r.code == "separate_request" and r.details and isinstance(r.details.get("split"), list):
            groups = r.details["split"]
            done = 0
            for g in groups:
                done += await self._send(target, [changes[i] for i in g if i < len(changes)], label)
            return done
        # Un élément invalide fait échouer tout le lot : on rejoue un par un et on garde ce qui passe.
        done = 0
        for c in changes:
            done += await self._send(target, [c], label)
        return done

    async def add(self, add: dict[str, Any]) -> ToolResult:
        return await self.call("myapp_add", {"add": add})

    async def remove(self, target: dict[str, Any], **extra: Any) -> ToolResult:
        return await self.call("myapp_remove", {"target": target, **extra})


def _shrink(obj: Any) -> Any:
    """Réduit les data URI / textes énormes pour garder une trace lisible."""
    if isinstance(obj, str):
        if obj.startswith("data:") and len(obj) > 120:
            return obj[:60] + f"...<{len(obj)} car.>"
        return obj if len(obj) <= 600 else obj[:600] + "…"
    if isinstance(obj, list):
        return [_shrink(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _shrink(v) for k, v in obj.items()}
    return obj
