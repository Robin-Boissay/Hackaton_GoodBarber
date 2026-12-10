"""Tests du pipeline hybride Gemini 3.5 Flash-Lite (Collecte Grounded + APIs sûres + Vérification finale)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.adapters.goodbarber_export import blueprint_to_goodbarber_payload, validate_against_contract
from src.collectors import gemini_collector, orchestrator
from src.config import Settings
from src.models.collected import CollectedBundle, CollectedSource, ExtractedPage, OpenDataRecord
from src.models.input import InputQuery
from src.pipeline import run_data_pipeline
from src.planner import llm_client, verifier


def test_settings_auto_enables_gemini_3_5_flash_lite() -> None:
    s_no_key = Settings(llm_provider="auto", gemini_api_key="")
    assert s_no_key.effective_llm_provider == "none"
    assert not s_no_key.gemini_active
    assert s_no_key.gemini_model == "gemini-3.5-flash-lite"

    s_with_key = Settings(llm_provider="auto", gemini_api_key="test-key-123")
    assert s_with_key.effective_llm_provider == "gemini"
    assert s_with_key.gemini_active
    assert s_with_key.gemini_model == "gemini-3.5-flash-lite"

    s_disabled = Settings(llm_provider="none", gemini_api_key="test-key-123")
    assert s_disabled.effective_llm_provider == "none"
    assert not s_disabled.gemini_active


def test_parse_gemini_body_skips_thought_parts_and_extracts_grounding() -> None:
    body = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"text": "Réflexion interne...", "thought": True},
                        {"text": '```json\n{"official_website": "https://corsica-ferries.fr"}\n```'},
                    ]
                },
                "groundingMetadata": {
                    "webSearchQueries": ["Corsica Ferries site officiel"],
                    "groundingChunks": [
                        {"web": {"uri": "https://www.corsica-ferries.fr", "title": "Corsica Ferries"}},
                        {"web": {"uri": "https://www.corsica-ferries.fr", "title": "Doublon"}},
                    ],
                },
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 1000,
            "candidatesTokenCount": 300,
            "thoughtsTokenCount": 200,
        },
    }
    resp = llm_client._parse_gemini_body(body, "gemini-3.5-flash-lite")
    assert resp.data == {"official_website": "https://corsica-ferries.fr"}
    assert resp.input_tokens == 1000
    assert resp.output_tokens == 500  # 300 + 200 thoughts
    assert len(resp.grounding_urls) == 1
    assert resp.grounding_urls[0]["url"] == "https://www.corsica-ferries.fr"
    assert resp.search_queries == ["Corsica Ferries site officiel"]
    # 1000 * 0.30/1M + 500 * 2.50/1M = 0.0003 + 0.00125 = 0.00155
    assert resp.estimated_cost_usd == pytest.approx(0.00155, abs=1e-6)


@pytest.mark.asyncio
async def test_hybrid_gemini_pipeline_collects_geocodes_and_verifies(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Vérifie le flux complet :
    - Appel Gemini #1 (Collecteur Google Search)
    - APIs sûres uniquement (Site web, SIRENE, API Adresse) — APIs bruitées NON appelées
    - Pas d'appel LLM intermédiaire redondant
    - Appel Gemini #2 (Vérificateur final) qui filtre les hors-sujets/photos/sociaux
    - Export GoodBarber MCP strictement valide
    """
    cfg = Settings(
        llm_provider="auto",
        gemini_api_key="fake-key",
        gemini_model="gemini-3.5-flash-lite",
        gemini_enable_search_collector=True,
        gemini_enable_verifier=True,
        tavily_api_key="",
        serper_api_key="",
        brave_search_api_key="",
    )

    # 1. Mock Appel Gemini #1 (Collecteur Search Grounding)
    mock_grounded = AsyncMock(
        return_value=llm_client.LLMResponse(
            data={
                "official_website": "https://www.corsica-ferries.fr",
                "app_name": "Corsica Ferries",
                "entity_type": "entreprise",
                "sector": "collectivite_tourisme",
                "tagline": "Traversées maritimes vers la Corse et la Sardaigne",
                "activity_summary": "Corsica Ferries assure les liaisons maritimes entre le continent, la Corse, la Sardaigne et les Baléares.",
                "about_paragraphs": [
                    "Compagnie maritime privée spécialisée dans les traversées vers la Corse.",
                    "Flotte de navires rapides et ferries offrant confort et services à bord.",
                ],
                "target_audiences": ["Voyageurs vers la Corse", "Résidents insulaires"],
                "tone": "Chaleureux et pratique",
                "welcome_title": "Bienvenue à bord",
                "welcome_body": "Préparez vos traversées et suivez nos actualités depuis votre mobile.",
                "contact": {
                    "address": "5 B Avenue Pascal Lota, 20200 Bastia",
                    "phone": "+33 4 95 32 95 95",
                    "email": "contact@corsica-ferries.fr",
                    "opening_hours": "Lun-Dim 08h00-20h00",
                },
                "social_links": {
                    "instagram": "https://www.instagram.com/corsicaferries/",
                    "facebook": "https://www.facebook.com/homonyme-erreur/",
                },
                "articles": [
                    {
                        "title": "Ouverture des réservations été 2027",
                        "summary": "Les traversées estivales sont ouvertes à la réservation.",
                        "body": "Corsica Ferries ouvre dès aujourd'hui les réservations pour la saison été 2027.",
                        "date_iso": "2026-12-09T10:00:00+01:00",
                        "source_url": "https://www.corsica-ferries.fr/actu/ete-2027",
                    },
                    {
                        "title": "Bateau bloqué par une grève — spam agrégateur",
                        "summary": "Fait divers négatif hors-sujet pour l'application.",
                        "body": "Contenu négatif à filtrer par le vérificateur final.",
                        "date_iso": "2026-11-10T09:00:00+01:00",
                        "source_url": "https://spam-news.invalid/greve",
                    },
                ],
                "events": [
                    {
                        "name": "Inauguration ligne Sète - Ajaccio",
                        "description": "Départ inaugural depuis le port de Sète.",
                        "start_date": "2026-12-20T09:00:00+01:00",
                        "end_date": "2026-12-20T18:00:00+01:00",
                        "location_name": "Port de Bastia",
                        "address": "5 B Avenue Pascal Lota, 20200 Bastia",
                        "source_url": "https://www.corsica-ferries.fr/agenda",
                    }
                ],
                "places": [
                    {
                        "name": "Gare Maritime de Bastia",
                        "description": "Embarquement principal en Haute-Corse.",
                        "address": "Quai Nord, 20200 Bastia",
                        "phone": "+33 4 95 32 95 95",
                        "website": "https://www.corsica-ferries.fr",
                        "source_url": "https://www.corsica-ferries.fr/ports/bastia",
                    }
                ],
            },
            provider="gemini",
            model="gemini-3.5-flash-lite",
            input_tokens=1200,
            output_tokens=600,
            estimated_cost_usd=0.00186,
            grounding_urls=[
                {"url": "https://www.corsica-ferries.fr", "title": "Corsica Ferries"},
                {"url": "https://www.corsica-ferries.fr/ports/bastia", "title": "Port de Bastia"},
            ],
            search_queries=["Corsica Ferries officiel"],
        )
    )
    monkeypatch.setattr(gemini_collector, "call_gemini_grounded_json", mock_grounded)

    # Interdire l'appel aux collecteurs bruités en mode Gemini actif
    forbidden = AsyncMock(side_effect=AssertionError("Collecteur bruité ne doit pas être appelé en mode Gemini"))
    monkeypatch.setattr(orchestrator, "fetch_google_news_rss", forbidden)
    monkeypatch.setattr(orchestrator, "fetch_wikipedia_summary", forbidden)
    monkeypatch.setattr(orchestrator, "fetch_wikidata_entity", forbidden)
    monkeypatch.setattr(orchestrator, "discover_web_sources", forbidden)

    # Interdire l'appel LLM intermédiaire dans synthesizer (2 appels Gemini max)
    from src.planner import synthesizer as synth_mod
    monkeypatch.setattr(synth_mod, "call_llm_json", AsyncMock(side_effect=AssertionError("Appel LLM redondant")))

    # Mock APIs sûres : SIRENE, Crawl site officiel, API Adresse, validation HEAD images
    sirene_rec = OpenDataRecord(
        source_name="API Recherche d'entreprises (data.gouv.fr)",
        source_url="https://recherche-entreprises.api.gouv.fr/search?q=Corsica+Ferries",
        category="open_data_sirene",
        summary="CORSICA FERRIES (SIREN 496320151) — Code NAF 50.10Z, Bastia.",
        structured_data={
            "nom_complet": "CORSICA FERRIES",
            "siren": "496320151",
            "activite_principale": "50.10Z",
            "adresse": "5 B AV PASCAL LOTA 20200 BASTIA",
            "code_postal": "20200",
            "commune": "BASTIA",
            "latitude": 42.7028,
            "longitude": 9.4508,
        },
    )
    monkeypatch.setattr(
        orchestrator,
        "fetch_sirene_company",
        AsyncMock(return_value=(sirene_rec, CollectedSource(url=sirene_rec.source_url, category="open_data_sirene", status="ok"))),
    )

    page = ExtractedPage(
        url="https://www.corsica-ferries.fr",
        title="Corsica Ferries",
        meta_description="Traversées vers la Corse",
        css_colors=["#0B2C5F", "#F6E300"],
        logo_candidates=["https://www.corsica-ferries.fr/logo.png"],
        paragraphs=["Voyagez vers la Corse avec Corsica Ferries."],
        images=[
            "https://www.corsica-ferries.fr/img/ferry-corse.jpg",
            "https://www.corsica-ferries.fr/img/partenaire-pub.png",
        ],
        image_titles={
            "https://www.corsica-ferries.fr/img/ferry-corse.jpg": "Navire Corsica Ferries en mer",
            "https://www.corsica-ferries.fr/img/partenaire-pub.png": "Logo partenaire publicitaire",
        },
    )
    monkeypatch.setattr(
        orchestrator,
        "crawl_website",
        AsyncMock(return_value=([page], [], [], [CollectedSource(url=page.url, category="website", status="ok")])),
    )

    geo_rec = OpenDataRecord(
        source_name="API Adresse (data.gouv.fr)",
        source_url="https://api-adresse.data.gouv.fr/search/?q=Bastia",
        category="open_data_adresse",
        summary="Localisation vérifiée : 20200 Bastia",
        structured_data={"label": "5 B Avenue Pascal Lota 20200 Bastia", "lat": 42.7028, "lng": 9.4508},
    )
    monkeypatch.setattr(
        orchestrator,
        "fetch_api_adresse_fr",
        AsyncMock(return_value=(geo_rec, CollectedSource(url=geo_rec.source_url, category="open_data_adresse", status="ok"))),
    )
    monkeypatch.setattr(
        orchestrator,
        "_validate_image_urls",
        AsyncMock(side_effect=lambda urls, client, max_valid=10: urls[:max_valid]),
    )

    # Éviter le téléchargement réseau réel du logo pendant build_visual_identity
    from src.planner import branding as branding_mod
    monkeypatch.setattr(
        branding_mod,
        "_fetch_valid_logo",
        AsyncMock(side_effect=lambda candidates, client: (candidates[0] if candidates else None, None)),
    )

    # 2. Mock Appel Gemini #2 (Vérificateur final)
    mock_verifier = AsyncMock(
        return_value=llm_client.LLMResponse(
            data={
                "relevance_score": 94,
                "summary": "1 article négatif/spam, 1 visuel partenaire et 1 compte Facebook homonyme ont été retirés.",
                "identity_fixes": {
                    "app_name": None,
                    "entity_type": None,
                    "sector": "collectivite_tourisme",
                    "tagline": None,
                    "activity_summary": None,
                },
                "drop_items": [
                    {"section_id": "news", "index": 1, "reason": "Article négatif/spam hors-sujet pour l'app"}
                ],
                "drop_photo_indices": [
                    {"index": 1, "reason": "Logo publicitaire partenaire sans rapport avec la galerie"}
                ],
                "drop_social_platforms": [
                    {"platform": "facebook", "reason": "Compte Facebook homonyme"}
                ],
                "warnings": [],
                "recommended_human_questions": [],
            },
            provider="gemini",
            model="gemini-3.5-flash-lite",
            input_tokens=800,
            output_tokens=200,
            estimated_cost_usd=0.00074,
        )
    )
    monkeypatch.setattr(verifier, "call_gemini_strict_json", mock_verifier)

    out_gb = tmp_path / "gb.json"
    out_md = tmp_path / "SYNTHESE.md"
    bp, bundle, report_md = await run_data_pipeline(
        InputQuery(name="Corsica Ferries"),
        settings=cfg,
        out_goodbarber_path=out_gb,
        out_report_path=out_md,
    )

    # Vérifier que les 2 appels Gemini ont bien tourné
    assert mock_grounded.await_count == 1
    assert mock_verifier.await_count == 1

    # Vérifier le nettoyage appliqué par le vérificateur final
    assert bp.verification is not None and bp.verification.ran is True
    assert bp.verification.relevance_score == 94
    assert len(bp.verification.actions) >= 3

    news_sec = next(s for s in bp.sections if s.id == "news")
    assert len(news_sec.items) == 1
    assert "été 2027" in news_sec.items[0].title

    assert bundle.images == ["https://www.corsica-ferries.fr/img/ferry-corse.jpg"]
    assert "facebook" not in bp.social_links
    assert "instagram" in bp.social_links

    # Vérifier le cumul des tokens/coûts des 2 appels Gemini
    assert bp.metrics.llm_provider == "gemini"
    assert bp.metrics.llm_model == "gemini-3.5-flash-lite"
    assert bp.metrics.llm_input_tokens == 2000
    assert bp.metrics.llm_output_tokens == 800
    assert bp.metrics.estimated_cost_usd == pytest.approx(0.0026, abs=1e-6)
    assert "5_verify_relevance" in bp.metrics.duration_by_step_sec

    # Vérifier la conformité stricte au contrat MCP + vraie date de fin d'événement + géocodage
    payload = blueprint_to_goodbarber_payload(bp, bundle)
    contract = validate_against_contract(payload)
    assert contract["ok"], contract["errors"]
    assert payload.identity.sector == "collectivite_tourisme"
    assert len(payload.contents.events) == 1
    assert payload.contents.events[0].starts_at == "2026-12-20T09:00:00+01:00"
    assert payload.contents.events[0].ends_at == "2026-12-20T18:00:00+01:00"
    assert len(payload.contents.places) >= 2  # Siège + Gare Maritime de Bastia
    assert payload.contents.places[0].latitude == pytest.approx(42.7028)
    assert "Audit & Vérification de pertinence (Gemini)" in report_md
    assert "94/100" in report_md


