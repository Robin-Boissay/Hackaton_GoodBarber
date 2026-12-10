"""Pipeline complet Data & IA : Entrée -> Collecte multi-sources -> Identité visuelle -> AppBlueprint -> Rapport."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import httpx

from src.adapters.goodbarber_export import blueprint_to_goodbarber_payload
from src.collectors.orchestrator import collect_all_sources
from src.config import Settings, get_settings
from src.models.blueprint import AppBlueprint
from src.models.collected import CollectedBundle
from src.models.goodbarber_payload import GoodBarberPayload
from src.models.input import InputQuery
from src.planner.branding import build_visual_identity
from src.planner.synthesizer import infer_entity_type, synthesize_blueprint
from src.utils.metrics import MetricsTracker
from src.utils.report import render_markdown_report


async def run_data_pipeline(
    query: InputQuery,
    *,
    settings: Optional[Settings] = None,
    offline_bundle: Optional[CollectedBundle] = None,
    human_interventions: Optional[list[str]] = None,
    out_json_path: Optional[Path] = None,
    out_goodbarber_path: Optional[Path] = None,
    out_report_path: Optional[Path] = None,
) -> tuple[AppBlueprint, CollectedBundle, str]:
    """Exécute la chaîne complète Data -> AppBlueprint + Synthèse Markdown."""
    cfg = settings or get_settings()
    tracker = MetricsTracker()
    tracker.add_human_intervention(f"Saisie initiale de la cible : '{query.display_label()}'.")
    for note in human_interventions or []:
        tracker.add_human_intervention(note)

    # 1. Collecte multi-sources
    with tracker.step("1_collect_multi_sources"):
        bundle = await collect_all_sources(query, cfg, offline_bundle=offline_bundle)
        tracker.record_bundle_sources(bundle)

    # 2. Identité visuelle (logo + palette CSS/image + contraste WCAG)
    entity_type_guess = infer_entity_type(query, bundle)
    with tracker.step("2_visual_identity"):
        if offline_bundle is not None:
            visual_identity = await build_visual_identity(bundle, entity_type_guess, client=None)
        else:
            headers = {"User-Agent": cfg.user_agent}
            async with httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(cfg.http_timeout_seconds)) as client:
                visual_identity = await build_visual_identity(bundle, entity_type_guess, client=client)

    # 3. Synthèse IA / Heuristique + séparation stricte Collecté vs Généré
    with tracker.step("3_synthesize_blueprint"):
        blueprint = await synthesize_blueprint(
            query=query,
            bundle=bundle,
            visual_identity=visual_identity,
            metrics=tracker.metrics,
            settings=cfg,
        )

    tracker.finalize()
    blueprint.metrics = tracker.metrics
    blueprint.recount_provenance()

    report_md = render_markdown_report(blueprint)

    if out_json_path is not None:
        out_json_path.parent.mkdir(parents=True, exist_ok=True)
        out_json_path.write_text(blueprint.model_dump_json(indent=2), encoding="utf-8")

    if out_goodbarber_path is not None:
        gb_payload: GoodBarberPayload = blueprint_to_goodbarber_payload(blueprint, bundle)
        out_goodbarber_path.parent.mkdir(parents=True, exist_ok=True)
        out_goodbarber_path.write_text(gb_payload.model_dump_json(indent=2), encoding="utf-8")

    if out_report_path is not None:
        out_report_path.parent.mkdir(parents=True, exist_ok=True)
        out_report_path.write_text(report_md, encoding="utf-8")

    return blueprint, bundle, report_md
