"""Vérificateur de pertinence IA (Appel Gemini #2) : audite et nettoie tout ce qui a été
récupéré avant l'export final vers GoodBarber (filtrage homonymes, bruit, cohérence métier).
"""

from __future__ import annotations

import json
from typing import Any

from src.config import Settings
from src.models.blueprint import (
    AppBlueprint,
    VerificationAction,
    VerificationReport,
)
from src.models.collected import CollectedBundle
from src.models.input import EntityType, InputQuery
from src.planner.llm_client import call_gemini_strict_json

VALID_SECTORS = (
    "collectivite_tourisme",
    "restaurant",
    "ecommerce",
    "association",
    "media",
    "other_content",
)
VALID_ENTITY_TYPES: tuple[EntityType, ...] = (
    "entreprise",
    "collectivite",
    "association",
    "personnalite",
    "autre",
)

VERIFIER_SYSTEM_PROMPT = """Tu es un auditeur qualité strict pour un générateur d'applications mobiles GoodBarber.
On te fournit la cible demandée par l'utilisateur et l'ensemble des données collectées (identité, rubriques, articles, événements, lieux, photos, réseaux sociaux).

Ta mission :
1. Vérifier la PERTINENCE de CHAQUE élément par rapport à la cible exacte.
2. Identifier les éléments à SUPPRIMER (`drop_items`, `drop_photo_indices`, `drop_social_platforms`) :
   - Homonymes évidents et CONFLITS GÉOGRAPHIQUES : si la cible indique une ville ou région (ex. Corte, Corse), SUPPRIME IMPÉRATIVEMENT tout article, lieu, événement, photo, adresse ou réseau social appartenant à un établissement homonyme d'une autre ville (ex. Paris), même beaucoup plus connu.
   - Articles de presse négatifs (grève, blocage, polémique, fait divers), spam, agrégateurs douteux, ou doublons quasi identiques.
   - Contenus techniques/administratifs bruts dans « À propos » (SIREN, code NAF, nom personnel du dirigeant) ou phrases tronquées inutilisables.
   - Lieux ou événements situés clairement au mauvais endroit par rapport à la cible.
   - Photos dont le titre ou l'URL indique clairement un logo tiers, une icône technique, une bannière cookies ou un hors-sujet.
   - Réseaux sociaux qui n'appartiennent clairement pas à la cible.
3. Proposer des corrections légères d'identité (`identity_fixes`) UNIQUEMENT si une valeur actuelle est erronée, trop longue (`app_name` > 30 car.), incohérente (`sector`) ou contient du jargon administratif (`activity_summary`). Sinon laisser `null`.
4. Attribuer un score de pertinence globale `relevance_score` (entier de 0 à 100) reflétant la qualité du dossier APRÈS nettoyage.
5. Ne JAMAIS inventer de nouveaux faits, adresses, dates ou URLs.

Réponds UNIQUEMENT en JSON valide selon ce schéma exact :
{
  "relevance_score": 85,
  "summary": "Résumé concis (1-2 phrases) de l'audit et du nettoyage effectué.",
  "identity_fixes": {
    "app_name": null,
    "entity_type": null,
    "sector": null,
    "tagline": null,
    "activity_summary": null
  },
  "drop_items": [
    {"section_id": "news", "index": 2, "reason": "Raison concise en français"}
  ],
  "drop_photo_indices": [
    {"index": 3, "reason": "Raison concise en français"}
  ],
  "drop_social_platforms": [
    {"platform": "facebook", "reason": "Raison concise en français"}
  ],
  "warnings": ["Point d'attention éventuel pour l'utilisateur"],
  "recommended_human_questions": ["Question concrète éventuelle si une info clé manque"]
}"""


def _build_audit_digest(query: InputQuery, blueprint: AppBlueprint, bundle: CollectedBundle) -> str:
    sections_digest: list[dict[str, Any]] = []
    for sec in blueprint.sections:
        if sec.section_type == "home":
            continue
        items_list = []
        for idx, it in enumerate(sec.items):
            items_list.append(
                {
                    "index": idx,
                    "title": it.title[:160],
                    "summary": (it.summary or it.body[:180]).replace("\n", " "),
                    "date_iso": it.date_iso,
                    "location": it.location,
                    "url": it.external_url,
                    "origin": it.provenance.origin,
                }
            )
        sections_digest.append(
            {
                "section_id": sec.id,
                "section_type": sec.section_type,
                "title": sec.title,
                "items": items_list,
            }
        )

    photos_digest = [
        {
            "index": idx,
            "url": url[:160] if not url.startswith("data:") else f"data:image/... ({len(url)} chars)",
            "title": bundle.image_titles.get(url) or "",
        }
        for idx, url in enumerate(bundle.images[:12])
    ]

    digest = {
        "cible_demandee": {
            "name": query.name,
            "description": query.description,
            "urls": query.urls,
            "references": query.references,
            "entity_type_hint": query.entity_type_hint,
        },
        "identite_actuelle": {
            "app_name": blueprint.app_name,
            "entity_type": blueprint.entity_type,
            "suggested_sector": blueprint.suggested_sector,
            "tagline": blueprint.tagline,
            "activity_summary": blueprint.activity_summary,
            "primary_website": bundle.primary_website,
            "contact": blueprint.contact,
            "social_links": blueprint.social_links,
        },
        "sections": sections_digest,
        "photos": photos_digest,
    }
    return json.dumps(digest, ensure_ascii=False, indent=2)[:14000]


