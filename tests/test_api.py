"""Tests des endpoints FastAPI (health, presets, schema, UI HTML)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api import app

client = TestClient(app)


def test_health_and_ui() -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}

    ui = client.get("/")
    assert ui.status_code == 200
    assert "GoodBarber Turnkey" in ui.text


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
