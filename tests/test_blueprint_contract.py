"""Tests du contrat AppBlueprint, de la séparation Collecté vs Généré et du pipeline complet hors-ligne."""

from __future__ import annotations

from pathlib import Path
import pytest
from pydantic import ValidationError

from src.models.blueprint import Provenance
from src.models.collected import (
    CollectedBundle,
    CollectedSource,
    EventRecord,
    ExtractedPage,
    OpenDataRecord,
    RSSItem,
)
from src.models.input import InputQuery
from src.pipeline import run_data_pipeline


def test_provenance_collected_requires_source_urls() -> None:
    with pytest.raises(ValidationError):
        Provenance(origin="collected", source_urls=[])

    ok = Provenance(origin="collected", source_urls=["https://example.org"])
    assert ok.origin == "collected"


def test_input_query_requires_at_least_one_field() -> None:
    with pytest.raises(ValidationError):
        InputQuery()


@pytest.mark.asyncio
async def test_full_offline_pipeline_and_report(tmp_path: Path) -> None:
    query = InputQuery(
        name="Ville de Corte",
        description="Commune historique et universitaire en Haute-Corse.",
        urls=["https://www.mairie-corte.fr"],
        entity_type_hint="collectivite",
    )
    bundle = CollectedBundle(
        query_label="Ville de Corte",
        primary_website="https://www.mairie-corte.fr",
        sources=[
            CollectedSource(url="https://www.mairie-corte.fr", category="website", status="ok"),
            CollectedSource(url="https://fr.wikipedia.org/wiki/Corte", category="wikipedia", status="ok"),
            CollectedSource(url="https://broken.example.org", category="press", status="failed", error="timeout"),
        ],
        pages=[
            ExtractedPage(
                url="https://www.mairie-corte.fr",
                title="Ville de Corte — Site officiel",
                meta_description="Toutes les actualités et démarches de la Ville de Corte.",
                css_colors=["#1B4965", "#E36414"],
                paragraphs=["Corte est la capitale historique et culturelle de la Corse, au cœur de l'île."],
                emails=["contact@mairie-corte.fr"],
                phones=["04 95 46 24 10"],
                social_links={"facebook": "https://facebook.com/villedecorte"},
            )
        ],
        rss_items=[
            RSSItem(
                title="Marché de Noël à Corte",
                summary="Rendez-vous sur le Cours Paoli ce week-end.",
                link="https://www.mairie-corte.fr/actu/marche-noel",
                source_url="https://www.mairie-corte.fr/feed",
            )
        ],
        events=[
            EventRecord(
                name="Concert de Noël",
                description="Concert traditionnel à l'église de l'Annonciation.",
                start_date="2026-12-18T19:00:00+01:00",
                location_name="Église de l'Annonciation",
                source_url="https://www.mairie-corte.fr/agenda",
            )
        ],
        open_data=[
            OpenDataRecord(
                source_name="Wikipedia (FR)",
                source_url="https://fr.wikipedia.org/wiki/Corte",
                category="wikipedia",
                summary="Corte (Corti en corse) est une commune française située dans la circonscription départementale de la Haute-Corse.",
                structured_data={"lat": 42.3094, "lng": 9.1490},
            )
        ],
        social_links={"facebook": "https://facebook.com/villedecorte"},
        contact_emails=["contact@mairie-corte.fr"],
        contact_phones=["04 95 46 24 10"],
        addresses=["21 Cours Paoli, 20250 Corte"],
        coordinates={"lat": 42.3094, "lng": 9.1490},
        css_colors=["#1B4965", "#E36414"],
    )

    out_json = tmp_path / "blueprint.json"
    out_md = tmp_path / "SYNTHESE_RUN.md"

    blueprint, _, report_md = await run_data_pipeline(
        query,
        offline_bundle=bundle,
        out_json_path=out_json,
        out_report_path=out_md,
    )

    assert out_json.exists()
    assert out_md.exists()
    assert blueprint.app_name == "Ville de Corte"
    assert blueprint.entity_type == "collectivite"
    assert blueprint.visual_identity.primary_color == "#1B4965"
    assert blueprint.visual_identity.provenance.origin == "collected"
    assert blueprint.metrics.collected_items_count >= 4
    assert blueprint.metrics.generated_items_count >= 1
    assert len(blueprint.metrics.sources_succeeded) == 2
    assert len(blueprint.metrics.sources_failed) == 1
    assert blueprint.metrics.data_richness == "rich"
    assert "Distinction Collecté vs Généré" in report_md
    assert "Coût estimé par génération" in report_md


@pytest.mark.asyncio
async def test_cold_start_starter_kit_mode(tmp_path: Path) -> None:
    query = InputQuery(
        name="Boulangerie U Fornu",
        description="Boulangerie artisanale de village qui démarre sans site web.",
        entity_type_hint="entreprise",
    )
    empty_bundle = CollectedBundle(query_label="Boulangerie U Fornu")
    out_gb = tmp_path / "cold_start_gb.json"

    blueprint, _, report_md = await run_data_pipeline(
        query,
        offline_bundle=empty_bundle,
        out_goodbarber_path=out_gb,
    )

    assert blueprint.metrics.data_richness == "empty"
    assert blueprint.metrics.collected_items_count == 0
    assert blueprint.metrics.generated_items_count >= 3
    assert blueprint.visual_identity.logo_url is not None
    assert "ui-avatars.com" in blueprint.visual_identity.logo_url
    assert len(blueprint.metrics.recommended_human_questions) >= 2
    assert any(s.id == "starter_articles" for s in blueprint.sections)
    assert out_gb.exists()
    assert "Points de validation humaine recommandés" in report_md