async def verify_and_clean_blueprint(
    query: InputQuery,
    blueprint: AppBlueprint,
    bundle: CollectedBundle,
    settings: Settings,
) -> VerificationReport:
    """Appel Gemini #2 : vérifie la pertinence de tout le dossier et nettoie blueprint/bundle en place."""
    if not (settings.gemini_active and settings.gemini_enable_verifier):
        report = VerificationReport(ran=False, summary="Vérification IA désactivée (pas de clé Gemini active).")
        blueprint.verification = report
        return report

    try:
        resp = await call_gemini_strict_json(
            VERIFIER_SYSTEM_PROMPT,
            _build_audit_digest(query, blueprint, bundle),
            settings,
            temperature=0.1,
            timeout_sec=25.0,
        )
    except Exception as exc:  # noqa: BLE001 - ne bloque jamais la génération
        report = VerificationReport(
            ran=False,
            summary=f"Vérification IA indisponible ({exc.__class__.__name__}) : données conservées telles quelles.",
            warnings=[f"Audit Gemini échoué : {str(exc)[:140]}"],
        )
        blueprint.verification = report
        return report

    if resp is None:
        report = VerificationReport(ran=False, summary="Vérification IA non exécutée.")
        blueprint.verification = report
        return report

    # Comptabiliser tokens & coût de l'appel #2 dans les métriques
    m = blueprint.metrics
    m.llm_provider = resp.provider
    m.llm_model = resp.model
    m.llm_input_tokens += resp.input_tokens
    m.llm_output_tokens += resp.output_tokens
    m.estimated_cost_usd = round(m.estimated_cost_usd + resp.estimated_cost_usd, 6)

    data = resp.data if isinstance(resp.data, dict) else {}
    actions: list[VerificationAction] = []

    # 1. Corrections d'identité
    fixes = data.get("identity_fixes") if isinstance(data.get("identity_fixes"), dict) else {}
    new_name = str(fixes.get("app_name") or "").strip()
    if new_name and new_name != blueprint.app_name and len(new_name) <= 30:
        actions.append(
            VerificationAction(
                target="identity",
                item_label="app_name",
                action="updated",
                reason=f"Nom ajusté : « {blueprint.app_name} » → « {new_name} »",
            )
        )
        blueprint.app_name = new_name

    new_type = str(fixes.get("entity_type") or "").strip()
    if new_type in VALID_ENTITY_TYPES and new_type != blueprint.entity_type and not query.entity_type_hint:
        actions.append(
            VerificationAction(
                target="identity",
                item_label="entity_type",
                action="updated",
                reason=f"Type ajusté : {blueprint.entity_type} → {new_type}",
            )
        )
        blueprint.entity_type = new_type  # type: ignore[assignment]

    new_sector = str(fixes.get("sector") or "").strip()
    if new_sector in VALID_SECTORS and new_sector != blueprint.suggested_sector:
        actions.append(
            VerificationAction(
                target="identity",
                item_label="sector",
                action="updated",
                reason=f"Secteur GoodBarber validé : {new_sector}",
            )
        )
        blueprint.suggested_sector = new_sector

    new_tagline = str(fixes.get("tagline") or "").strip()
    if new_tagline and new_tagline != blueprint.tagline and len(new_tagline) <= 120:
        actions.append(
            VerificationAction(
                target="identity",
                item_label="tagline",
                action="updated",
                reason="Accroche affinée par l'audit de pertinence.",
            )
        )
        blueprint.tagline = new_tagline

    new_summary = str(fixes.get("activity_summary") or "").strip()
    if new_summary and new_summary != blueprint.activity_summary and len(new_summary) >= 20:
        actions.append(
            VerificationAction(
                target="identity",
                item_label="activity_summary",
                action="updated",
                reason="Résumé d'activité nettoyé par l'audit de pertinence.",
            )
        )
        blueprint.activity_summary = new_summary

    # 2. Suppression des items hors-sujet / homonymes dans les sections
    drops_by_section: dict[str, dict[int, str]] = {}
    for entry in data.get("drop_items") or []:
        if not isinstance(entry, dict):
            continue
        sec_id = str(entry.get("section_id") or "").strip()
        idx_raw = entry.get("index")
        reason = str(entry.get("reason") or "Élément jugé non pertinent").strip()
        if sec_id and isinstance(idx_raw, int) and idx_raw >= 0:
            drops_by_section.setdefault(sec_id, {})[idx_raw] = reason

    kept_sections = []
    for sec in blueprint.sections:
        sec_drops = drops_by_section.get(sec.id)
        if not sec_drops or sec.section_type == "home":
            kept_sections.append(sec)
            continue

        new_items = []
        for idx, item in enumerate(sec.items):
            if idx in sec_drops:
                # Garde-fou : ne jamais vider complètement la section « about »
                if sec.section_type == "about" and len(sec.items) - len(sec_drops) <= 0 and not new_items and idx == len(sec.items) - 1:
                    new_items.append(item)
                    continue
                actions.append(
                    VerificationAction(
                        target=sec.section_type,
                        item_label=item.title[:80],
                        action="removed",
                        reason=sec_drops[idx],
                    )
                )
            else:
                new_items.append(item)

        sec.items = new_items
        # Retirer une section devenue vide (sauf home et about)
        if sec.items or sec.section_type in ("home", "about"):
            kept_sections.append(sec)
    blueprint.sections = kept_sections

    # 3. Suppression des photos non pertinentes dans bundle.images
    photo_drops: dict[int, str] = {}
    for entry in data.get("drop_photo_indices") or []:
        if isinstance(entry, int) and entry >= 0:
            photo_drops[entry] = "Visuel jugé non pertinent"
        elif isinstance(entry, dict) and isinstance(entry.get("index"), int) and entry["index"] >= 0:
            photo_drops[entry["index"]] = str(entry.get("reason") or "Visuel jugé non pertinent").strip()

    if photo_drops and bundle.images:
        kept_imgs: list[str] = []
        for idx, img_url in enumerate(bundle.images):
            if idx in photo_drops:
                label = bundle.image_titles.get(img_url) or img_url[:60]
                actions.append(
                    VerificationAction(
                        target="photo",
                        item_label=label,
                        action="removed",
                        reason=photo_drops[idx],
                    )
                )
            else:
                kept_imgs.append(img_url)
        bundle.images = kept_imgs

    # 4. Suppression des réseaux sociaux erronés
    for entry in data.get("drop_social_platforms") or []:
        if isinstance(entry, str):
            plat, reason = entry.strip().lower(), "Compte social jugé non pertinent"
        elif isinstance(entry, dict):
            plat = str(entry.get("platform") or "").strip().lower()
            reason = str(entry.get("reason") or "Compte social jugé non pertinent").strip()
        else:
            continue
        if plat in blueprint.social_links:
            removed_url = blueprint.social_links.pop(plat)
            bundle.social_links.pop(plat, None)
            # Retirer aussi de la section social si présente
            for sec in blueprint.sections:
                if sec.section_type == "social":
                    sec.items = [it for it in sec.items if it.external_url != removed_url]
            actions.append(
                VerificationAction(
                    target="social",
                    item_label=f"{plat} ({removed_url[:50]})",
                    action="removed",
                    reason=reason,
                )
            )

    raw_score = data.get("relevance_score")
    score: int | None = None
    if isinstance(raw_score, (int, float)):
        score = max(0, min(100, int(round(raw_score))))

    warnings = [str(w).strip() for w in (data.get("warnings") or []) if str(w).strip()][:6]
    extra_questions = [str(q).strip() for q in (data.get("recommended_human_questions") or []) if str(q).strip()][:4]
    for q in extra_questions:
        if q not in blueprint.metrics.recommended_human_questions:
            blueprint.metrics.recommended_human_questions.append(q)

    blueprint.recount_provenance()
    summary = str(data.get("summary") or "").strip() or (
        f"Audit Gemini terminé : {len(actions)} ajustement(s) appliqué(s)."
    )

    # Garde-fou honnêteté : un dossier sans AUCUNE donnée réelle collectée ne peut pas obtenir un score élevé
    if blueprint.metrics.collected_items_count == 0:
        score = min(score, 20) if score is not None else 10
        no_data_warn = (
            "Aucune source web réelle n'a pu être récupérée (dossier 100 % Starter Kit) : "
            "fournissez l'URL du site officiel, ajoutez TAVILY_API_KEY (gratuit) ou activez Google Search sur Google AI Studio."
        )
        if no_data_warn not in warnings:
            warnings.insert(0, no_data_warn)
        summary = "Aucune information réelle collectée pour cette cible (contenus génériques uniquement)."

    report = VerificationReport(
        ran=True,
        relevance_score=score,
        summary=summary,
        actions=actions,
        warnings=warnings,
    )
    blueprint.verification = report
    return report