@pytest.mark.asyncio
async def test_fallback_when_gemini_disabled() -> None:
    """Sans clé Gemini, le pipeline reste 100 % fonctionnel en mode hors-ligne / heuristique."""
    cfg = Settings(llm_provider="auto", gemini_api_key="")
    offline = CollectedBundle(
        query_label="Atelier Test",
        primary_website="https://atelier.example",
        sources=[CollectedSource(url="https://atelier.example", category="website", status="ok")],
        pages=[ExtractedPage(url="https://atelier.example", title="Atelier Test", paragraphs=["Créations locales."])],
    )
    bp, bundle, _ = await run_data_pipeline(InputQuery(name="Atelier Test"), settings=cfg, offline_bundle=offline)
    assert bp.metrics.llm_provider == "none"
    assert bp.verification is None
    assert validate_against_contract(blueprint_to_goodbarber_payload(bp, bundle))["ok"]


@pytest.mark.asyncio
async def test_free_tier_429_does_not_hallucinate_on_empty_bundle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Si aucune source réelle n'est trouvée, le synthétiseur n'invente rien et le vérificateur plafonne le score <= 20."""
    cfg = Settings(llm_provider="auto", gemini_api_key="fake-free-tier", gemini_model="gemini-3.5-flash-lite")
    empty_bundle = CollectedBundle(
        query_label="Entite Introuvable",
        sources=[
            CollectedSource(
                url="gemini://google_search/gemini-3.5-flash-lite",
                category="gemini_search",
                status="failed",
                error="HTTP 429 (quota Google Search Grounding = 0 sur clé Free Tier)",
            )
        ],
    )
    from src.planner import synthesizer as synth_mod
    monkeypatch.setattr(synth_mod, "call_llm_json", AsyncMock(side_effect=AssertionError("Ne doit pas appeler le LLM sur un bundle vide")))
    monkeypatch.setattr(
        verifier,
        "call_gemini_strict_json",
        AsyncMock(
            return_value=llm_client.LLMResponse(
                data={"relevance_score": 80, "summary": "Starter kit", "warnings": []},
                provider="gemini",
                model="gemini-3.5-flash-lite",
                input_tokens=400,
                output_tokens=100,
                estimated_cost_usd=0.00037,
            )
        ),
    )

    bp, bundle, _ = await run_data_pipeline(
        InputQuery(name="Entite Introuvable"),
        settings=cfg,
        offline_bundle=empty_bundle,
    )
    assert bp.metrics.collected_items_count == 0
    assert bp.verification is not None and bp.verification.ran
    assert (bp.verification.relevance_score or 100) <= 20
    assert any("429" in q or "Free Tier" in q for q in bp.metrics.recommended_human_questions)
    assert validate_against_contract(blueprint_to_goodbarber_payload(bp, bundle))["ok"]


@pytest.mark.asyncio
async def test_option1_tavily_plus_gemini_free_tier_skips_429_grounding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Option 1 : si TAVILY_API_KEY est définie, on appelle Tavily + extraction Gemini Free Tier sans tenter google_search (évite le 429)."""
    cfg = Settings(
        llm_provider="auto",
        gemini_api_key="fake-free-tier",
        gemini_model="gemini-3.5-flash-lite",
        tavily_api_key="tvly-fake-key",
    )
    # google_search grounding NE DOIT PAS être appelé quand Tavily est configuré
    monkeypatch.setattr(
        orchestrator,
        "fetch_with_gemini",
        AsyncMock(side_effect=AssertionError("Ne doit pas appeler google_search quand TAVILY_API_KEY est définie")),
    )
    monkeypatch.setattr(
        orchestrator,
        "discover_web_sources",
        AsyncMock(
            return_value=[
                CollectedSource(
                    url="https://www.amuvrellarandonnee.fr",
                    category="web_search",
                    label="tavily",
                    title="A Muvrella Randonnée — Guide en Corse",
                    snippet="Randonnées guidées en montagne corse au départ de Solaro et Corte.",
                    status="ok",
                ),
                CollectedSource(
                    url="https://www.instagram.com/amuvrellarandonnee/",
                    category="social",
                    label="tavily",
                    title="Instagram A Muvrella",
                    status="ok",
                ),
            ]
        ),
    )
    monkeypatch.setattr(
        orchestrator,
        "fetch_sirene_company",
        AsyncMock(return_value=(None, CollectedSource(url="sirene://none", category="open_data_sirene", status="skipped"))),
    )
    page = ExtractedPage(
        url="https://www.amuvrellarandonnee.fr",
        title="A Muvrella Randonnée",
        meta_description="Accompagnateur en montagne en Corse.",
        css_colors=["#2E5E4E", "#E07A5F"],
        logo_candidates=["https://www.amuvrellarandonnee.fr/logo.png"],
        paragraphs=["Découvrez la Corse autrement avec A Muvrella Randonnée."],
        images=["https://www.amuvrellarandonnee.fr/bavella.jpg"],
    )
    monkeypatch.setattr(
        orchestrator,
        "crawl_website",
        AsyncMock(return_value=([page], [], [], [CollectedSource(url=page.url, category="website", status="ok")])),
    )
    geo_rec = OpenDataRecord(
        source_name="API Adresse",
        source_url="https://api-adresse.data.gouv.fr/search/?q=20240+Solaro",
        category="open_data_adresse",
        summary="20240 Solaro",
        structured_data={"label": "20240 Solaro", "lat": 41.904, "lng": 9.327},
    )
    monkeypatch.setattr(
        orchestrator,
        "fetch_api_adresse_fr",
        AsyncMock(return_value=(geo_rec, CollectedSource(url=geo_rec.source_url, category="open_data_adresse", status="ok"))),
    )
    monkeypatch.setattr(
        orchestrator,
        "_validate_image_urls",
        AsyncMock(side_effect=lambda urls, client, max_valid=10: urls[:max_valid]),
    )
    from src.planner import branding as branding_mod
    monkeypatch.setattr(
        branding_mod,
        "_fetch_valid_logo",
        AsyncMock(side_effect=lambda candidates, client: (candidates[0] if candidates else None, None)),
    )
    monkeypatch.setattr(
        gemini_collector,
        "call_gemini_strict_json",
        AsyncMock(
            return_value=llm_client.LLMResponse(
                data={
                    "official_website": "https://www.amuvrellarandonnee.fr",
                    "app_name": "A Muvrella Randonnée",
                    "entity_type": "entreprise",
                    "sector": "collectivite_tourisme",
                    "tagline": "Randonnées guidées en Corse",
                    "activity_summary": "Accompagnateur en montagne proposant des randonnées guidées en Corse.",
                    "about_paragraphs": ["Découvrez la Corse autrement avec A Muvrella Randonnée."],
                    "target_audiences": ["Randonneurs", "Touristes en Corse"],
                    "tone": "Authentique et nature",
                    "contact": {"address": "20240 Solaro", "phone": "+33 6 00 00 00 00"},
                    "social_links": {"instagram": "https://www.instagram.com/amuvrellarandonnee/"},
                    "articles": [
                        {
                            "title": "Sorties randonnée Bavella",
                            "summary": "Découverte des aiguilles de Bavella.",
                            "body": "Randonnées accompagnées dans le massif de Bavella.",
                            "source_url": "https://www.amuvrellarandonnee.fr",
                        }
                    ],
                    "events": [],
                    "places": [],
                },
                provider="gemini",
                model="gemini-3.5-flash-lite",
                input_tokens=900,
                output_tokens=300,
                estimated_cost_usd=0.00102,
            )
        ),
    )
    monkeypatch.setattr(
        verifier,
        "call_gemini_strict_json",
        AsyncMock(
            return_value=llm_client.LLMResponse(
                data={"relevance_score": 92, "summary": "Dossier pertinent et vérifié.", "warnings": []},
                provider="gemini",
                model="gemini-3.5-flash-lite",
                input_tokens=600,
                output_tokens=120,
                estimated_cost_usd=0.00048,
            )
        ),
    )

    bp, bundle, _ = await run_data_pipeline(InputQuery(name="A murvella randonnée"), settings=cfg)
    assert bundle.primary_website == "https://www.amuvrellarandonnee.fr"
    assert bp.app_name == "A Muvrella Randonnée"
    assert "instagram" in bp.social_links
    assert bp.verification is not None and bp.verification.relevance_score == 92
    assert validate_against_contract(blueprint_to_goodbarber_payload(bp, bundle))["ok"]


