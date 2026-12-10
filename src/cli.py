"""Interface en ligne de commande du module Data & IA."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from src.models.input import InputQuery
from src.adapters.goodbarber_export import blueprint_to_goodbarber_payload, validate_against_contract
from src.pipeline import run_data_pipeline

PRESETS_PATH = Path(__file__).resolve().parent.parent / "presets" / "demo_cases.json"


def _load_preset(preset_id: str) -> InputQuery:
    raw = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
    for case in raw.get("demo_cases", []):
        if case.get("id") == preset_id:
            return InputQuery(**case["input"])
    available = [c.get("id") for c in raw.get("demo_cases", [])]
    raise SystemExit(f"Preset '{preset_id}' introuvable. Disponibles : {', '.join(available)}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Génère un AppBlueprint JSON sourcé (Collecté vs Généré) prêt pour GoodBarber."
    )
    parser.add_argument("--preset", type=str, help="ID d'un cas de démo depuis presets/demo_cases.json")
    parser.add_argument("--name", type=str, help="Nom de l'entreprise, collectivité, association ou personnalité")
    parser.add_argument("--description", type=str, help="Description libre de l'activité")
    parser.add_argument("--url", action="append", default=[], help="URL de référence (répétable)")
    parser.add_argument("--ref", action="append", default=[], help="Référence complémentaire (répétable)")
    parser.add_argument(
        "--type",
        dest="entity_type",
        choices=["entreprise", "collectivite", "association", "personnalite", "autre"],
        help="Indice de catégorie d'entité",
    )
    parser.add_argument("--full", action="store_true",
                        help="enrichissement (≈ 20-40 s, navigateur) : DA mesurée, Instagram/Facebook, visuels")
    parser.add_argument("--no-social", action="store_true", help="avec --full : désactiver Instagram/Facebook")
    parser.add_argument("--authorized-site", action="store_true",
                        help="le client autorise l'accès à son site : consulté comme avec un Chrome ordinaire")
    parser.add_argument("--out", type=Path, default=Path("output/blueprint.json"), help="Fichier JSON AppBlueprint interne")
    parser.add_argument(
        "--goodbarber-out",
        type=Path,
        default=Path("output/goodbarber_payload.json"),
        help="Fichier JSON au format exact attendu par le binôme GoodBarber (MCP/API)",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=Path("output/SYNTHESE_RUN.md"),
        help="Fichier Markdown de synthèse",
    )
    parser.add_argument(
        "--review",
        action="store_true",
        help="Active une étape interactive de validation humaine avant export final",
    )
    return parser


async def _main_async(args: argparse.Namespace) -> None:
    if args.preset:
        query = _load_preset(args.preset)
    else:
        query = InputQuery(
            name=args.name,
            description=args.description,
            urls=args.url,
            references=args.ref,
            entity_type_hint=args.entity_type,
            authorized_site=args.authorized_site,
        )

    blueprint, bundle, _ = await run_data_pipeline(
        query,
        out_json_path=args.out,
        out_goodbarber_path=args.goodbarber_out,
        out_report_path=args.report,
        enrich=args.full,
        with_social=not args.no_social,
    )

    if args.review:
        print("\n=== VALIDATION HUMAINE (Human-in-the-loop) ===")
        print(f"Application : {blueprint.app_name} ({blueprint.entity_type})")
        print(f"Couleur primaire : {blueprint.visual_identity.primary_color} ({blueprint.visual_identity.provenance.origin})")
        print("Rubriques proposées :")
        for i, sec in enumerate(blueprint.sections, start=1):
            print(f"  {i}. {sec.title} [{sec.section_type}] — {len(sec.items)} item(s) ({sec.provenance.origin})")
        drop_raw = input("Numéros des rubriques à retirer (séparés par virgule, Entrée pour tout garder) : ").strip()
        if drop_raw:
            to_drop = {int(x.strip()) for x in drop_raw.split(",") if x.strip().isdigit()}
            kept = [s for idx, s in enumerate(blueprint.sections, start=1) if idx not in to_drop]
            removed = [s.title for idx, s in enumerate(blueprint.sections, start=1) if idx in to_drop]
            if kept:
                blueprint.sections = kept
                blueprint.metrics.human_interventions.append(
                    f"Validation manuelle CLI : rubriques retirées = {', '.join(removed)}."
                )
                blueprint.recount_provenance()
                args.out.write_text(blueprint.model_dump_json(indent=2), encoding="utf-8")
        else:
            blueprint.metrics.human_interventions.append(
                "Validation manuelle CLI : toutes les rubriques proposées ont été approuvées."
            )
            args.out.write_text(blueprint.model_dump_json(indent=2), encoding="utf-8")

    m = blueprint.metrics
    warnings: list[str] = []
    report = validate_against_contract(blueprint_to_goodbarber_payload(blueprint, bundle, warnings=warnings))
    if report["ok"]:
        print("\n[OK] Contrat MCP de l'équipe respecté (contracts/mcp_example.json)")
    else:
        print(f"\n[ERREUR] {len(report['errors'])} écart(s) au contrat MCP :")
        for e in report["errors"][:10]:
            print(f"   - {e}")
    for w in (warnings + report["warnings"])[:8]:
        print(f"   ! {w}")
    if blueprint.verification and blueprint.verification.ran:
        v = blueprint.verification
        print(f"\n[AUDIT GEMINI] Pertinence : {v.relevance_score}/100 — {v.summary}")
        for act in v.actions[:8]:
            print(f"   - [{act.action}] ({act.target}) {act.item_label} : {act.reason}")
    print(f"\n[OK] Payload binôme GoodBarber : {args.goodbarber_out}")
    print(f"[OK] Blueprint interne         : {args.out}")
    print(f"[OK] Synthèse Markdown         : {args.report}")
    print(
        f"Stats : {len(blueprint.sections)} rubriques | "
        f"Collecté={m.collected_items_count} / Généré={m.generated_items_count} | "
        f"Sources OK={len(m.sources_succeeded)}/{len(m.sources_discovered)} | "
        f"Temps={m.total_duration_sec}s | Coût=${m.estimated_cost_usd:.6f}"
    )


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    asyncio.run(_main_async(args))


if __name__ == "__main__":
    main()
