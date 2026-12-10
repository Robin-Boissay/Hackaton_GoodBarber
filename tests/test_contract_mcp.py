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
