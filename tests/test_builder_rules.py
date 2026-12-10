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
