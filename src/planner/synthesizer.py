"""Synthétiseur AppBlueprint : compréhension activité/publics, rubriques et séparation stricte Collecté vs Généré."""

from __future__ import annotations

import json
from typing import Any, Literal

from src.config import Settings
from src.models.blueprint import (
    AppBlueprint,
    AppSection,
    ContentItem,
    GenerationMetrics,
    Provenance,
    VisualIdentity,
)
from src.models.collected import CollectedBundle
from src.models.input import EntityType, InputQuery
from src.planner.llm_client import call_llm_json

SYSTEM_PROMPT = """Tu es un architecte produit spécialisé dans la création d'applications mobiles GoodBarber.
À partir de données collectées sur une entité (entreprise, collectivité, association ou personnalité publique),
tu dois produire un JSON STRICT avec les clés suivantes :
- entity_type: "entreprise" | "collectivite" | "association" | "personnalite" | "autre"
- tagline: accroche courte (max 90 caractères)
- activity_summary: résumé clair de l'activité (2-3 phrases)
- target_audiences: liste de 2 à 4 publics cibles précis
- tone: ton éditorial recommandé (ex: "institutionnel et accessible", "chaleureux et local")
- welcome_title: titre de bienvenue généré pour l'écran d'accueil
- welcome_body: court texte d'accueil généré (2-3 phrases) adapté aux usages mobiles
- extra_section_ideas: liste de 1 à 2 objets {"title", "rationale", "body"} représentant des contenus utiles enrichis/générés

RÈGLE ABSOLUE : ne jamais inventer de faits chiffrés, d'adresses ou d'événements non présents dans les données fournies.
Réponds uniquement avec du JSON valide."""


def infer_entity_type(query: InputQuery, bundle: CollectedBundle) -> EntityType:
    if query.entity_type_hint:
        return query.entity_type_hint

    # 1. Priorité aux indices explicites saisis par l'utilisateur (évite les homonymes SIRENE)
    user_text = f"{query.name or ''} {query.description or ''}".lower()
    if any(k in user_text for k in ("mairie", "commune", "ville de", "collectivité", "communauté de communes", "office de tourisme")):
        return "collectivite"
    if any(k in user_text for k in ("association", "festival", "club sportif", "fondation")):
        return "association"

    # 2. Indices Open Data SIRENE : code NAF et nature juridique, plus fiables que les mots-clés
    #    (« commune » dans un résumé Wikipedia ne fait pas d'un guide de randonnée une collectivité)
    for rec in bundle.open_data:
        if rec.category != "open_data_sirene":
            continue
        sd = rec.structured_data
        naf, nj = str(sd.get("activite_principale") or ""), str(sd.get("nature_juridique") or "")
        if sd.get("est_collectivite") or naf.startswith("84") or nj.startswith(("71", "72", "73", "74")):
            return "collectivite"
        if sd.get("est_association") or naf.startswith("94") or nj.startswith("92"):
            return "association"
        if naf:
            return "entreprise"
    for rec in bundle.open_data:
        sd = rec.structured_data
        if sd.get("est_collectivite"):
            return "collectivite"
        if sd.get("est_association"):
            return "association"

    text = " ".join(
        [
            user_text,
            *(p.title for p in bundle.pages[:2]),
            *(p.meta_description for p in bundle.pages[:2]),
            *(r.summary for r in bundle.open_data),
        ]
    ).lower()

    if any(k in text for k in ("mairie", "commune", "ville de", "collectivité", "communauté de communes", "office de tourisme")):
        return "collectivite"
    if any(k in text for k in ("association", "festival", "club sportif", "fondation", "bénévole")):
        return "association"
    if any(k in text for k in ("artiste", "chanteur", "auteur", "conférencier", "sportif", "personnalité", "biographie")):
        return "personnalite"
    if any(k in text for k in ("brasserie", "entreprise", "société", "boutique", "restaurant", "artisan", "sas", "sarl", "commerce")):
        return "entreprise"
    return "autre"