@pytest.mark.asyncio
async def test_chez_papa_corte_rejects_paris_homonym_and_supports_social_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cas réel « Chez Papa » à Corte (sans site web) face à « Chez Papa Paris » :
    - Point 1 : la ville renseignée ('Corte') est incluse dans Tavily et géocodée (20250) pour filtrer SIRENE
    - Point 3 : réseaux sociaux seuls (no_official_website ou Instagram fourni sans site) -> aucun crawl de site homonyme
    - Point 4 : les résultats Tavily mentionnant Paris sans Corte sont écartés comme homonymes géographiques
    """
    cfg = Settings(
        llm_provider="auto",
        gemini_api_key="fake-free-tier",
        gemini_model="gemini-3.5-flash-lite",
        tavily_api_key="tvly-fake-key",
    )

    captured_tavily_queries: list[str] = []
    captured_sirene_cp: list[str | None] = []

    async def fake_discover(q: str, client, settings, limit: int = 8):
        captured_tavily_queries.append(q)
        return [
            CollectedSource(
                url="https://www.chez-papa.com",
                category="web_search",
                label="tavily",
                title="Chez Papa — Restaurants du Sud-Ouest à Paris",
                snippet="Découvrez nos restaurants Chez Papa à Paris 10e, Paris 14e et Île-de-France.",
                status="ok",
            ),
            CollectedSource(
                url="https://www.tripadvisor.fr/Restaurant_Review-Corte-Chez_Papa.html",
                category="directory",
                label="tavily",
                title="Chez Papa, Corte — Restaurant Corse",
                snippet="Cuisine familiale et spécialités corses au cœur de Corte (20250).",
                status="ok",
            ),
        ]

    async def fake_sirene(q: str, client, cache=None, code_postal=None):
        captured_sirene_cp.append(code_postal)
        rec = OpenDataRecord(
            source_name="API Recherche d'entreprises (data.gouv.fr)",
            source_url=f"https://recherche-entreprises.api.gouv.fr/search?q={q}&code_postal={code_postal}",
            category="open_data_sirene",
            summary="CHEZ PAPA — Code NAF 56.10A, 20250 Corte.",
            structured_data={
                "nom_complet": "CHEZ PAPA",
                "siren": "999888777",
                "activite_principale": "56.10A",
                "adresse": "10 Cours Paoli 20250 Corte",
                "code_postal": "20250",
                "commune": "CORTE",
                "latitude": 42.3065,
                "longitude": 9.1503,
            },
        )
        return rec, CollectedSource(url=rec.source_url, category="open_data_sirene", status="ok")

    async def fake_adresse(q: str, client, cache=None):
        rec = OpenDataRecord(
            source_name="API Adresse",
            source_url="https://api-adresse.data.gouv.fr/search/?q=Corte",
            category="open_data_adresse",
            summary="Corte 20250",
            structured_data={"label": "10 Cours Paoli 20250 Corte", "postcode": "20250", "city": "Corte", "lat": 42.3065, "lng": 9.1503, "score": 0.92},
        )
        return rec, CollectedSource(url=rec.source_url, category="open_data_adresse", status="ok")

    monkeypatch.setattr(orchestrator, "discover_web_sources", fake_discover)
    monkeypatch.setattr(orchestrator, "fetch_sirene_company", fake_sirene)
    monkeypatch.setattr(orchestrator, "fetch_api_adresse_fr", fake_adresse)
    # Le site de Chez Papa Paris NE DOIT JAMAIS être crawlé !
    monkeypatch.setattr(
        orchestrator,
        "crawl_website",
        AsyncMock(side_effect=AssertionError("Le site homonyme de Paris ne doit pas être crawlé !")),
    )
    monkeypatch.setattr(
        gemini_collector,
        "call_gemini_strict_json",
        AsyncMock(
            return_value=llm_client.LLMResponse(
                data={
                    "official_website": None,
                    "app_name": "Chez Papa Corte",
                    "entity_type": "entreprise",
                    "sector": "restaurant",
                    "tagline": "Cuisine familiale au cœur de Corte",
                    "activity_summary": "Restaurant convivial situé à Corte proposant une cuisine familiale et locale.",
                    "about_paragraphs": ["Chez Papa vous accueille sur le Cours Paoli à Corte."],
                    "target_audiences": ["Habitants de Corte", "Étudiants", "Visiteurs"],
                    "tone": "Convivial et chaleureux",
                    "contact": {"address": "10 Cours Paoli, 20250 Corte", "phone": None},
                    "social_links": {"instagram": "https://www.instagram.com/chezpapacorte/"},
                    "articles": [],
                    "events": [],
                    "places": [],
                },
                provider="gemini",
                model="gemini-3.5-flash-lite",
                input_tokens=500,
                output_tokens=200,
                estimated_cost_usd=0.00065,
            )
        ),
    )
    monkeypatch.setattr(
        verifier,
        "call_gemini_strict_json",
        AsyncMock(
            return_value=llm_client.LLMResponse(
                data={"relevance_score": 90, "summary": "Restaurant à Corte vérifié, homonyme Paris écarté.", "warnings": []},
                provider="gemini",
                model="gemini-3.5-flash-lite",
                input_tokens=400,
                output_tokens=100,
                estimated_cost_usd=0.00037,
            )
        ),
    )

    q = InputQuery(
        name="Chez Papa",
        description="Corte",
        urls=["https://www.instagram.com/chezpapacorte/"],
        no_official_website=True,
    )
    bp, bundle, _ = await run_data_pipeline(q, settings=cfg)

    assert any("Corte" in t for t in captured_tavily_queries)
    assert "20250" in captured_sirene_cp
    assert bundle.primary_website is None
    assert any(s.url == "https://www.chez-papa.com" and s.status == "skipped" for s in bundle.sources)
    assert bp.social_links.get("instagram") == "https://www.instagram.com/chezpapacorte/"
    payload = blueprint_to_goodbarber_payload(bp, bundle)
    assert payload.identity.sector == "restaurant"
    assert payload.contents.places[0].address and "Corte" in payload.contents.places[0].address
    assert validate_against_contract(payload)["ok"]
