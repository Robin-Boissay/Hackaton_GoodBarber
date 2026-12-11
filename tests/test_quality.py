"""Contrôle qualité affiché après la création (tâche C) : calcul sans réseau depuis le rapport."""

from __future__ import annotations

from src.quality import quality_checks


def _report(**over) -> dict:
    rep = {
        "design_plan": {"app_name": "Corsica Ferries"},
        "verification": {"checks": [
            {"section": "articles", "page": "Actualités", "published": True, "in_menu": True, "items": 3,
             "layouts": {"list": "Enriched Classic"}},
            {"section": "photos", "page": "Galerie", "published": True, "in_menu": True, "items": 5,
             "layouts": {"list": "Visual Card"}},
            {"section": "about", "page": "À propos", "published": True, "in_menu": True, "items": None}],
            "foreign_in_menu": []},
        "published_contents": [
            {"section": "Actualités", "type": "article", "title": "Escale à Bastia", "ok": True, "image": True},
            {"section": "Actualités", "type": "article", "title": "Tarifs été", "ok": True, "image": False},
            {"section": "Galerie", "type": "photo", "title": "", "ok": True, "image": True}],
        "contrast_fixes": [{"item": "x"}], "contrast_ratios": {"text": 12.0, "text_muted": 7.1, "accent_text": 5.0},
        "human_interventions": [],
    }
    rep.update(over)
    return rep


def _by_id(rep: dict) -> dict:
    return {c["id"]: c for c in quality_checks(rep)}


def test_healthy_app_is_all_green_and_readable() -> None:
    q = _by_id(_report())
    assert {c["status"] for c in q.values()} == {"ok"}
    assert set(q) == {"sections", "published", "images", "contrast", "titles", "leftovers"}
    assert "1 contenu sans photo pertinente est présenté sans grande zone d'image" in q["images"]["detail"]


def test_problems_become_clear_warnings() -> None:
    rep = _report()
    rep["verification"]["checks"][0]["layouts"] = {"list": "Une Grid Visual"}  # image vide dans un gabarit visuel
    rep["verification"]["checks"][1]["items"] = 0
    rep["verification"]["foreign_in_menu"] = ["Cart", "My account"]
    rep["published_contents"][0].update(title="Mentions légales - Corsica Ferries", ok=False)
    rep["contrast_ratios"]["text"] = 3.1
    q = _by_id(rep)
    assert all(q[k]["status"] == "warn" for k in ("sections", "published", "images", "contrast", "titles", "leftovers"))
    assert "Galerie" in q["sections"]["detail"] and "Cart" in q["leftovers"]["detail"]
    assert "Une Grid Visual" in q["images"]["detail"]


def test_old_reports_only_show_what_can_be_checked() -> None:
    rep = _report(contrast_fixes=None)
    del rep["verification"]["foreign_in_menu"]
    for p in rep["published_contents"]:
        p.pop("image")
    rep.pop("contrast_ratios"); rep.pop("contrast_fixes")
    assert set(_by_id(rep)) == {"sections", "published", "titles"}
    assert quality_checks({}) == []