STARTER_KIT_TEMPLATES: dict[EntityType, list[tuple[str, str]]] = {
    "collectivite": [
        (
            "Vie locale & démarches",
            "Retrouvez prochainement ici les informations municipales, démarches administratives et alertes locales. (Contenu modèle généré à compléter.)",
        ),
        (
            "Découvrir le territoire",
            "Présentez les lieux emblématiques, services publics et points d'intérêt accessibles aux habitants et visiteurs. (Contenu modèle généré à compléter.)",
        ),
    ],
    "entreprise": [
        (
            "Notre savoir-faire & nos offres",
            "Présentez ici vos produits phares, prestations ou spécialités afin d'offrir une vitrine mobile claire à vos clients. (Contenu modèle généré à compléter.)",
        ),
        (
            "Actualités & nouveautés",
            "Partagez vos nouveautés, promotions saisonnières et temps forts directement par notification push. (Contenu modèle généré à compléter.)",
        ),
    ],
    "association": [
        (
            "Nos missions & actions",
            "Découvrez les projets portés par l'association et les temps forts de la saison. (Contenu modèle généré à compléter.)",
        ),
        (
            "Nous rejoindre & participer",
            "Expliquez ici comment adhérer, devenir bénévole ou soutenir les prochains événements. (Contenu modèle généré à compléter.)",
        ),
    ],
    "personnalite": [
        (
            "Biographie & parcours",
            "Partagez votre histoire, vos projets majeurs et votre univers avec votre communauté mobile. (Contenu modèle généré à compléter.)",
        ),
        (
            "Actualités & prochains rendez-vous",
            "Annoncez ici vos prochaines sorties, dates, interventions ou contenus exclusifs. (Contenu modèle généré à compléter.)",
        ),
    ],
    "autre": [
        (
            "Présentation du projet",
            "Espace dédié à la présentation de votre activité et de vos services essentiels sur mobile. (Contenu modèle généré à compléter.)",
        ),
        (
            "Dernières actualités",
            "Publiez ici vos annonces importantes pour rester en contact direct avec votre public. (Contenu modèle généré à compléter.)",
        ),
    ],
}


def assess_data_richness(bundle: CollectedBundle) -> Literal["rich", "partial", "empty"]:
    """Évalue automatiquement la richesse des données collectées pour activer ou non le mode Starter Kit."""
    has_web_text = any(bool(p.paragraphs) for p in bundle.pages)
    has_extra = bool(bundle.open_data or bundle.rss_items or bundle.events or bundle.press_articles or bundle.social_links)
    if has_web_text and has_extra:
        return "rich"
    if not bundle.pages and not bundle.open_data and not bundle.rss_items and not bundle.press_articles:
        return "empty"
    return "partial"


def build_recommended_human_questions(
    bundle: CollectedBundle,
    visual_identity: VisualIdentity,
    data_richness: Literal["rich", "partial", "empty"],
) -> list[str]:
    """Liste explicitement les quelques informations factuelles à confirmer (zéro hallucination)."""
    questions: list[str] = []
    if data_richness == "empty":
        questions.append(
            "Présence en ligne quasi inexistante : confirmez le secteur d'activité et 1 à 2 phrases clés sur votre offre."
        )
    if not bundle.addresses and not bundle.contact_emails and not bundle.contact_phones:
        questions.append("Ajoutez vos coordonnées officielles (adresse, téléphone ou email) si vous souhaitez une rubrique Contact/Carte.")
    if visual_identity.provenance.origin == "generated":
        questions.append("Téléversez votre logo officiel ou validez la palette de couleurs générée par défaut.")
    return questions


def _default_audiences_and_tone(entity_type: EntityType) -> tuple[list[str], str]:
    mapping: dict[EntityType, tuple[list[str], str]] = {
        "collectivite": (
            ["Habitants et familles", "Visiteurs et touristes", "Acteurs associatifs locaux"],
            "Institutionnel, clair et orienté service public",
        ),
        "entreprise": (
            ["Clients locaux et fidèles", "Nouveaux prospects mobiles", "Partenaires commerciaux"],
            "Professionnel, engageant et orienté valeur client",
        ),
        "association": (
            ["Adhérents et bénévoles", "Participants aux événements", "Partenaires et grand public"],
            "Convivial, fédérateur et dynamique",
        ),
        "personnalite": (
            ["Communauté et fans", "Médias et organisateurs", "Nouveau public"],
            "Authentique, direct et inspirant",
        ),
        "autre": (
            ["Utilisateurs mobiles", "Communauté locale", "Visiteurs curieux"],
            "Clair, moderne et accessible",
        ),
    }
    return mapping[entity_type]


