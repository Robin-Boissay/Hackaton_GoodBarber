"""L'export doit respecter strictement le contrat de l'équipe (contracts/mcp_example.json)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.adapters.goodbarber_export import blueprint_to_goodbarber_payload, validate_against_contract
from src.models.collected import CollectedBundle, CollectedSource, ExtractedPage, OpenDataRecord, RSSItem
from src.models.input import InputQuery
from src.models.mcp_contract import McpPayload
from src.pipeline import run_data_pipeline

EXAMPLE = Path(__file__).resolve().parents[1] / "contracts" / "mcp_example.json"


def test_team_example_validates_once_placeholders_are_filled() -> None:
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    with pytest.raises(ValidationError):  # l'exemple contient des explications à la place des valeurs
        McpPayload.model_validate(data)
    data["identity"].update(app_name="Nom de l'app", sector="restaurant")
    McpPayload.model_validate(data)


def _bundle(sole_trader_address: bool = False) -> CollectedBundle:
    return CollectedBundle(
        query_label="U Caffè",
        primary_website="https://ucaffe.example",
        sources=[CollectedSource(url="https://ucaffe.example", category="website", status="ok")],
        pages=[ExtractedPage(url="https://ucaffe.example", title="U Caffè", meta_description="Café à Corte.",
                             css_colors=["#A33B20", "#F2C14E"], paragraphs=["Cuisine corse."],
                             images=["https://ucaffe.example/salle.jpg"])],
        rss_items=[RSSItem(title="Nouvelle carte d'hiver", summary="Plats de saison.",
                           link="https://ucaffe.example/carte", published_iso="2026-12-01",
                           source_url="https://ucaffe.example/feed")],
        open_data=[OpenDataRecord(source_name="SIRENE", source_url="https://recherche-entreprises.api.gouv.fr/x",
                                  category="open_data_sirene", summary="U CAFFE",
                                  structured_data={"activite_principale": "56.10A"})],
        addresses=[] if sole_trader_address else ["Cours Paoli, 20250 Corte"],
        coordinates=None if sole_trader_address else {"lat": 42.3065, "lng": 9.1503},
        images=["https://ucaffe.example/salle.jpg"],
    )


@pytest.mark.asyncio
async def test_export_is_strictly_valid() -> None:
    bp, bundle, _ = await run_data_pipeline(InputQuery(name="U Caffè"), offline_bundle=_bundle())
    assert bp.entity_type == "entreprise"  # code NAF 56.10A
    warnings: list[str] = []
    payload = blueprint_to_goodbarber_payload(bp, bundle, warnings=warnings)
    report = validate_against_contract(payload)
    assert report["ok"], report["errors"]
    data = payload.model_dump(exclude_none=True)
    assert data["contents"]["articles"][0]["date"].endswith(("+01:00", "+02:00"))  # date avec fuseau
    assert all("provenance" not in b for a in data["contents"]["articles"] for b in a["blocks"])


@pytest.mark.asyncio
async def test_place_without_address_is_skipped_not_invented() -> None:
    bp, bundle, _ = await run_data_pipeline(InputQuery(name="U Caffè"), offline_bundle=_bundle(True))
    bp.contact["address"] = None
    warnings: list[str] = []
    payload = blueprint_to_goodbarber_payload(bp, bundle, warnings=warnings)
    assert payload.contents.places == []
    has_map = any(s.section_type in ("map", "contact") and s.items for s in bp.sections)
    assert not has_map or any("on n'en invente pas" in w for w in warnings)
    assert validate_against_contract(payload)["ok"]


@pytest.mark.asyncio
async def test_payload_is_clean_for_an_app() -> None:
    from src.adapters.goodbarber_export import _slugify, _title_from_url
    bundle = _bundle()
    bundle.open_data[0].summary = "CHRISTOPHE MELCHERS — entreprise individuelle, code NAF 93.19Z, 20240 Solaro."
    bundle.sources.append(CollectedSource(url="https://instagram.com/x", category="social", label="instagram",
                                          status="ok", items=7))
    bundle.images = ["https://ucaffe.example/img/batiment-guelfucci-300x400.jpg"]
    bp, bundle, _ = await run_data_pipeline(InputQuery(name="U Caffè"), offline_bundle=bundle)
    bp.activity_summary = bundle.open_data[0].summary  # cas réel : résumé = fiche SIRENE
    data = blueprint_to_goodbarber_payload(bp, bundle).model_dump(exclude_none=True)
    about = " ".join(b["text"] for b in data["identity"]["about_blocks"])
    assert "MELCHERS" not in about and "NAF" not in about  # fiche technique hors de la page « À propos »
    assert {"type": "instagram", "target": "https://instagram.com/x", "status": "success",
            "items_extracted": 7} in data["telemetry"]["sources_consulted"]
    assert data["contents"]["photos"][0]["title"] == "Batiment guelfucci"
    assert _slugify("A Muvrella Randonnées") == "a_muvrella_randonnees"
    assert _title_from_url("https://x/a3f9c2d1e8.jpg") is None


def test_v110_reference_payload_and_from_scraping_convert() -> None:
    """Un payload v1.1.0 complet (null explicites, design_overrides._aide, brand_colors vide) passe le contrat strict."""
    from src.deployer.from_scraping import convert
    from src.models.goodbarber_payload import GoodBarberPayload

    sample = {
        "schema_version": "1.1.0",
        "execution_id": "run_20261210_chez_papa_corte",
        "identity": {
            "app_name": "Chez Papa Corte",
            "sector": "restaurant",
            "tagline": None,
            "website": None,
            "contact": {"address": None, "phone": None, "email": None, "opening_hours": None},
            "about_blocks": [{"kind": "text", "text": "<p>Restaurant à Corte.</p>", "provenance": "ai_generated"}],
        },
        "visual_identity": {
            "source": "logo : page Facebook ; couleurs : proposées (pas de site web)",
            "logo_url": "https://exemple.fr/logo.jpg",
            "primary_hex": "#0F4C5C",
            "secondary_hex": "#E36414",
            "background_hex": None,
            "surface_hex": None,
            "text_primary_hex": None,
            "text_secondary_hex": None,
            "link_hex": None,
            "header": {"background_hex": None, "text_hex": None, "font_weight": None},
            "buttons": {"background_hex": None, "text_hex": None, "radius_px": None},
            "fonts": {"title": None, "title_weight": None, "body": None},
            "brand_colors": [],
        },
        "design_brief": None,
        "design_overrides": {
            "_aide": "Choix imposés (optionnel, null = automatique). Priorité : ce bloc > visual_identity (collecte) > Gemini. Valeurs : python ai_app_builder.py --list-styles",
            "ui_preset": None,
            "corner_radius": None,
            "app_name": None,
            "tagline": None,
            "about_title": None,
            "home_intro_title": None,
            "home_intro_text": None,
            "style_register": None,
            "menu_type": None,
            "menu_style": None,
            "header_layout": None,
            "button_shape": None,
            "palette": {"primary": None, "accent": None, "background": None, "surface": None, "text": None, "text_muted": None},
            "fonts": {"title": None, "title_weight": None, "body": None},
            "sections_order": None,
            "sections": {
                "articles": {"title": None, "icon": None, "show_on_home": None, "home_title": None, "list_template": None, "item_template": None, "home_template": None},
                "places": {"title": None, "icon": None, "show_on_home": None, "home_title": None, "list_template": None, "item_template": None, "home_template": None},
                "photos": {"title": None, "icon": None, "show_on_home": None, "home_title": None, "list_template": None, "item_template": None, "home_template": None},
            },
        },
        "contents": {
            "articles": [
                {
                    "title": "Bienvenue chez Papa",
                    "summary": "Bienvenue sur l'application mobile de Chez Papa Corte",
                    "date": "2026-12-10T17:22:58+01:00",
                    "provenance": "ai_generated",
                    "source_url": "saisie utilisateur",
                    "blocks": [{"kind": "text", "text": "<p>Découvrez notre restaurant.</p>"}],
                }
            ],
            "events": [],
            "places": [
                {
                    "title": "Nous trouver — Chez Papa Corte",
                    "summary": "Votre restaurant à Corte",
                    "address": "PIETRA SILICA 20250 CORTE",
                    "latitude": 42.29368,
                    "longitude": 9.15873,
                    "phone": "+33 6 43 55 92 34",
                    "pin_color": "#0F4C5C",
                    "provenance": "collected",
                    "source_url": "gemini://extract/gemini-3.5-flash-lite",
                    "blocks": [{"kind": "text", "text": "<p>Adresse : PIETRA SILICA 20250 CORTE</p>"}],
                }
            ],
            "photos": [
                {
                    "image": "data:image/jpeg;base64,/9j/4AAQSkZJRg==",
                    "title": "Plat du jour",
                    "description": "Visuel collecté pour Chez Papa Corte.",
                    "provenance": "collected",
                }
            ],
        },
        "telemetry": {
            "sources_consulted": [{"type": "facebook", "target": "https://www.facebook.com/chezpapacorte", "status": "success", "items_extracted": 2}],
            "timings_seconds": {"collection": 1.9},
            "llm_usage": {"model": "gemini-3.5-flash-lite", "prompt_tokens": 100, "completion_tokens": 50, "estimated_cost_usd": 0.001},
        },
    }

    McpPayload.model_validate(sample)
    gb = GoodBarberPayload.model_validate(sample)
    assert gb.to_mcp_dict() == sample
    assert validate_against_contract(gb)["ok"]

    converted, _ = convert(gb.to_mcp_dict(), {"visual_identity": {}, "sections": []})
    assert converted["identity"]["app_name"] == "Chez Papa Corte"
    assert converted["visual_identity"]["primary_hex"] == "#0F4C5C"
    assert converted["visual_identity"]["secondary_hex"] == "#E36414"


@pytest.mark.asyncio
async def test_export_keeps_every_social_network() -> None:
    """YouTube, TikTok, X… arrivent jusqu'au constructeur (bloc « Suivez-nous »), un lien par réseau."""
    bundle = _bundle()
    bundle.social_links = {"instagram": "https://www.instagram.com/ucaffe", "youtube": "https://www.youtube.com/@ucaffe",
                           "tiktok": "https://www.tiktok.com/@ucaffe", "x": "https://x.com/ucaffe",
                           "twitter": "https://twitter.com/ucaffe", "facebook": ""}
    bp, bundle, _ = await run_data_pipeline(InputQuery(name="U Caffè"), offline_bundle=bundle)
    payload = blueprint_to_goodbarber_payload(bp, bundle)
    assert validate_against_contract(payload)["ok"]
    links = payload.to_mcp_dict()["identity"]["social_links"]
    names = [s["name"] for s in links]
    assert {"Instagram", "YouTube", "TikTok", "X"} <= set(names)
    assert len(names) == len(set(names))  # x + twitter : un seul « X »
    assert all(s["url"].startswith("https://") for s in links)


