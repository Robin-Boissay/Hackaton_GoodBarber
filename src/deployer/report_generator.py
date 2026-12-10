import json
from datetime import datetime
from pathlib import Path
from typing import Any


def count_provenance(data: Any, counts: dict[str, int], sources: set[str]) -> None:
    """Parcourt récursivement le JSON pour compter les items collected vs ai_generated."""
    if isinstance(data, dict):
        prov = data.get("provenance")
        if prov in counts:
            counts[prov] += 1
        elif prov == "collected_and_harmonized":
            counts["collected"] += 1
            counts["ai_generated"] += 1

        src = data.get("source_url") or data.get("source_note")
        if isinstance(src, str) and src.strip():
            sources.add(src.strip())

        for value in data.values():
            count_provenance(value, counts, sources)

    elif isinstance(data, list):
        for item in data:
            count_provenance(item, counts, sources)


def generate_markdown_report(
    blueprint_path: str = "mock_blueprint.json",
    deployment_path: str = "deployment_report.json",
    output_md_path: str = "SYNTHESE_GENERATION.md",
) -> None:
    bp_file = Path(blueprint_path)
    dep_file = Path(deployment_path)

    if not bp_file.exists():
        raise FileNotFoundError(f"Fichier introuvable : {blueprint_path}")
    if not dep_file.exists():
        raise FileNotFoundError(f"Fichier introuvable : {deployment_path}. Lancez d'abord orchestrator.py.")

    blueprint = json.loads(bp_file.read_text(encoding="utf-8"))
    deployment = json.loads(dep_file.read_text(encoding="utf-8"))

    # 1. Analyse de provenance (Collecté vs Généré)
    counts = {"collected": 0, "ai_generated": 0}
    extracted_sources: set[str] = set()
    count_provenance(blueprint, counts, extracted_sources)

    total_tracked = counts["collected"] + counts["ai_generated"]
    pct_collected = round((counts["collected"] / total_tracked) * 100, 1) if total_tracked else 0.0
    pct_generated = round((counts["ai_generated"] / total_tracked) * 100, 1) if total_tracked else 0.0

    # 2. Métriques de temps et coût (depuis telemetry du blueprint + deployment_report)
    bp_telemetry = blueprint.get("telemetry", {})
    bp_timings = bp_telemetry.get("timings_seconds", {})
    dep_timings = deployment.get("timings_seconds", {})
    llm_usage = bp_telemetry.get("llm_usage", {})

    time_collection = bp_timings.get("collection", 0.0)
    time_llm = bp_timings.get("llm_synthesis", 0.0)
    time_deploy = dep_timings.get("total", 0.0)
    total_machine_time = round(time_collection + time_llm + time_deploy, 2)

    prompt_tokens = llm_usage.get("prompt_tokens", 0)
    completion_tokens = llm_usage.get("completion_tokens", 0)
    cost_usd = llm_usage.get("estimated_cost_usd", 0.0)
    model_name = llm_usage.get("model", "Non renseigné (mode mock)")

    # 3. Informations générales de l'application
    identity = blueprint.get("identity", {})
    app_name = identity.get("app_name")
    if isinstance(app_name, dict):
        app_name = app_name.get("value", "Application Sans Nom")

    app_id = deployment.get("app_id", "Non attribué")
    created_items = deployment.get("created_items", [])
    warnings = deployment.get("warnings", [])

    # 4. Construction du rapport Markdown
    now_str = datetime.now().strftime("%d/%m/%Y à %H:%M")
    lines = [
        f"# Synthèse de Génération — {app_name}",
        "",
        f"*Généré automatiquement le {now_str} | ID Exécution : `{blueprint.get('execution_id', 'N/A')}`*",
        "",
        "## 1. Résultat du Déploiement GoodBarber",
        "",
        f"- **Statut :** `{deployment.get('status', 'unknown').upper()}`",
        f"- **Identifiant Application (`app_id`) :** `{app_id}`",
        f"- **Nombre de contenus injectés via MCP :** {len(created_items)} élément(s)",
        f"- **Étapes MCP exécutées :** {', '.join(f'`{s}`' for s in deployment.get('steps_executed', [])) or 'Aucune'}",
        "",
        "### Détail des contenus créés dans l'application",
        "",
        "| Type | Titre / Détail | Provenance |",
        "| :--- | :--- | :--- |",
    ]

    for item in created_items:
        item_type = item.get("type", "-")
        title = item.get("title") or f"Lot de {item.get('count', 0)} photo(s)"
        prov = item.get("provenance", "collected")
        badge = "Collecté (Source web/API)" if prov == "collected" else "Généré / Enrichi par IA"
        lines.append(f"| `{item_type}` | {title} | {badge} |")

    lines.extend([
        "",
        "## 2. Traçabilité : Collecté vs Généré par IA",
        "",
        "| Catégorie de donnée | Nombre d'éléments | Part (%) |",
        "| :--- | :---: | :---: |",
        f"| **Données collectées (sources externes)** | {counts['collected']} | {pct_collected} % |",
        f"| **Contenus générés / harmonisés (IA)** | {counts['ai_generated']} | {pct_generated} % |",
        f"| **Total des blocs tracés** | **{total_tracked}** | **100 %** |",
        "",
        "### Sources exploitées",
        "",
    ])

    consulted = bp_telemetry.get("sources_consulted", [])
    if consulted:
        for src in consulted:
            lines.append(f"- **[{src.get('type', 'web').upper()}]** `{src.get('target')}` — Statut : `{src.get('status')}` ({src.get('items_extracted', 0)} éléments)")
    elif extracted_sources:
        for src_url in sorted(extracted_sources):
            lines.append(f"- `{src_url}`")
    else:
        lines.append("- *Sources issues du jeu de test `mock_blueprint.json`.*")

    lines.extend([
        "",
        "## 3. Performance, Temps et Coût de Génération",
        "",
        "| Étape du pipeline | Durée (secondes) |",
        "| :--- | :---: |",
        f"| 1. Collecte & extraction multi-sources | {time_collection} s |",
        f"| 2. Synthèse sémantique & structuration LLM | {time_llm} s |",
        f"| 3. Déploiement & injection MCP GoodBarber | {time_deploy} s |",
        f"| **Temps total automatisé (hors validation humaine)** | **{total_machine_time} s** |",
        "",
        f"- **Modèle IA utilisé :** `{model_name}`",
        f"- **Consommation de tokens :** {prompt_tokens} tokens (entrée) + {completion_tokens} tokens (sortie)",
        f"- **Coût estimé par application générée :** **${cost_usd:.4f} USD** (soit < 0,01 €)",
        "",
        "## 4. Limites identifiées et Pistes d'approfondissement",
        "",
        "- **Validation humaine (Human-in-the-Loop) :** Une relecture rapide avant exécution MCP permet de valider la palette HEX extraite et de filtrer d'éventuelles rubriques hors sujet.",
        "- **Qualité des médias tiers :** Certaines URLs d'images extraites peuvent être protégées contre le hotlinking ; un stockage intermédiaire sur CDN ou conversion Base64 garantit l'affichage mobile.",
        "- **Évolutions envisagées :** Synchronisation récurrente via flux RSS/JSON automatisés pour maintenir l'application à jour après sa création initiale.",
    ])

    if warnings:
        lines.extend(["", "### Alertes remontées lors de l'exécution", ""])
        for w in warnings:
            lines.append(f"- ⚠️ {w}")

    Path(output_md_path).write_text("\n".join(lines), encoding="utf-8")
    print(f"📄 Rapport de synthèse généré avec succès : '{output_md_path}'")


if __name__ == "__main__":
    generate_markdown_report()