def _build_bundle_digest_for_llm(query: InputQuery, bundle: CollectedBundle) -> str:
    digest: dict[str, Any] = {
        "input": query.model_dump(),
        "primary_website": bundle.primary_website,
        "pages": [
            {
                "url": p.url,
                "title": p.title,
                "meta_description": p.meta_description,
                "headings": p.headings[:6],
                "paragraphs": p.paragraphs[:3],
            }
            for p in bundle.pages[:3]
        ],
        "open_data": [
            {"source": r.source_name, "summary": r.summary}
            for r in bundle.open_data
        ],
        "rss_titles": [r.title for r in bundle.rss_items[:5]],
        "events": [e.name for e in bundle.events[:5]],
        "social_links": list(bundle.social_links.keys()),
    }
    return json.dumps(digest, ensure_ascii=False, indent=2)[:7000]


def _build_sections(
    query: InputQuery,
    bundle: CollectedBundle,
    entity_type: EntityType,
    welcome_title: str,
    welcome_body: str,
    extra_ideas: list[dict[str, Any]],
) -> list[AppSection]:
    sections: list[AppSection] = []
    app_name = query.display_label()

    # 1. Accueil (généré / synthétisé à partir de la compréhension)
    home_items = [
        ContentItem(
            title=welcome_title,
            summary=f"Bienvenue sur l'application mobile de {app_name}",
            body=welcome_body,
            image_url=bundle.images[0] if bundle.images else None,
            provenance=Provenance(
                origin="generated",
                source_urls=[],
                source_types=["ai_synthesizer"],
                note="Texte d'accueil généré pour offrir une entrée mobile engageante.",
            ),
        )
    ]
    sections.append(
        AppSection(
            id="home",
            title="Accueil",
            section_type="home",
            goodbarber_suggested_type="home",
            rationale="Point d'entrée principal présentant l'identité et les accès rapides.",
            items=home_items,
            provenance=Provenance(
                origin="generated",
                source_types=["architecture_planner"],
                note="Rubrique d'accueil standard générée.",
            ),
        )
    )

    # 2. À propos (priorité aux données collectées : site officiel + Wikipedia + SIRENE)
    about_items: list[ContentItem] = []
    if bundle.pages:
        home_page = bundle.pages[0]
        body_parts = home_page.paragraphs[:3] or ([home_page.meta_description] if home_page.meta_description else [])
        if body_parts:
            about_items.append(
                ContentItem(
                    title=home_page.og_title or home_page.title or f"Présentation de {app_name}",
                    summary=home_page.meta_description or None,
                    body="\n\n".join(body_parts),
                    image_url=home_page.og_image,
                    external_url=home_page.url,
                    provenance=Provenance(
                        origin="collected",
                        source_urls=[home_page.url],
                        source_types=["website"],
                        note="Contenu extrait directement du site officiel.",
                    ),
                )
            )

    for rec in bundle.open_data:
        if rec.summary:
            about_items.append(
                ContentItem(
                    title=f"Données publiques — {rec.source_name}",
                    body=rec.summary,
                    image_url=rec.structured_data.get("thumbnail_url"),
                    external_url=rec.source_url,
                    provenance=Provenance(
                        origin="collected",
                        source_urls=[rec.source_url],
                        source_types=[rec.category],
                        note=f"Information vérifiée issue de {rec.source_name}.",
                    ),
                )
            )

    if not about_items:
        about_items.append(
            ContentItem(
                title=f"À propos de {app_name}",
                body=query.description or f"{app_name} est désormais accessible sur mobile.",
                provenance=Provenance(
                    origin="generated",
                    source_types=["user_input"],
                    note="Présentation synthétisée à partir de la description initiale.",
                ),
            )
        )

    sections.append(
        AppSection(
            id="about",
            title="À propos",
            section_type="about",
            goodbarber_suggested_type="cms_about",
            rationale="Présente l'activité, l'histoire et les informations officielles vérifiées.",
            items=about_items,
            provenance=Provenance(
                origin="collected" if any(i.provenance.origin == "collected" for i in about_items) else "generated",
                source_urls=[u for i in about_items for u in i.provenance.source_urls][:5],
                source_types=["website", "open_data"],
            ),
        )
    )

    # 3. Actualités (RSS + articles de presse + pages internes d'actu)
    news_items: list[ContentItem] = []
    for rss in bundle.rss_items[:6]:
        news_items.append(
            ContentItem(
                title=rss.title,
                summary=rss.summary[:160] if rss.summary else None,
                body=rss.summary or rss.title,
                image_url=rss.image_url,
                date_iso=rss.published_iso,
                external_url=rss.link or rss.source_url,
                tags=["rss"],
                provenance=Provenance(
                    origin="collected",
                    source_urls=[rss.link or rss.source_url],
                    source_types=["rss"],
                    note="Article collecté depuis le flux RSS/Atom officiel.",
                ),
            )
        )
    for press in bundle.press_articles[:4]:
        news_items.append(
            ContentItem(
                title=press.title or "Article de presse",
                summary=press.snippet,
                body=press.snippet or f"Article mentionnant {app_name}.",
                external_url=press.url,
                tags=["presse"],
                provenance=Provenance(
                    origin="collected",
                    source_urls=[press.url],
                    source_types=["press"],
                    note="Article de presse découvert automatiquement.",
                ),
            )
        )
    for page in bundle.pages[1:]:
        if page.paragraphs:
            news_items.append(
                ContentItem(
                    title=page.title or page.headings[0] if page.headings else "Page du site",
                    summary=page.meta_description or None,
                    body="\n\n".join(page.paragraphs[:2]),
                    image_url=page.og_image,
                    external_url=page.url,
                    tags=["web"],
                    provenance=Provenance(
                        origin="collected",
                        source_urls=[page.url],
                        source_types=["website"],
                        note="Contenu extrait d'une page interne du site.",
                    ),
                )
            )

    if news_items:
        sections.append(
            AppSection(
                id="news",
                title="Actualités",
                section_type="articles",
                goodbarber_suggested_type="cms_articles",
                rationale="Centralise les actualités officielles, flux RSS et retombées presse.",
                items=news_items[:10],
                provenance=Provenance(
                    origin="collected",
                    source_urls=[i.provenance.source_urls[0] for i in news_items[:5] if i.provenance.source_urls],
                    source_types=["rss", "press", "website"],
                ),
            )
        )

    # 4. Agenda / Événements (si JSON-LD Event trouvés)
    if bundle.events:
        event_items = [
            ContentItem(
                title=ev.name,
                body=ev.description or f"Événement organisé par {app_name}.",
                date_iso=ev.start_date,
                image_url=ev.image_url,
                external_url=ev.url,
                location={"name": ev.location_name or "", "address": ev.address or ""} if (ev.location_name or ev.address) else None,
                provenance=Provenance(
                    origin="collected",
                    source_urls=[ev.source_url],
                    source_types=["website"],
                    note="Événement extrait depuis les données structurées Schema.org (JSON-LD).",
                ),
            )
            for ev in bundle.events[:8]
        ]
        sections.append(
            AppSection(
                id="events",
                title="Agenda & Événements",
                section_type="events",
                goodbarber_suggested_type="cms_events",
                rationale="Permet aux utilisateurs mobiles de suivre les rendez-vous et dates clés.",
                items=event_items,
                provenance=Provenance(
                    origin="collected",
                    source_urls=[e.source_url for e in bundle.events[:3]],
                    source_types=["website"],
                ),
            )
        )

    # 4b. Vidéos (si chaîne YouTube RSS collectée)
    if bundle.youtube_videos:
        video_items = [
            ContentItem(
                title=vid.title,
                summary=vid.summary[:160] if vid.summary else None,
                body=vid.summary or vid.title,
                image_url=vid.image_url,
                date_iso=vid.published_iso,
                external_url=vid.link or vid.source_url,
                tags=["youtube", "video"],
                provenance=Provenance(
                    origin="collected",
                    source_urls=[vid.link or vid.source_url],
                    source_types=["rss", "social"],
                    note="Vidéo collectée depuis le flux RSS natif YouTube.",
                ),
            )
            for vid in bundle.youtube_videos[:6]
        ]
        sections.append(
            AppSection(
                id="videos",
                title="Vidéos",
                section_type="videos",
                goodbarber_suggested_type="cms_videos",
                rationale="Met en valeur les vidéos officielles directement dans l'application mobile.",
                items=video_items,
                provenance=Provenance(
                    origin="collected",
                    source_urls=[bundle.youtube_videos[0].source_url],
                    source_types=["rss", "social"],
                ),
            )
        )

    # 5. Carte & Infos pratiques (si adresse ou coordonnées GPS trouvées)
    if bundle.addresses or bundle.coordinates or bundle.contact_emails or bundle.contact_phones:
        loc_dict: dict[str, str | float] = {}
        if bundle.addresses:
            loc_dict["address"] = bundle.addresses[0]
        if bundle.coordinates:
            loc_dict["lat"] = bundle.coordinates["lat"]
            loc_dict["lng"] = bundle.coordinates["lng"]

        contact_lines = []
        if bundle.addresses:
            contact_lines.append(f"Adresse : {bundle.addresses[0]}")
        if bundle.contact_phones:
            contact_lines.append(f"Téléphone : {bundle.contact_phones[0]}")
        if bundle.contact_emails:
            contact_lines.append(f"Email : {bundle.contact_emails[0]}")
        if bundle.primary_website:
            contact_lines.append(f"Site web : {bundle.primary_website}")

        source_urls = [
            s.url
            for s in bundle.sources
            if s.status == "ok" and s.category in ("website", "open_data_sirene", "open_data_osm")
        ][:3]
        sections.append(
            AppSection(
                id="map_contact",
                title="Infos pratiques & Carte",
                section_type="map" if bundle.coordinates else "contact",
                goodbarber_suggested_type="cms_map" if bundle.coordinates else "contact",
                rationale="Facilite la localisation GPS et la prise de contact directe depuis le mobile.",
                items=[
                    ContentItem(
                        title=f"Nous trouver — {app_name}",
                        body="\n".join(contact_lines),
                        location=loc_dict or None,
                        external_url=bundle.primary_website,
                        provenance=Provenance(
                            origin="collected" if source_urls else "generated",
                            source_urls=source_urls,
                            source_types=["website", "open_data_sirene", "open_data_osm"],
                            note="Coordonnées croisées entre site officiel et Open Data (SIRENE / OSM).",
                        ),
                    )
                ],
                provenance=Provenance(
                    origin="collected" if source_urls else "generated",
                    source_urls=source_urls,
                    source_types=["website", "open_data"],
                ),
            )
        )

    # 6. Réseaux sociaux (si liens détectés)
    if bundle.social_links:
        social_items = [
            ContentItem(
                title=platform.capitalize(),
                body=f"Suivre {app_name} sur {platform.capitalize()}",
                external_url=url,
                provenance=Provenance(
                    origin="collected",
                    source_urls=[url],
                    source_types=["social"],
                    note="Lien officiel détecté sur le site web ou via recherche.",
                ),
            )
            for platform, url in bundle.social_links.items()
        ]
        sections.append(
            AppSection(
                id="social",
                title="Réseaux sociaux",
                section_type="social",
                goodbarber_suggested_type="social_links",
                rationale="Regroupe toute la présence sociale de l'entité au même endroit.",
                items=social_items,
                provenance=Provenance(
                    origin="collected",
                    source_urls=list(bundle.social_links.values())[:5],
                    source_types=["social"],
                ),
            )
        )

    # 7. Rubrique enrichie/proposée par l'IA (explicitement marquée 'generated')
    for idx, idea in enumerate(extra_ideas[:2], start=1):
        title = str(idea.get("title") or "").strip()
        body = str(idea.get("body") or "").strip()
        rationale = str(idea.get("rationale") or "Rubrique complémentaire proposée pour enrichir l'expérience mobile.").strip()
        if title and body:
            sections.append(
                AppSection(
                    id=f"enriched_{idx}",
                    title=title,
                    section_type="articles",
                    goodbarber_suggested_type="cms_articles",
                    rationale=rationale,
                    items=[
                        ContentItem(
                            title=title,
                            body=body,
                            provenance=Provenance(
                                origin="generated",
                                source_types=["ai_synthesizer"],
                                note="Contenu éditorial généré/enrichi par l'IA (à valider avant publication).",
                            ),
                        )
                    ],
                    provenance=Provenance(
                        origin="generated",
                        source_types=["ai_synthesizer"],
                        note="Suggestion de rubrique générée par l'IA.",
                    ),
                )
            )

    # 8. Mode Cold Start / Starter Kit : si aucun article/actualité collecté ni enrichi, créer des modèles métier 100% taggés 'generated'
    has_article_section = any(s.section_type == "articles" and s.items for s in sections)
    if not has_article_section:
        starter_items = [
            ContentItem(
                title=f"{tpl_title} — {app_name}",
                summary=tpl_body[:140],
                body=tpl_body,
                tags=["starter_kit", "a_completer"],
                provenance=Provenance(
                    origin="generated",
                    source_types=["starter_kit_generator"],
                    note="Modèle de démarrage généré en l'absence d'actualités collectées (zéro fait inventé).",
                ),
            )
            for tpl_title, tpl_body in STARTER_KIT_TEMPLATES[entity_type]
        ]
        sections.append(
            AppSection(
                id="starter_articles",
                title="À la une (Starter Kit)",
                section_type="articles",
                goodbarber_suggested_type="cms_articles",
                rationale="Contenus modèles prêts à éditer pour garantir une application navigable même sans présence en ligne préalable.",
                items=starter_items,
                provenance=Provenance(
                    origin="generated",
                    source_types=["starter_kit_generator"],
                    note="Mode Cold Start activé : aucune actualité publique trouvée.",
                ),
            )
        )

    return sections