def test_legacy_chain_keeps_tiktok_and_youtube() -> None:
    from src.deployer.from_scraping import convert

    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    data["identity"].update(app_name="U Caffè", sector="restaurant")
    out, notes = convert(data, {"visual_identity": {}, "sections": [], "social_links": {
        "tiktok": "https://www.tiktok.com/@ucaffe", "youtube": "https://www.youtube.com/@ucaffe"}})
    links = out["social_and_links"]
    assert {"type": "tiktok_link", "name": "TikTok", "url": "https://www.tiktok.com/@ucaffe"} in links["socials"]
    yt = [l for l in links["external_links"] if l["url"] == "https://www.youtube.com/@ucaffe"]
    assert yt and yt[0]["name"] == "Chaîne YouTube" and yt[0]["description"] == "Voir sur YouTube"
    assert not any("non repris" in n for n in notes)


def test_export_titles_match_the_app() -> None:
    """Le JSON exporté (et donc l'interface) porte déjà les titres que l'app affichera."""
    from src.adapters.goodbarber_export import _readable_titles
    from src.models.goodbarber_payload import GoodBarberArticle, GoodBarberPlace

    arts = [GoodBarberArticle(title=t, provenance="collected") for t in
            ("Mentions légales - U Caffè", "Carte d'hiver - U Caffè", "CARTE D'HIVER", "Soirée jazz")]
    place = GoodBarberPlace(title="Nous trouver — U Caffè", address="Cours Paoli, Corte", latitude=42.3, longitude=9.15,
                            provenance="collected")
    warnings: list[str] = []
    out = _readable_titles(arts, [place], [], "U Caffè", warnings)
    assert [a.title for a in out] == ["Carte d'hiver", "Soirée jazz"]
    assert place.title == "Nous trouver"
    assert warnings and "écarté" in warnings[0]
