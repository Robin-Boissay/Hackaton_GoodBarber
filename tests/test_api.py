"""Tests des endpoints FastAPI (health, presets, schema, discover, UI HTML)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from src import api as api_mod
from src.api import app
from src.models.collected import CollectedSource, OpenDataRecord

client = TestClient(app)


def test_health_and_ui() -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}

    ui = client.get("/")
    assert ui.status_code == 200
    assert "GoodBarber Turnkey" in ui.text
    assert "Est-ce bien vous" in ui.text
    assert "view-extras" in ui.text
    assert "advPanel" not in ui.text


def test_discover_candidates_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        api_mod,
        "discover_web_sources",
        AsyncMock(
            return_value=[
                CollectedSource(
                    url="https://www.tripadvisor.fr/Attraction_Review-test.html",
                    category="directory",
                    title="TripAdvisor — A Muvrella",
                    snippet="Avis voyageurs",
                    status="ok",
                ),
                CollectedSource(
                    url="https://www.randonnee-corse-amuvrella.com",
                    category="web_search",
                    title="A Muvrella Randonnée — Corse",
                    snippet="Randonnées guidées en montagne corse.",
                    status="ok",
                ),
            ]
        ),
    )
    sirene_rec = OpenDataRecord(
        source_name="SIRENE",
        source_url="https://recherche-entreprises.api.gouv.fr/search?q=test",
        category="open_data_sirene",
        summary="A MUVRELLA",
        structured_data={"nom_complet": "A MUVRELLA", "code_postal": "20240", "commune": "SOLARO", "activite_principale": "93.19Z"},
    )
    monkeypatch.setattr(
        api_mod,
        "fetch_sirene_company",
        AsyncMock(return_value=(sirene_rec, CollectedSource(url=sirene_rec.source_url, category="open_data_sirene", status="ok"))),
    )

    resp = client.post("/api/discover", json={"query": "A murvella randonnée"})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["candidates"]) == 2
    # Le site officiel doit être classé avant l'annuaire TripAdvisor
    assert data["candidates"][0]["kind"] == "site_officiel"
    assert data["candidates"][0]["domain"] == "randonnee-corse-amuvrella.com"
    assert data["sirene_hint"]["name"] == "A MUVRELLA"


def test_presets_and_schema() -> None:
    presets = client.get("/api/presets")
    assert presets.status_code == 200
    data = presets.json()
    assert len(data["target_personas"]) >= 4
    assert len(data["demo_cases"]) >= 3

    schema = client.get("/api/schema")
    assert schema.status_code == 200
    assert "properties" in schema.json()
    assert "visual_identity" in schema.json()["properties"]

    gb_schema = client.get("/api/schema/goodbarber")
    assert gb_schema.status_code == 200
    assert "contents" in gb_schema.json()["properties"]
    assert "telemetry" in gb_schema.json()["properties"]
