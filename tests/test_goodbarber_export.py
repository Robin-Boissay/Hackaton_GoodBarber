"""Tests de conformité stricte avec le contrat JSON du binôme GoodBarber (MCP / API)."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from src.adapters.goodbarber_export import blueprint_to_goodbarber_payload
from src.models.collected import (
    CollectedBundle,
    CollectedSource,
    EventRecord,
    ExtractedPage,
    OpenDataRecord,
    RSSItem,
)
from src.models.goodbarber_payload import GoodBarberPayload
from src.models.input import InputQuery
from src.pipeline import run_data_pipeline


@pytest.mark.asyncio
async def test_goodbarber_payload_matches_exact_contract(tmp_path: Path) -> None:
    query = InputQuery(
        name="Ville de Corte — Capitale Historique",
        description="Commune de Corte en Haute-Corse.",
        urls=["https://www.mairie-corte.fr"],
    )
    bundle = CollectedBundle(
        query_label="Ville de Corte — Capitale Historique",
        primary_website="https://www.mairie-corte.fr",
        sources=[
            CollectedSource(url="https://www.mairie-corte.fr", category="website", status="ok"),
            CollectedSource(url="https://fr.wikipedia.org/wiki/Corte", category="wikipedia", status="ok"),
        ],
        pages=[
            ExtractedPage(
                url="https://www.mairie-corte.fr",
                title="Mairie de Corte",
                meta_description="Site officiel de la Ville de Corte.",
                css_colors=["#1E3A8A", "#D97706"],
                logo_candidates=["https://www.mairie-corte.fr/logo.png"],
                paragraphs=["Corte est une commune dynamique de Haute-Corse."],
                images=["https://www.mairie-corte.fr/galerie-1.jpg"],
            )
        ],
        rss_items=[
            RSSItem(
                title="Conseil municipal de décembre",
                summary="Ordre du jour du prochain conseil.",
                link="https://www.mairie-corte.fr/actu/conseil",
                published_iso="Thu, 10 Dec 2026 09:00:00 +0100",
                image_url="https://www.mairie-corte.fr/photo.jpg",
                source_url="https://www.mairie-corte.fr/feed",
            )
        ],
        events=[
            EventRecord(
                name="Marché de Noël",
                description="Artisans locaux sur le Cours Paoli.",
                start_date="2026-12-19T09:30:00+01:00",
                address="Cours Paoli, 20250 Corte",
                source_url="https://www.mairie-corte.fr/agenda",
            )
        ],
        open_data=[
            OpenDataRecord(
                source_name="API Recherche d'entreprises (data.gouv.fr)",
                source_url="https://recherche-entreprises.api.gouv.fr/search?q=Corte",
                category="open_data_sirene",
                summary="Association homonyme",
                structured_data={"est_association": True},
            )
        ],
        addresses=["21 Cours Paoli, 20250 Corte"],
        coordinates={"lat": 42.3065, "lng": 9.1503},
        contact_phones=["+33 4 95 46 24 10"],
        logo_candidates=["https://www.mairie-corte.fr/logo.png"],
        css_colors=["#1E3A8A", "#D97706"],
        images=["https://www.mairie-corte.fr/galerie-1.jpg"],
    )

    out_gb = tmp_path / "goodbarber_payload.json"
    blueprint, out_bundle, _ = await run_data_pipeline(
        query,
        offline_bundle=bundle,
        out_goodbarber_path=out_gb,
    )

    # 1. Vérifier que "Ville de Corte" reste bien collectivité malgré l'homonyme SIRENE association
    assert blueprint.entity_type == "collectivite"

    # 2. Vérifier le fichier JSON exporté au format exact binôme 2
    assert out_gb.exists()
    raw = json.loads(out_gb.read_text(encoding="utf-8"))
    payload = GoodBarberPayload.model_validate(raw)

    assert payload.schema_version == "1.1.0"
    assert payload.execution_id.startswith("run_")
    assert len(payload.identity.app_name) <= 30
    assert payload.identity.sector == "collectivite_tourisme"
    assert payload.identity.website == "https://www.mairie-corte.fr"
    assert payload.identity.contact.address == "21 Cours Paoli, 20250 Corte"
    assert payload.identity.contact.phone == "+33 4 95 46 24 10"
    assert "opening_hours" in raw["identity"]["contact"]
    assert payload.identity.about_blocks[0].text.startswith("<p>")

    assert payload.visual_identity.source
    assert payload.visual_identity.primary_hex == "#1E3A8A"
    assert payload.visual_identity.secondary_hex == "#D97706"
    assert payload.visual_identity.background_hex is not None
    assert payload.visual_identity.surface_hex is not None
    assert payload.visual_identity.text_primary_hex is not None
    assert payload.visual_identity.text_secondary_hex is not None
    assert payload.visual_identity.link_hex is not None
    assert len(payload.visual_identity.brand_colors) == 5
    assert payload.visual_identity.brand_colors[0] == "#1E3A8A"
    assert payload.visual_identity.brand_colors[1] == "#D97706"
    assert payload.visual_identity.logo_url == "https://www.mairie-corte.fr/logo.png"
    assert set(raw["visual_identity"]["header"].keys()) == {"background_hex", "text_hex", "font_weight"}
    assert set(raw["visual_identity"]["buttons"].keys()) == {"background_hex", "text_hex", "radius_px"}
    assert set(raw["visual_identity"]["fonts"].keys()) == {"title", "title_weight", "body"}

    assert "design_brief" in raw and raw["design_brief"] is None
    assert raw["design_overrides"]["_aide"].startswith("Choix imposés")
    assert set(raw["design_overrides"]["palette"].keys()) == {"primary", "accent", "background", "surface", "text", "text_muted"}
    assert set(raw["design_overrides"]["fonts"].keys()) == {"title", "title_weight", "body"}
    assert set(raw["design_overrides"]["sections"].keys()) == {"articles", "events", "places", "photos"}

    assert len(payload.contents.articles) >= 1
    assert any(a.provenance == "collected" and a.source_url for a in payload.contents.articles)
    assert len(payload.contents.events) == 1
    assert payload.contents.events[0].latitude == 42.3065
    assert len(payload.contents.places) == 1
    assert payload.contents.places[0].pin_color == "#1E3A8A"
    assert len(payload.contents.photos) == 1

    assert len(payload.telemetry.sources_consulted) == 2
    assert "collection" in payload.telemetry.timings_seconds
    assert payload.telemetry.llm_usage.model == "heuristic-fallback"