async def synthesize_blueprint(
    query: InputQuery,
    bundle: CollectedBundle,
    visual_identity: VisualIdentity,
    metrics: GenerationMetrics,
    settings: Settings,
) -> AppBlueprint:
    """Produit le AppBlueprint final en combinant faits collectés et synthèse IA (ou heuristique)."""
    app_name = query.display_label()
    inferred_type = infer_entity_type(query, bundle)
    default_audiences, default_tone = _default_audiences_and_tone(inferred_type)

    llm_data: dict[str, Any] = {}
    llm_resp = None
    try:
        llm_resp = await call_llm_json(
            SYSTEM_PROMPT,
            _build_bundle_digest_for_llm(query, bundle),
            settings,
        )
    except Exception:
        llm_resp = None

    if llm_resp is not None:
        llm_data = llm_resp.data
        metrics.llm_provider = llm_resp.provider
        metrics.llm_model = llm_resp.model
        metrics.llm_input_tokens += llm_resp.input_tokens
        metrics.llm_output_tokens += llm_resp.output_tokens
        metrics.estimated_cost_usd = round(metrics.estimated_cost_usd + llm_resp.estimated_cost_usd, 6)
    else:
        metrics.llm_provider = "none"
        metrics.llm_model = "heuristic-fallback"

    entity_type: EntityType = llm_data.get("entity_type") if llm_data.get("entity_type") in (
        "entreprise",
        "collectivite",
        "association",
        "personnalite",
        "autre",
    ) else inferred_type

    tagline = str(llm_data.get("tagline") or "").strip() or (
        (bundle.pages[0].meta_description[:88] if bundle.pages and bundle.pages[0].meta_description else None)
        or f"L'application mobile officielle de {app_name}"
    )

    activity_summary = str(llm_data.get("activity_summary") or "").strip() or (
        (bundle.open_data[0].summary if bundle.open_data else None)
        or (bundle.pages[0].meta_description if bundle.pages and bundle.pages[0].meta_description else None)
        or query.description
        or f"Application mobile centralisant les informations, actualités et services de {app_name}."
    )

    target_audiences = llm_data.get("target_audiences") or default_audiences
    tone = str(llm_data.get("tone") or default_tone)

    welcome_title = str(llm_data.get("welcome_title") or f"Bienvenue chez {app_name}")
    welcome_body = str(
        llm_data.get("welcome_body")
        or f"Retrouvez toutes les informations essentielles, actualités et accès pratiques de {app_name} directement sur votre mobile."
    )
    extra_ideas = llm_data.get("extra_section_ideas") or []

    sections = _build_sections(
        query=query,
        bundle=bundle,
        entity_type=entity_type,
        welcome_title=welcome_title,
        welcome_body=welcome_body,
        extra_ideas=extra_ideas if isinstance(extra_ideas, list) else [],
    )

    contact = {
        "email": bundle.contact_emails[0] if bundle.contact_emails else None,
        "phone": bundle.contact_phones[0] if bundle.contact_phones else None,
        "address": bundle.addresses[0] if bundle.addresses else None,
        "website": bundle.primary_website,
    }

    metrics.data_richness = assess_data_richness(bundle)
    metrics.recommended_human_questions = build_recommended_human_questions(
        bundle, visual_identity, metrics.data_richness
    )

    blueprint = AppBlueprint(
        app_name=app_name,
        entity_type=entity_type,
        tagline=tagline,
        activity_summary=activity_summary,
        target_audiences=list(target_audiences),
        tone=tone,
        language=query.language,
        contact=contact,
        social_links=bundle.social_links,
        visual_identity=visual_identity,
        sections=sections,
        metrics=metrics,
    )
    blueprint.recount_provenance()
    return blueprint
