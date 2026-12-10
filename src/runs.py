"""Exécutions conservées sur disque (output/runs/<id>/) et leur résumé pour le tableau de bord.

Chaque dossier contient : status.json, blueprint.json, goodbarber_payload.json (contrat MCP),
SYNTHESE_RUN.md, et, après enrichissement, shots/ (captures) et media/ (visuels sélectionnés).
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

from src.adapters.goodbarber_export import blueprint_to_goodbarber_payload, validate_against_contract
from src.models.blueprint import AppBlueprint
from src.models.collected import CollectedBundle
from src.utils.report import render_markdown_report

RUNS = Path("output/runs")
RUN_ID = re.compile(r"^[a-z0-9-]{3,80}$")


def new_run_id(name: str) -> str:
    name = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "app"
    return f"{slug}-{time.strftime('%m%d-%H%M%S')}"


def run_dir(run_id: str) -> Path:
    if not RUN_ID.match(run_id):
        raise ValueError("identifiant d'exécution invalide")
    return RUNS / run_id


def read_status(run_id: str) -> dict[str, Any]:
    f = run_dir(run_id) / "status.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def write_status(run_id: str, **fields: Any) -> dict[str, Any]:
    d = run_dir(run_id)
    d.mkdir(parents=True, exist_ok=True)
    st = {**read_status(run_id), **fields}
    (d / "status.json").write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    return st


def save_outputs(run_id: str, blueprint: AppBlueprint, bundle: CollectedBundle) -> dict[str, Any]:
    """Écrit blueprint, payload MCP et synthèse ; renvoie le contrôle du contrat."""
    d = run_dir(run_id)
    d.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    payload = blueprint_to_goodbarber_payload(blueprint, bundle, warnings=warnings)
    contract = validate_against_contract(payload)
    contract["warnings"] = warnings + contract["warnings"]
    (d / "blueprint.json").write_text(blueprint.model_dump_json(indent=2), encoding="utf-8")
    (d / "goodbarber_payload.json").write_text(
        json.dumps(payload.model_dump(exclude_none=True), ensure_ascii=False, indent=2), encoding="utf-8")
    (d / "SYNTHESE_RUN.md").write_text(render_markdown_report(blueprint), encoding="utf-8")
    write_status(run_id, contract=contract, website=bundle.primary_website,
                 social_links=dict(bundle.social_links), pages=len(bundle.pages))
    return contract


def list_runs() -> list[dict[str, Any]]:
    out = []
    for f in sorted(RUNS.glob("*/status.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        st = json.loads(f.read_text(encoding="utf-8"))
        out.append({"id": f.parent.name, "name": st.get("name"), "status": st.get("enrichment", "none"),
                    "when": time.strftime("%d/%m %H:%M", time.localtime(st.get("created", f.stat().st_mtime)))})
    return out


def summarize(run_id: str) -> dict[str, Any]:
    d = run_dir(run_id)
    st = read_status(run_id)
    if not (d / "blueprint.json").exists():
        return {"id": run_id, "status": st, "ready": False}
    bp = AppBlueprint.model_validate_json((d / "blueprint.json").read_text(encoding="utf-8"))
    gb = json.loads((d / "goodbarber_payload.json").read_text(encoding="utf-8"))
    vi = bp.visual_identity
    c = gb.get("contents", {})
    m = bp.metrics
    return {
        "id": run_id, "ready": True, "status": st,
        "name": bp.app_name, "app_name": gb["identity"]["app_name"], "sector": gb["identity"]["sector"],
        "entity_type": bp.entity_type, "tagline": bp.tagline, "summary": bp.activity_summary,
        "website": st.get("website"), "contact": bp.contact, "social_links": bp.social_links or st.get("social_links", {}),
        "enrichment": bp.enrichment, "planner": m.llm_provider,
        "identity": {
            "primary": vi.primary_color, "secondary": vi.secondary_color, "background": vi.background_color,
            "text": vi.text_color, "font": vi.font_suggestion, "body_font": vi.body_font,
            "header_style": vi.header_style, "button_radius_px": vi.button_radius_px,
            "logo": vi.logo_url, "cover": vi.cover_image_url, "screenshot": vi.screenshot_path,
            "origin": vi.provenance.origin, "note": vi.provenance.note, "contrast": vi.contrast_ratio_primary_on_bg,
        },
        "sections": [{"title": s.title, "type": s.section_type, "count": len(s.items), "rationale": s.rationale,
                      "origin": s.provenance.origin} for s in bp.sections],
        "counts": {k: len(c.get(k, [])) for k in ("articles", "events", "places", "photos")},
        "gallery": [p["image"] for p in c.get("photos", [])][:12],
        "provenance": {"collected": m.collected_items_count, "generated": m.generated_items_count,
                       "hybrid": m.hybrid_items_count},
        "timings": m.duration_by_step_sec, "total_sec": m.total_duration_sec,
        "contract": st.get("contract"), "changes": st.get("changes", []), "steps": st.get("steps", {}),
        "questions": m.recommended_human_questions,
        "sources": gb.get("telemetry", {}).get("sources_consulted", []),
        "pages": st.get("pages"),
        "files": {k: f"/api/runs/{run_id}/files/{v}" for k, v in {
            "payload": "goodbarber_payload.json", "blueprint": "blueprint.json", "report": "SYNTHESE_RUN.md"}.items()},
    }
