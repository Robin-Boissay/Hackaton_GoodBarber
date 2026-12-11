"""Exécutions conservées sur disque (output/runs/<id>/) et leur résumé pour le tableau de bord.

Chaque dossier contient : status.json, blueprint.json, goodbarber_payload.json (contrat MCP),
SYNTHESE_RUN.md, et, après enrichissement, shots/ (captures) et media/ (visuels sélectionnés).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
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
_STATUS_LOCK = threading.Lock()


def atomic_write_text(path: Path, content: str) -> None:
    """Écriture atomique (fichier temporaire + os.replace) pour éviter toute lecture d'un JSON tronqué."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_json_safe(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        raw = path.read_text(encoding="utf-8")
        if not raw.strip():
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, OSError):
        return None


def new_run_id(name: str) -> str:
    name = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "app"
    return f"{slug}-{time.strftime('%m%d-%H%M%S')}"


def run_dir(run_id: str) -> Path:
    if not RUN_ID.match(run_id):
        raise ValueError("identifiant d'exécution invalide")
    return RUNS / run_id


def read_status(run_id: str) -> dict[str, Any]:
    return _read_json_safe(run_dir(run_id) / "status.json") or {}


def write_status(run_id: str, **fields: Any) -> dict[str, Any]:
    d = run_dir(run_id)
    d.mkdir(parents=True, exist_ok=True)
    with _STATUS_LOCK:
        st = {**read_status(run_id), **fields}
        atomic_write_text(d / "status.json", json.dumps(st, ensure_ascii=False, indent=2))
        return st


def save_outputs(run_id: str, blueprint: AppBlueprint, bundle: CollectedBundle) -> dict[str, Any]:
    """Écrit blueprint, payload MCP et synthèse ; renvoie le contrôle du contrat."""
    d = run_dir(run_id)
    d.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    payload = blueprint_to_goodbarber_payload(blueprint, bundle, warnings=warnings)
    contract = validate_against_contract(payload)
    contract["warnings"] = warnings + contract["warnings"]
    atomic_write_text(d / "blueprint.json", blueprint.model_dump_json(indent=2))
    atomic_write_text(
        d / "goodbarber_payload.json",
        payload.to_mcp_json(indent=2),
    )
    atomic_write_text(d / "SYNTHESE_RUN.md", render_markdown_report(blueprint))
    source_errors = {s.url: s.error for s in bundle.sources if s.error}
    write_status(run_id, contract=contract, website=bundle.primary_website,
                 social_links=dict(bundle.social_links), pages=len(bundle.pages),
                 source_errors=source_errors)
    return contract


