"""Pipeline complet Data & IA : Entrée -> Collecte multi-sources -> Identité visuelle -> AppBlueprint -> Rapport."""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from typing import Optional

import httpx

from src.adapters.goodbarber_export import blueprint_to_goodbarber_payload
from src.collectors.orchestrator import collect_all_sources
from src.config import BROWSER_USER_AGENT, Settings, get_settings
from src.models.blueprint import AppBlueprint
from src.models.collected import CollectedBundle
from src.models.goodbarber_payload import GoodBarberPayload
from src.models.input import InputQuery
from src.planner.branding import build_visual_identity
from src.planner.synthesizer import infer_entity_type, synthesize_blueprint
from src.planner.verifier import verify_and_clean_blueprint
from src.utils.metrics import MetricsTracker
from src.utils.report import render_markdown_report


def enrichment_dir_for(blueprint: AppBlueprint, base: Path = Path("output/enrich")) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", blueprint.app_name.lower()).strip("-")[:40] or "app"
    return base / slug


async def enrich_blueprint(
    blueprint: AppBlueprint, bundle: CollectedBundle, out_dir: Path, *, with_social: bool = True, on_step=None,
    as_visitor: bool = False, query: Optional[InputQuery] = None, settings: Optional[Settings] = None,
) -> list[str]:
    """Passe lente (navigateur) : DA mesurée, réseaux sociaux, visuels. Modifie blueprint/bundle en place."""
    from src.enrich.merge import apply_enrichment, seed_images
    from src.enrich.runner import run_enrichment

    t0 = time.perf_counter()
    try:
        result = await asyncio.to_thread(
            run_enrichment, bundle.primary_website, dict(bundle.social_links), seed_images(bundle), out_dir,
            with_social=with_social, on_step=on_step, logo_url=blueprint.visual_identity.logo_url,
            as_visitor=as_visitor,
        )
        changes = apply_enrichment(blueprint, bundle, result)
        changes += [f"non disponible : {e}" for e in result.errors]
        # Ré-auditer après enrichissement si Gemini est actif (pour filtrer d'éventuels posts/visuels hors-sujet)
        cfg = settings or get_settings()
        if query is not None and cfg.gemini_active and cfg.gemini_enable_verifier:
            tv = time.perf_counter()
            vrep = await verify_and_clean_blueprint(query, blueprint, bundle, cfg)
            blueprint.metrics.duration_by_step_sec["5_verify_relevance"] = round(time.perf_counter() - tv, 3)
            if vrep.ran and vrep.actions:
                changes.append(f"audit Gemini post-enrichissement : {len(vrep.actions)} ajustement(s) (score {vrep.relevance_score}/100)")
    except Exception as exc:  # noqa: BLE001 - la version rapide reste valable
        blueprint.enrichment = "failed"
        changes = [f"enrichissement impossible : {exc.__class__.__name__} : {str(exc)[:160]}"]
    elapsed = round(time.perf_counter() - t0, 3)
    blueprint.metrics.duration_by_step_sec["4_enrichment"] = elapsed
    blueprint.metrics.total_duration_sec = round(blueprint.metrics.total_duration_sec + elapsed, 3)
    return changes


async def run_data_pipeline(
    query: InputQuery,
    *,
    settings: Optional[Settings] = None,
    offline_bundle: Optional[CollectedBundle] = None,
    human_interventions: Optional[list[str]] = None,
    out_json_path: Optional[Path] = None,
    out_goodbarber_path: Optional[Path] = None,
    out_report_path: Optional[Path] = None,
    enrich: bool = False,
    enrich_dir: Optional[Path] = None,
    with_social: bool = True,
    verify: bool = True,
) -> tuple[AppBlueprint, CollectedBundle, str]:
    """Exécute la chaîne complète Data -> AppBlueprint -> Vérification Gemini -> Synthèse Markdown."""
    cfg = settings or get_settings()
    tracker = MetricsTracker()
    tracker.add_human_intervention(f"Saisie initiale de la cible : '{query.display_label()}'.")
    for note in human_interventions or []:
        tracker.add_human_intervention(note)

    # 1. Collecte hybride (Gemini Search Grounding + APIs sûres : site officiel, SIRENE, API Adresse, YouTube RSS)
    with tracker.step("1_collect_multi_sources"):
        bundle = await collect_all_sources(query, cfg, offline_bundle=offline_bundle)
        tracker.record_bundle_sources(bundle)

    # 2. Identité visuelle (logo + palette CSS/image + contraste WCAG)
    entity_type_guess = infer_entity_type(query, bundle)
    with tracker.step("2_visual_identity"):
        if offline_bundle is not None:
            visual_identity = await build_visual_identity(bundle, entity_type_guess, client=None)
        else:
            headers = {"User-Agent": BROWSER_USER_AGENT if query.authorized_site else cfg.user_agent}
            async with httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(cfg.http_timeout_seconds)) as client:
                visual_identity = await build_visual_identity(bundle, entity_type_guess, client=client)

    # 3. Synthèse / Assemblage AppBlueprint + séparation stricte Collecté vs Généré
    with tracker.step("3_synthesize_blueprint"):
        blueprint = await synthesize_blueprint(
            query=query,
            bundle=bundle,
            visual_identity=visual_identity,
            metrics=tracker.metrics,
            settings=cfg,
        )

    # 4. Enrichissement optionnel (≈ 20-40 s, navigateur) : DA mesurée, réseaux sociaux, visuels
    if enrich and offline_bundle is None:
        await enrich_blueprint(
            blueprint,
            bundle,
            enrich_dir or enrichment_dir_for(blueprint),
            with_social=with_social,
            as_visitor=query.authorized_site,
            query=None,  # la vérification finale tourne juste après à l'étape 5
            settings=cfg,
        )

    # 5. Vérification finale de pertinence par Gemini (Appel Gemini #2)
    if verify and cfg.gemini_active and cfg.gemini_enable_verifier:
        with tracker.step("5_verify_relevance"):
            await verify_and_clean_blueprint(query, blueprint, bundle, cfg)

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
