"""Générateur automatique de la synthèse Markdown (Livrable #4 : sources, résultats, limites, temps & coût)."""

from __future__ import annotations

from src.models.blueprint import AppBlueprint


def render_markdown_report(blueprint: AppBlueprint) -> str:
    m = blueprint.metrics
    total_items = m.collected_items_count + m.generated_items_count + m.hybrid_items_count
    pct_collected = round((m.collected_items_count / total_items) * 100, 1) if total_items else 0.0
    pct_generated = round((m.generated_items_count / total_items) * 100, 1) if total_items else 0.0

    lines: list[str] = [
        f"# Synthèse de Génération — {blueprint.app_name}",
        "",
        "## 1. Profil détecté & Cibles",
        f"- **Entité :** {blueprint.app_name} (`{blueprint.entity_type}`)",
        f"- **Accroche :** {blueprint.tagline}",
        f"- **Résumé :** {blueprint.activity_summary}",
        f"- **Publics cibles :** {', '.join(blueprint.target_audiences)}",
        f"- **Ton éditorial :** {blueprint.tone}",
        "",
        "## 2. Identité visuelle",
        f"- **Couleur primaire :** `{blueprint.visual_identity.primary_color}`",
        f"- **Couleur secondaire :** `{blueprint.visual_identity.secondary_color}`",
        f"- **Palette complète (5 couleurs) :** {' · '.join(f'`{c}`' for c in blueprint.visual_identity.palette) if blueprint.visual_identity.palette else f'`{blueprint.visual_identity.primary_color}` · `{blueprint.visual_identity.secondary_color}`'}",
        f"- **Fond / Texte :** `{blueprint.visual_identity.background_color}` / `{blueprint.visual_identity.text_color}`",
        f"- **Contraste WCAG (primaire/fond) :** `{blueprint.visual_identity.contrast_ratio_primary_on_bg}:1`",
        f"- **Logo :** {blueprint.visual_identity.logo_url or 'Aucun logo détecté'}",
        f"- **Origine :** `{blueprint.visual_identity.provenance.origin}`"
        + (f" — stratégie `{blueprint.visual_identity.palette_strategy}`" if blueprint.visual_identity.palette_strategy else "")
        + (f" (thème « {blueprint.visual_identity.palette_theme} »)" if blueprint.visual_identity.palette_theme else "")
        + f" ({blueprint.visual_identity.provenance.note or ''})",
        "",
        "## 3. Distinction Collecté vs Généré",
        f"- **Richesse des données détectée :** `{m.data_richness}`",
        f"- **Contenus collectés (sourcés) :** {m.collected_items_count} ({pct_collected}%)",
        f"- **Contenus générés (IA / fallback) :** {m.generated_items_count} ({pct_generated}%)",
        f"- **Contenus hybrides :** {m.hybrid_items_count}",
        "",
        "### Rubriques proposées",
    ]

    for sec in blueprint.sections:
        lines.append(
            f"- **{sec.title}** (`{sec.section_type}` → GoodBarber `{sec.goodbarber_suggested_type}`) — "
            f"{len(sec.items)} item(s) | Origine : `{sec.provenance.origin}` — *{sec.rationale}*"
        )

    lines.extend(
        [
            "",
            "## 4. Sources exploitées",
            f"- **Découvertes :** {len(m.sources_discovered)}",
            f"- **Exploitées avec succès :** {len(m.sources_succeeded)}",
            f"- **En échec / inaccessibles :** {len(m.sources_failed)}",
            "",
        ]
    )
    for url in m.sources_succeeded[:15]:
        lines.append(f"- [OK] {url}")
    for url in m.sources_failed[:10]:
        lines.append(f"- [ÉCHEC] {url}")

    if blueprint.verification is not None:
        v = blueprint.verification
        lines.extend(["", "## 4 bis. Audit & Vérification de pertinence (Gemini)"])
        if v.ran:
            score_str = f"`{v.relevance_score}/100`" if v.relevance_score is not None else "n/a"
            lines.append(f"- **Score de pertinence :** {score_str}")
            lines.append(f"- **Synthèse :** {v.summary}")
            if v.actions:
                lines.append(f"- **Ajustements & filtrages appliqués ({len(v.actions)}) :**")
                for act in v.actions:
                    lines.append(f"  - `[{act.action}]` ({act.target}) **{act.item_label}** — {act.reason}")
            else:
                lines.append("- **Ajustements :** Aucun élément hors-sujet détecté.")
            for w in v.warnings:
                lines.append(f"- ⚠️ {w}")
        else:
            lines.append(f"- *{v.summary or 'Vérification IA non exécutée.'}*")

    lines.extend(
        [
            "",
            "## 5. Interventions humaines explicitées",
        ]
    )
    if m.human_interventions:
        for h in m.human_interventions:
            lines.append(f"- {h}")
    else:
        lines.append("- Saisie initiale des informations d'entrée uniquement (génération 100% automatique).")

    if m.recommended_human_questions:
        lines.extend(["", "### Points de validation humaine recommandés (Cold Start / données partielles)"])
        for q in m.recommended_human_questions:
            lines.append(f"- [ ] {q}")

    lines.extend(
        [
            "",
            "## 6. Métrologie — Temps & Coût de génération",
            f"- **Temps total :** `{m.total_duration_sec} s`",
        ]
    )
    for step_name, sec in m.duration_by_step_sec.items():
        lines.append(f"  - `{step_name}` : `{sec} s`")
    lines.extend(
        [
            f"- **Fournisseur / Modèle LLM :** `{m.llm_provider}` / `{m.llm_model}`",
            f"- **Tokens consommés :** {m.llm_input_tokens} in / {m.llm_output_tokens} out",
            f"- **Coût estimé par génération :** `\\${m.estimated_cost_usd:.6f} USD`",
            "",
            "## 7. Limites connues & pistes d'approfondissement",
            "- Les réseaux sociaux fermés (Instagram/Facebook derrière authentification) ne permettent pas le scraping complet sans API officielle ; seuls les liens et métadonnées publiques sont exploités.",
            "- Les sites entièrement rendus côté client (SPA sans SSR) peuvent nécessiter un rendu Playwright en complément du crawler `httpx`.",
            "- Les contenus marqués `generated` doivent faire l'objet d'une relecture rapide avant publication définitive sur les stores.",
            "",
        ]
    )
    return "\n".join(lines)
