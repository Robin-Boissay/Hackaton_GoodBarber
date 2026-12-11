"""Règles du constructeur qui priment sur le template d'app (sans réseau)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "deployer"))

from ai_app_builder import AppBuilder  # noqa: E402
from design_director import _with_template  # noqa: E402


def _layout(json_templates: dict | None = None) -> dict:
    return _with_template({"templates": json_templates or {}}, {"app_template": "contenu"})


def test_template_values_yield_to_builder_rules() -> None:
    b = SimpleNamespace(layout=_layout())
    forced = lambda key, field, mode="visual": AppBuilder.forced(b, key, field, mode)  # noqa: E731
    assert forced("places", "list_template") is None            # « Visual » cacherait la carte
    assert forced("places", "home_template", "text") == "MapView"  # la carte d'accueil reste
    assert forced("articles", "list_template", "mixed") is None  # pas de grande image pour des contenus sans image
    assert forced("articles", "home_template", "visual") == "Slideshow"


def test_json_overrides_still_win() -> None:
    b = SimpleNamespace(layout=_layout({"places": {"list_template": "Visual"}, "articles": {"list_template": "Visual Card"}}))
    assert AppBuilder.forced(b, "places", "list_template", "text") == "Visual"
    assert AppBuilder.forced(b, "articles", "list_template", "mixed") == "Visual Card"


def test_gather_limited_keeps_order_and_caps_parallel_calls() -> None:
    import asyncio

    from ai_app_builder import gather_limited

    live = {"now": 0, "max": 0}

    async def job(i: int) -> int:
        live["now"] += 1
        live["max"] = max(live["max"], live["now"])
        await asyncio.sleep(0.01 * (5 - i % 5))  # finissent dans le désordre
        live["now"] -= 1
        return i

    assert asyncio.run(gather_limited([job(i) for i in range(10)], 3)) == list(range(10))
    assert live["max"] == 3


def test_switches_are_sent_alone_and_first() -> None:
    import asyncio

    from gb_mcp import GBMCP

    sent: list[list[dict]] = []

    class FakeClient:
        async def call_tool(self, tool, args):
            sent.append(args["changes"])
            return type("R", (), {"content": [type("C", (), {"text": "{}"})()]})()

    gb = GBMCP(FakeClient(), pause=0)
    asyncio.run(gb.change({"scope": "app", "part": "spacing"}, [
        {"intent": "style", "item": "widgets_margins.mobile.left", "value": 16},
        {"intent": "style", "item": "margins.default_enabled", "value": True}]))
    assert sent[0] == [{"intent": "style", "item": "margins.default_enabled", "value": True}]
    assert sent[1] == [{"intent": "style", "item": "widgets_margins.mobile.left", "value": 16}]


class _FakeGB:
    """Imite GBMCP : état de l'app, options par cible, journal des changements."""

    def __init__(self, state=None, options=None):
        self.state, self.opts, self.changes = state or {}, options or [], []

    async def app_state(self):
        return self.state

    async def options(self, target, intent=None, *, fresh=False):
        return [o for o in self.opts if intent is None or o.get("intent", intent) == intent]

    async def change(self, target, changes, label=""):
        self.changes.append((target, changes))
        return len(changes)


def test_more_tab_gets_a_french_label() -> None:
    import asyncio

    gb = _FakeGB(state={"menu": {"zones": {"main": [{"id": "1", "type": "link"}, {"id": "otherMenu", "type": "more_tab"}]}}})
    n = asyncio.run(AppBuilder._label_more_tab(SimpleNamespace(gb=gb)))
    assert n == 1
    assert gb.changes == [({"scope": "menu_item", "item": "otherMenu"},
                           [{"intent": "texts", "item": "item.title", "value": "Plus"}])]


def test_overlay_templates_get_light_text_and_a_bottom_gradient() -> None:
    """Fusion avec dev (image_qa) : la version du collègue est gardée ; on vérifie son contrat."""
    import asyncio

    opts = [{"intent": "layout", "item": "layout", "current": "Slideshow"},
            {"intent": "colors", "role": "titles", "item": "title", "detail": "color", "current": "#232215"},
            {"intent": "colors", "role": "titles", "item": "header", "detail": "color", "current": "#736A00"},
            {"intent": "colors", "role": "texts", "item": "info_above", "detail": "color", "current": "#4B5563"},
            {"intent": "style", "item": "image_effect.type", "current": "Opacity"}]
    gb = _FakeGB(options=opts)
    blk = {"scope": "home_block", "item": "9", "part": "block"}
    b = SimpleNamespace(gb=gb, styled={}, overlay=set())
    b._apply = lambda *a, **k: AppBuilder._apply(b, *a, **k)
    asyncio.run(AppBuilder._overlay_text(b, blk))
    sent = {c["item"]: c["value"] for _, chs in gb.changes for c in chs}
    assert sent["title"] == "#FFFFFF" and sent["info_above"] == "#FFFFFF" and "header" not in sent
    assert sent["image_effect.type"] == "Gradient" and b.overlay  # sorti de l'audit de contraste

    gb2 = _FakeGB(options=[dict(opts[0], current="Visual Cards")] + opts[1:])
    b2 = SimpleNamespace(gb=gb2, styled={}, overlay=set())
    b2._apply = lambda *a, **k: AppBuilder._apply(b2, *a, **k)
    assert asyncio.run(AppBuilder._overlay_text(b2, blk)) == 0 and not gb2.changes