def list_runs() -> list[dict[str, Any]]:
    out = []
    cur = RUNS / "current_app.txt"
    installed = cur.read_text(encoding="utf-8").strip() if cur.exists() else ""
    for f in sorted(RUNS.glob("*/status.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        st = _read_json_safe(f)
        if st is None:
            # Fichier status.json vide ou corrompu : repli sur blueprint.json si présent, sinon ignoré
            bp_data = _read_json_safe(f.parent / "blueprint.json")
            if bp_data is None:
                continue
            st = {"name": bp_data.get("app_name") or f.parent.name, "enrichment": bp_data.get("enrichment", "none")}
        dep = _read_json_safe(f.parent / "deploy_status.json") or {}
        out.append({"id": f.parent.name, "name": st.get("name"), "status": st.get("enrichment", "none"),
                    "installed": f.parent.name == installed, "built": dep.get("state") == "done",
                    "demo": bool(st.get("demo")),
                    "when": time.strftime("%d/%m %H:%M", time.localtime(st.get("created", f.stat().st_mtime)))})
    return out


def delete_run(run_id: str) -> bool:
    """Supprime une exécution du disque (output/runs/<id>/)."""
    d = run_dir(run_id)
    if not d.exists():
        return False
    shutil.rmtree(d)
    cur = RUNS / "current_app.txt"
    if cur.exists() and cur.read_text(encoding="utf-8").strip() == run_id:
        cur.unlink(missing_ok=True)
    return True


def clear_runs() -> int:
    """Supprime toutes les exécutions de l'historique sur disque."""
    if not RUNS.exists():
        return 0
    count = 0
    for entry in list(RUNS.iterdir()):
        if entry.is_dir() and (RUN_ID.match(entry.name) or (entry / "status.json").exists()):
            shutil.rmtree(entry)
            count += 1
    (RUNS / "current_app.txt").unlink(missing_ok=True)
    return count


def app_contents(gb: dict[str, Any]) -> dict[str, Any]:
    """Contenus tels que le constructeur les enverra (titres lisibles, règles de pertinence), pour
    l'affichage seulement : le JSON exporté (contrat de l'équipe) n'est pas modifié."""
    import sys

    deployer = str(Path(__file__).resolve().parent / "deployer")
    if deployer not in sys.path:
        sys.path.insert(0, deployer)
    try:
        from relevance import curate
        from titles import tidy_contents

        ident = gb.get("identity") or {}
        contents, _ = tidy_contents(json.loads(json.dumps(gb.get("contents") or {})), ident.get("app_name", ""))
        return curate(contents, ident.get("website"), ident.get("app_name", ""))[0]
    except Exception:  # noqa: BLE001 — affichage de confort : en cas de souci, les contenus bruts
        return gb.get("contents") or {}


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
            "primary": vi.primary_color, "secondary": vi.secondary_color,
            "accent": vi.accent_color or (vi.palette[2] if len(vi.palette) >= 3 else None),
            "background": vi.background_color,
            "text": vi.text_color,
            "palette": vi.palette,
            "palette_strategy": vi.palette_strategy,
            "palette_theme": vi.palette_theme,
            "font": vi.font_suggestion, "body_font": vi.body_font,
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
        "data_richness": m.data_richness,
        "human_interventions": m.human_interventions,
        "llm_usage": {
            "provider": m.llm_provider,
            "model": m.llm_model,
            "input_tokens": m.llm_input_tokens,
            "output_tokens": m.llm_output_tokens,
            "estimated_cost_usd": m.estimated_cost_usd,
        },
        "timings": m.duration_by_step_sec, "total_sec": m.total_duration_sec,
        "contract": st.get("contract"), "changes": st.get("changes", []), "steps": st.get("steps", {}),
        "questions": m.recommended_human_questions,
        "verification": bp.verification.model_dump() if bp.verification else None,
        "goodbarber_payload": gb,
        "app_contents": app_contents(gb),
        "sources": [
            {**src, "error": (st.get("source_errors") or {}).get(src.get("target"))}
            for src in gb.get("telemetry", {}).get("sources_consulted", [])
        ],
        "pages": st.get("pages"),
        "files": {k: f"/api/runs/{run_id}/files/{v}" for k, v in {
            "payload": "goodbarber_payload.json", "blueprint": "blueprint.json", "report": "SYNTHESE_RUN.md"}.items()},
    }


def save_edited_payload(run_id: str, payload_data: dict[str, Any], human_interventions: list[str] | None = None) -> dict[str, Any]:
    """Sauvegarde les retouches faites dans le Studio GoodBarber et re-valide contre le contrat MCP."""
    from src.models.goodbarber_payload import GoodBarberPayload

    d = run_dir(run_id)
    if not d.exists():
        raise ValueError("exécution inconnue")
    validated = GoodBarberPayload.model_validate(payload_data)
    contract = validate_against_contract(validated)
    atomic_write_text(
        d / "goodbarber_payload.json",
        validated.to_mcp_json(indent=2),
    )
    if (d / "blueprint.json").exists():
        bp = AppBlueprint.model_validate_json((d / "blueprint.json").read_text(encoding="utf-8"))
        # Synchroniser les retouches de palette & identité du Studio dans le blueprint
        vi = validated.visual_identity
        bp.visual_identity.primary_color = vi.primary_hex.upper()
        bp.visual_identity.secondary_color = vi.secondary_hex.upper()
        if vi.background_hex:
            bp.visual_identity.background_color = vi.background_hex.upper()
        if vi.text_primary_hex:
            bp.visual_identity.text_color = vi.text_primary_hex.upper()
        if len(vi.brand_colors) == 5:
            bp.visual_identity.palette = [c.upper() for c in vi.brand_colors]
            bp.visual_identity.accent_color = vi.brand_colors[2].upper()
            bp.visual_identity.background_color = vi.brand_colors[3].upper()
            bp.visual_identity.text_color = vi.brand_colors[4].upper()
        if vi.logo_url:
            bp.visual_identity.logo_url = vi.logo_url
        if human_interventions is not None:
            for note in human_interventions:
                if note and note not in bp.metrics.human_interventions:
                    bp.metrics.human_interventions.append(note)
        atomic_write_text(d / "blueprint.json", bp.model_dump_json(indent=2))
        atomic_write_text(d / "SYNTHESE_RUN.md", render_markdown_report(bp))
    write_status(run_id, contract=contract)
    return {"contract": contract, "goodbarber_payload": validated.to_mcp_dict()}
