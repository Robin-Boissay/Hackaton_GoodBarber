"""Tests des endpoints FastAPI (health, presets, schema, discover, UI HTML)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from src import api as api_mod
from src.api import app
from src.models.collected import CollectedSource, OpenDataRecord

client = TestClient(app)


def test_health_and_ui() -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}

    ui = client.get("/")
    assert ui.status_code == 200
    assert "GoodBarber Turnkey" in ui.text
    assert "Est-ce bien vous" in ui.text
    assert "view-extras" in ui.text
    assert "advPanel" not in ui.text
    # Page de résultat simplifiée GoodBarber (sans Export MCP) + palette 5 couleurs
    assert 'data-tab="json"' not in ui.text
    assert "Export MCP" not in ui.text
    assert 'id="gbShots"' in ui.text
    assert 'id="deployBox"' in ui.text
    assert 'id="foundBox"' in ui.text
    # Parcours fluide : détection confiance, URL directe et pré-remplissage auto
    assert "confidentBox" in ui.text
    assert "/api/prefill" in ui.text
    assert "looksLikeUrl" in ui.text
    # Accueil épuré (sans bandeau hackathon ni cartes d'exemples) + suppression historique
    assert "Hackathon Coding Challenge" not in ui.text
    assert 'id="demoGrid"' not in ui.text
    assert 'id="clearHistBtn"' in ui.text


def test_discover_candidates_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        api_mod,
        "discover_web_sources",
        AsyncMock(
            return_value=[
                CollectedSource(
                    url="https://www.tripadvisor.fr/Attraction_Review-test.html",
                    category="directory",
                    title="TripAdvisor — A Muvrella",
                    snippet="Avis voyageurs",
                    status="ok",
                ),
                CollectedSource(
                    url="https://www.randonnee-corse-amuvrella.com",
                    category="web_search",
                    title="A Muvrella Randonnée — Corse",
                    snippet="Randonnées guidées en montagne corse.",
                    status="ok",
                ),
            ]
        ),
    )
    sirene_rec = OpenDataRecord(
        source_name="SIRENE",
        source_url="https://recherche-entreprises.api.gouv.fr/search?q=test",
        category="open_data_sirene",
        summary="A MUVRELLA",
        structured_data={"nom_complet": "A MUVRELLA", "code_postal": "20240", "commune": "SOLARO", "activite_principale": "93.19Z"},
    )
    monkeypatch.setattr(
        api_mod,
        "fetch_sirene_company",
        AsyncMock(return_value=(sirene_rec, CollectedSource(url=sirene_rec.source_url, category="open_data_sirene", status="ok"))),
    )

    resp = client.post("/api/discover", json={"query": "A murvella randonnée"})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["candidates"]) == 2
    # Le site officiel doit être classé avant l'annuaire TripAdvisor
    assert data["candidates"][0]["kind"] == "site_officiel"
    assert data["candidates"][0]["domain"] == "randonnee-corse-amuvrella.com"
    assert data["sirene_hint"]["name"] == "A MUVRELLA"


def test_presets_and_schema() -> None:
    presets = client.get("/api/presets")
    assert presets.status_code == 200
    data = presets.json()
    assert len(data["target_personas"]) >= 4
    assert len(data["demo_cases"]) >= 3

    schema = client.get("/api/schema")
    assert schema.status_code == 200
    assert "properties" in schema.json()
    assert "visual_identity" in schema.json()["properties"]

    gb_schema = client.get("/api/schema/goodbarber")
    assert gb_schema.status_code == 200
    assert "contents" in gb_schema.json()["properties"]
    assert "telemetry" in gb_schema.json()["properties"]


def test_is_confident_match_rules() -> None:
    from src.collectors.prefill import is_confident_match

    cf = {"domain": "corsica-ferries.fr", "title": "Corsica Ferries — Traversées Corse", "kind": "site_officiel"}
    assert is_confident_match("Corsica Ferries", cf, [cf]) is True

    corte = {"domain": "mairie-corte.fr", "title": "Ville de Corte — Site officiel", "kind": "site_officiel"}
    assert is_confident_match("Ville de Corte", corte, [corte]) is True

    # Nom générique -> jamais sûr, on affiche les 4 choix
    trat = {"domain": "latrattoria.fr", "title": "La Trattoria", "kind": "site_officiel"}
    assert is_confident_match("La Trattoria", trat, [trat]) is False

    # Annuaire -> jamais sûr
    trip = {"domain": "tripadvisor.fr", "title": "Corsica Ferries", "kind": "fiche"}
    assert is_confident_match("Corsica Ferries", trip, [trip]) is False


def test_discover_confident_prefills_socials_and_logo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        api_mod,
        "discover_web_sources",
        AsyncMock(
            return_value=[
                CollectedSource(
                    url="https://www.corsica-ferries.fr/",
                    category="web_search",
                    title="Corsica Ferries — Compagnie maritime",
                    snippet="Traversées vers la Corse et la Sardaigne.",
                    status="ok",
                ),
                CollectedSource(
                    url="https://www.instagram.com/corsicaferries/",
                    category="social",
                    title="Corsica Ferries (@corsicaferries) • Instagram",
                    status="ok",
                ),
                CollectedSource(
                    url="https://www.facebook.com/corsicaferries/",
                    category="social",
                    title="Corsica Ferries | Facebook",
                    status="ok",
                ),
            ]
        ),
    )
    monkeypatch.setattr(
        api_mod,
        "fetch_sirene_company",
        AsyncMock(return_value=(None, CollectedSource(url="https://sirene.example", category="open_data_sirene", status="failed"))),
    )
    monkeypatch.setattr(
        api_mod,
        "prefill_from_url",
        AsyncMock(
            return_value={
                "name": "Corsica Ferries",
                "website": "https://www.corsica-ferries.fr",
                "domain": "corsica-ferries.fr",
                "no_official_website": False,
                "instagram": "https://www.instagram.com/corsicaferries",
                "facebook": "https://www.facebook.com/corsicaferries",
                "other": "https://www.youtube.com/@corsicaferries",
                "logo_url": "https://www.corsica-ferries.fr/logo.png",
                "description": "Traversées vers la Corse et la Sardaigne.",
                "filled_fields": ["Site officiel", "Logo", "Instagram", "Facebook", "Youtube", "Description"],
            }
        ),
    )

    resp = client.post("/api/discover", json={"query": "Corsica Ferries"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["confident"] is True
    assert data["prefill"]["instagram"] == "https://www.instagram.com/corsicaferries"
    assert data["prefill"]["facebook"] == "https://www.facebook.com/corsicaferries"
    assert data["prefill"]["logo_url"] == "https://www.corsica-ferries.fr/logo.png"


@pytest.mark.asyncio
async def test_prefill_from_url_extracts_html_socials_logo_and_desc() -> None:
    import httpx
    from src.collectors.prefill import prefill_from_url

    sample_html = """<!doctype html>
    <html><head>
      <title>Brasserie Pietra — Bière Corse</title>
      <meta property="og:site_name" content="Brasserie Pietra">
      <meta name="description" content="Brasserie artisanale corse fondée à Furiani.">
    </head><body>
      <header><img class="site-logo" src="/assets/logo-pietra.png" alt="Logo Pietra"></header>
      <footer>
        <a href="https://www.instagram.com/brasseriepietra/">Instagram</a>
        <a href="https://www.facebook.com/brasseriepietra">Facebook</a>
        <a href="https://www.youtube.com/@brasseriepietra">YouTube</a>
      </footer>
    </body></html>"""

    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=sample_html)
    )
    async with httpx.AsyncClient(transport=transport) as http_client:
        pf = await prefill_from_url("www.brasseriepietra.com", http_client)

    assert pf["name"] == "Brasserie Pietra"
    assert pf["website"] == "https://www.brasseriepietra.com"
    assert pf["instagram"] == "https://www.instagram.com/brasseriepietra"
    assert pf["facebook"] == "https://www.facebook.com/brasseriepietra"
    assert pf["other"] == "https://www.youtube.com/@brasseriepietra"
    assert pf["logo_url"] == "https://www.brasseriepietra.com/assets/logo-pietra.png"
    assert "Brasserie artisanale" in (pf["description"] or "")
    assert set(["Site officiel", "Logo", "Instagram", "Facebook", "Description"]).issubset(set(pf["filled_fields"]))


def test_runs_handles_empty_or_corrupt_status_json(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src import runs as runs_mod

    monkeypatch.setattr(runs_mod, "RUNS", tmp_path)
    # 1. Dossier avec status.json vide (0 octet) et sans blueprint -> ignoré sans erreur 500
    bad_dir = tmp_path / "run-vide-1210-100000"
    bad_dir.mkdir()
    (bad_dir / "status.json").write_text("", encoding="utf-8")

    # 2. Dossier avec status.json vide mais blueprint.json valide -> récupéré proprement
    fallback_dir = tmp_path / "run-repli-1210-100001"
    fallback_dir.mkdir()
    (fallback_dir / "status.json").write_text("", encoding="utf-8")
    (fallback_dir / "blueprint.json").write_text('{"app_name": "App Repli", "enrichment": "done"}', encoding="utf-8")

    # 3. Dossier sain via write_status (écriture atomique)
    runs_mod.write_status("run-ok-1210-100002", name="App OK", enrichment="none", created=1700000000.0)

    items = runs_mod.list_runs()
    ids = [r["id"] for r in items]
    assert "run-vide-1210-100000" not in ids
    assert "run-repli-1210-100001" in ids
    assert "run-ok-1210-100002" in ids
    assert runs_mod.read_status("run-vide-1210-100000") == {}


@pytest.mark.asyncio
async def test_tavily_knowledge_pages_are_excluded_and_never_picked_as_site(monkeypatch: pytest.MonkeyPatch) -> None:
    import json
    import httpx
    from src.collectors.gemini_collector import _normalize_raw_data
    from src.collectors.orchestrator import _pick_primary_website
    from src.collectors.search import _search_tavily, is_valid_official_website
    from src.models.input import InputQuery

    captured_payload: dict = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_payload.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://tavily.com/knowledge/company/NgyEmDPaMdQb",
                        "title": "Brasserie Pietra — Tavily",
                        "content": "Brasserie Pietra company data on Tavily.",
                    },
                    {
                        "url": "https://www.brasseriepietra.com/",
                        "title": "Brasserie Pietra — Bière Corse",
                        "content": "Site officiel de la Brasserie Pietra.",
                    },
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        hits = await _search_tavily("Brasserie Pietra", "fake-key", http_client, limit=5)

    # 1. exclude_domains envoie tavily.com à l'API Tavily ET le filtre côté Python
    assert "tavily.com" in captured_payload.get("exclude_domains", [])
    assert all("tavily.com" not in h.url for h in hits)
    assert len(hits) == 1
    assert hits[0].url == "https://www.brasseriepietra.com/"

    # 2. Jamais retenu comme site officiel (ni par _pick_primary_website, ni par Gemini)
    assert is_valid_official_website("https://tavily.com/knowledge/company/NgyEmDPaMdQb") is False
    assert is_valid_official_website("https://www.crunchbase.com/organization/goodbarber") is False
    assert is_valid_official_website("https://www.brasseriepietra.com/") is True

    fake_hits = [
        CollectedSource(url="https://tavily.com/knowledge/company/NgyEmDPaMdQb", category="web_search", status="ok"),
        CollectedSource(url="https://www.brasseriepietra.com/", category="web_search", status="ok"),
    ]
    assert _pick_primary_website(InputQuery(name="Brasserie Pietra"), fake_hits) == "https://www.brasseriepietra.com/"
    parsed = _normalize_raw_data({"official_website": "https://tavily.com/knowledge/company/ck9pTYn9YJe8"}, [])
    assert parsed.official_website is None

    # 3. /api/discover n'affiche jamais tavily.com dans les candidats
    monkeypatch.setattr(api_mod, "discover_web_sources", AsyncMock(return_value=fake_hits))
    monkeypatch.setattr(
        api_mod,
        "fetch_sirene_company",
        AsyncMock(return_value=(None, CollectedSource(url="https://sirene.example", category="open_data_sirene", status="failed"))),
    )
    monkeypatch.setattr(api_mod, "prefill_from_url", AsyncMock(return_value={"filled_fields": ["Site officiel"]}))
    resp = client.post("/api/discover", json={"query": "Brasserie Pietra"})
    assert resp.status_code == 200
    urls = [c["url"] for c in resp.json()["candidates"]]
    assert all("tavily.com" not in u for u in urls)
    assert any("brasseriepietra.com" in u for u in urls)


def test_discover_known_brand_ranks_official_fr_site_first_and_stays_confident(monkeypatch: pytest.MonkeyPatch) -> None:
    """Corsica Ferries : même si les comparateurs, domaines étrangers (.co.uk) ou déclinaisons
    (corsica-sardinia-ferries.com) remontent en premier dans Tavily, corsica-ferries.fr passe #1 et confident=True."""
    monkeypatch.setattr(
        api_mod,
        "discover_web_sources",
        AsyncMock(
            return_value=[
                CollectedSource(
                    url="https://www.directferries.fr/corsica_ferries.htm",
                    category="web_search",
                    title="Billets Corsica Ferries — Direct Ferries",
                    snippet="Comparez les billets Corsica Ferries.",
                    status="ok",
                ),
                CollectedSource(
                    url="https://www.ferryhopper.com/fr/ferry-company/corsica-ferries",
                    category="web_search",
                    title="Corsica Ferries : horaires et billets",
                    snippet="Réservez vos traversées.",
                    status="ok",
                ),
                CollectedSource(
                    url="https://www.corsica-sardinia-ferries.com/",
                    category="web_search",
                    title="Corsica Sardinia Ferries — Official",
                    snippet="Ferries to Corsica and Sardinia.",
                    status="ok",
                ),
                CollectedSource(
                    url="https://www.corsica-ferries.co.uk/",
                    category="web_search",
                    title="Corsica Ferries UK",
                    snippet="Book your ferry to Corsica.",
                    status="ok",
                ),
                CollectedSource(
                    url="https://www.corsica-ferries.fr/traversee-corse/",
                    category="web_search",
                    title="Corsica Ferries — Traversées Corse",
                    snippet="Site officiel Corsica Ferries.",
                    status="ok",
                ),
            ]
        ),
    )
    monkeypatch.setattr(
        api_mod,
        "fetch_sirene_company",
        AsyncMock(return_value=(None, CollectedSource(url="https://sirene.example", category="open_data_sirene", status="failed"))),
    )
    monkeypatch.setattr(
        api_mod,
        "prefill_from_url",
        AsyncMock(
            return_value={
                "name": "Corsica Ferries",
                "website": "https://www.corsica-ferries.fr",
                "domain": "corsica-ferries.fr",
                "instagram": "https://www.instagram.com/corsicaferries",
                "facebook": "https://www.facebook.com/corsicaferries",
                "logo_url": "https://www.corsica-ferries.fr/logo.png",
                "filled_fields": ["Site officiel", "Logo", "Instagram", "Facebook"],
            }
        ),
    )

    resp = client.post("/api/discover", json={"query": "corsica ferries"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["confident"] is True
    assert data["candidates"][0]["domain"] == "corsica-ferries.fr"
    assert data["candidates"][0]["url"] == "https://www.corsica-ferries.fr"
    assert data["prefill"]["instagram"] == "https://www.instagram.com/corsicaferries"


@pytest.mark.asyncio
async def test_discover_domain_hack_fulllife_and_tavily_france(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fulllife (full.life) : Tavily cible la France, le domain hack full+life matche exactement 'fulllife'
    et le shop français passe #1 devant des homonymes anglophones (fulllifecare.org, fulllife.org)."""
    import httpx
    import json
    from src.collectors.search import _search_tavily

    captured_payload: dict = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_payload.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"results": [{"url": "https://full.life/", "title": "Fulllife", "content": "Boutique streetwear"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        await _search_tavily("fulllife", "fake-key", http_client, limit=5)

    assert captured_payload.get("topic") == "general"
    assert captured_payload.get("country") == "france"

    monkeypatch.setattr(
        api_mod,
        "discover_web_sources",
        AsyncMock(
            return_value=[
                CollectedSource(
                    url="https://www.fulllifecare.org/",
                    category="web_search",
                    title="Full Life Care — Seattle",
                    snippet="Home care services in Washington State.",
                    status="ok",
                ),
                CollectedSource(
                    url="https://www.fulllife.org/",
                    category="web_search",
                    title="Fulllife Foundation",
                    snippet="Nonprofit organization supporting communities in the US.",
                    status="ok",
                ),
                CollectedSource(
                    url="https://full.life/fr/collections/all",
                    category="web_search",
                    title="Fulllife — Boutique streetwear gaming & esport",
                    snippet="Vêtements écoresponsables et collections gaming officielles, livraison en France.",
                    status="ok",
                ),
            ]
        ),
    )
    monkeypatch.setattr(
        api_mod,
        "fetch_sirene_company",
        AsyncMock(return_value=(None, CollectedSource(url="https://sirene.example", category="open_data_sirene", status="failed"))),
    )
    monkeypatch.setattr(
        api_mod,
        "prefill_from_url",
        AsyncMock(
            return_value={
                "name": "Fulllife",
                "website": "https://full.life",
                "domain": "full.life",
                "instagram": "https://www.instagram.com/fulllife.gg",
                "filled_fields": ["Site officiel", "Instagram"],
            }
        ),
    )

    resp = client.post("/api/discover", json={"query": "fulllife"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["confident"] is True
    assert data["candidates"][0]["domain"] == "full.life"
    assert data["candidates"][0]["url"] == "https://full.life"


def test_press_site_searched_for_itself_is_official():
    from src.collectors.search import classify_discovered_url, is_valid_official_website

    assert classify_discovered_url("https://www.corsematin.com/article/x") == "press"
    assert classify_discovered_url("https://www.corsematin.com/", "Corse Matin") == "web_search"
    assert classify_discovered_url("https://www.ouest-france.fr/", "Ouest France") == "web_search"
    assert classify_discovered_url("https://www.corsematin.com/a", "La trattoria") == "press"
    assert is_valid_official_website("https://www.corsematin.com", "corse matin")

    from src.collectors.orchestrator import _pick_primary_website
    from src.models.input import InputQuery

    picked = _pick_primary_website(
        InputQuery(name="fulllife"),
        [
            CollectedSource(
                url="https://www.fulllifecare.org/",
                category="web_search",
                title="Full Life Care — Seattle",
                snippet="Home care services in Washington State.",
                status="ok",
            ),
            CollectedSource(
                url="https://www.fulllife.org/",
                category="web_search",
                title="Fulllife Foundation",
                snippet="Nonprofit organization supporting communities in the US.",
                status="ok",
            ),
            CollectedSource(
                url="https://full.life/fr/collections/all",
                category="web_search",
                title="Fulllife — Boutique streetwear gaming & esport",
                snippet="Vêtements écoresponsables et collections gaming officielles, livraison en France.",
                status="ok",
            ),
        ],
    )
    assert picked == "https://full.life/"


def test_discover_press_or_directory_when_explicitly_queried(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rechercher un média (Corse-Matin, Alta Frequenza…) ou un portail listé (Visit Corsica) doit le classer
    comme site officiel, tout en continuant à le traiter comme presse/annuaire pour les autres recherches."""
    from src.collectors.gemini_collector import _normalize_raw_data
    from src.collectors.orchestrator import _pick_primary_website
    from src.collectors.search import classify_discovered_url, is_valid_official_website
    from src.models.input import InputQuery

    assert classify_discovered_url("https://www.corsematin.com/", "corse matin") == "web_search"
    assert classify_discovered_url("https://www.corsematin.com/", "Mairie de Corte") == "press"
    assert is_valid_official_website("https://www.corsematin.com/", "corse matin") is True
    assert is_valid_official_website("https://www.corsematin.com/", "Mairie de Corte") is False
    assert is_valid_official_website("https://www.visit-corsica.com/", "Visit Corsica") is True
    assert is_valid_official_website("https://www.visit-corsica.com/", "Mairie de Corte") is False
    assert classify_discovered_url("https://www.facebook.com/chezpapacorte", "Chez Papa facebook") == "social"

    parsed = _normalize_raw_data({"official_website": "https://www.corsematin.com/"}, [], "corse matin")
    assert parsed.official_website == "https://www.corsematin.com/"

    hits = [
        CollectedSource(url="https://www.instagram.com/corsematin/", category="social", title="Corse-Matin Instagram", status="ok"),
        CollectedSource(url="https://www.facebook.com/corsematin/", category="social", title="Corse-Matin Facebook", status="ok"),
        CollectedSource(url="https://x.com/Corse_Matin", category="social", title="Corse-Matin X", status="ok"),
        CollectedSource(url="https://fr.wikipedia.org/wiki/Corse-Matin", category="wikipedia", title="Corse-Matin — Wikipédia", status="ok"),
        CollectedSource(url="https://www.pappers.fr/entreprise/corse-presse", category="directory", title="Corse Presse — Pappers", status="ok"),
        CollectedSource(url="https://www.corsematin.com/", category="press", title="Corse-Matin : actualités en Corse", snippet="Toute l'actualité corse en direct.", status="ok"),
    ]
    monkeypatch.setattr(api_mod, "discover_web_sources", AsyncMock(return_value=hits))
    monkeypatch.setattr(
        api_mod,
        "fetch_sirene_company",
        AsyncMock(return_value=(None, CollectedSource(url="https://sirene.example", category="open_data_sirene", status="failed"))),
    )
    monkeypatch.setattr(
        api_mod,
        "prefill_from_url",
        AsyncMock(return_value={"name": "Corse-Matin", "website": "https://www.corsematin.com", "domain": "corsematin.com", "filled_fields": ["Site officiel"]}),
    )

    resp = client.post("/api/discover", json={"query": "corse matin"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["confident"] is True
    assert data["candidates"][0]["domain"] == "corsematin.com"
    assert data["candidates"][0]["kind"] == "site_officiel"
    assert _pick_primary_website(InputQuery(name="corse matin"), hits) == "https://www.corsematin.com/"


def test_french_twin_of_foreign_official_site():
    import asyncio

    import httpx

    from src.api import _french_twin

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403 if request.url.host == "www.corsica-ferries.fr" else 404)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return [await _french_twin(d, c) for d in ("www.corsica-ferries.co.uk", "bbc.co.uk", "aircorsica.com")]

    assert asyncio.run(run()) == ["www.corsica-ferries.fr", None, None]


def test_delete_single_run_and_clear_history(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src import runs as runs_mod

    monkeypatch.setattr(runs_mod, "RUNS", tmp_path)
    runs_mod.write_status("run-alpha-1211-100001", name="Alpha", enrichment="done", created=1700000001.0)
    runs_mod.write_status("run-beta-1211-100002", name="Beta", enrichment="done", created=1700000002.0)
    (tmp_path / "current_app.txt").write_text("run-alpha-1211-100001", encoding="utf-8")

    r_del = client.delete("/api/runs/run-alpha-1211-100001")
    assert r_del.status_code == 200
    assert r_del.json() == {"deleted": "run-alpha-1211-100001"}
    assert not (tmp_path / "run-alpha-1211-100001").exists()
    assert not (tmp_path / "current_app.txt").exists()

    assert client.delete("/api/runs/inexistant-000").status_code == 404

    r_clear = client.delete("/api/runs")
    assert r_clear.status_code == 200
    assert r_clear.json() == {"deleted": 1}
    assert runs_mod.list_runs() == []
