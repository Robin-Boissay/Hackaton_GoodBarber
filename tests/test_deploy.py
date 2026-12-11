"""Envoi vers GoodBarber et aperçus, sans réseau : sous-processus simulés, dossiers temporaires.

Couvre : POST/GET /api/runs/{id}/deploy (chaîne complète _deploy), POST /api/preview,
GET /api/preview/pages, build_from_run.py (images locales intégrées, rapports recopiés),
preview_shots.py (captures par rubrique, rubrique en échec ignorée).
"""

from __future__ import annotations

import asyncio
import base64
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import src.api as api_mod
import src.runs as runs_mod

DEPLOYER = Path(__file__).resolve().parents[1] / "src" / "deployer"
PREVIEW = "https://mcp.goodbarber.dev/v2/mcp/preview/#t=abc&device=phone"


class _Proc:
    def __init__(self, code: int = 0, stdout: str = "") -> None:
        self.returncode, self._out = code, stdout.encode()

    async def wait(self) -> int:
        return self.returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._out, b""


@pytest.fixture()
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Path, Path]:
    """Une analyse terminée dans un dossier temporaire ; current_app.txt redirigé aussi."""
    monkeypatch.setattr(runs_mod, "RUNS", tmp_path)
    current = tmp_path / "current_app.txt"
    monkeypatch.setattr(api_mod, "_CURRENT_APP", current)
    d = tmp_path / "essai-1"
    d.mkdir()
    (d / "goodbarber_payload.json").write_text("{}", encoding="utf-8")
    (d / "status.json").write_text(json.dumps({"name": "Essai", "enrichment": "done"}), encoding="utf-8")
    return "essai-1", d, current


def _fake_exec(calls: list[list[str]], *, build_code: int = 0, write_report: bool = True,
               pages: str | None = None, shots: str | None = None):
    async def fake(*cmd, stdout=None, stderr=None, **_kw):
        args = [str(c) for c in cmd[1:] if c != "-u"]
        calls.append(args)
        if any(a.endswith(("build_from_run.py", "from_scraping.py")) for a in args) and "--preview-pages" not in args \
                and "--preview" not in args:
            out_dir = Path(args[-1]) if args[0].endswith("build_from_run.py") else Path(args[2]).parent
            if write_report:
                (out_dir / "deployment_report.json").write_text(
                    json.dumps({"app": {"preview_url": {"raw": f"Aperçu : {PREVIEW}"}}}), encoding="utf-8")
            return _Proc(build_code)
        if "--preview-pages" in args:
            return _Proc(0, pages if pages is not None else json.dumps(
                [{"label": "Accueil", "url": PREVIEW}, {"label": "Actus", "url": PREVIEW + "&page=2"}]))
        if args[0].endswith("preview_shots.py"):
            return _Proc(0, shots if shots is not None else json.dumps(
                [{"label": "Accueil", "files": ["p0_1.png"]}, {"label": "Actus", "files": ["p1_1.png"]}]))
        raise AssertionError(f"commande inattendue : {args}")
    return fake


# ---------------------------------------------------------------- chaîne d'envoi
@pytest.mark.asyncio
async def test_deploy_builds_then_captures_each_section(run, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id, d, current = run
    calls: list[list[str]] = []
    monkeypatch.delenv("DEPLOYER", raising=False)
    monkeypatch.setattr(api_mod.asyncio, "create_subprocess_exec", _fake_exec(calls))
    await api_mod._deploy(run_id)

    assert calls[0][-2:] == [str(d / "goodbarber_payload.json"), str(d)]  # constructeur par défaut
    assert calls[0][-3].endswith("build_from_run.py")
    st = api_mod._deploy_state(run_id)
    assert st["state"] == "done" and st["preview"] == PREVIEW and st["installed"] is True
    assert st["shots"] == [{"label": "Accueil", "files": ["preview/p0_1.png"]},
                           {"label": "Actus", "files": ["preview/p1_1.png"]}]
    assert json.loads((d / "preview_pages.json").read_text())[1]["label"] == "Actus"
    assert current.read_text() == run_id


@pytest.mark.asyncio
async def test_deploy_legacy_chain_and_unreadable_links(run, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id, d, _ = run
    calls: list[list[str]] = []
    monkeypatch.setenv("DEPLOYER", "legacy")
    monkeypatch.setattr(api_mod.asyncio, "create_subprocess_exec", _fake_exec(calls, pages="pas du JSON", shots=""))
    await api_mod._deploy(run_id)
    assert calls[0][0].endswith("from_scraping.py") and "--deploy" in calls[0]
    st = api_mod._deploy_state(run_id)
    assert st["state"] == "done" and st["shots"] == []  # captures illisibles : pas d'erreur pour autant
    assert json.loads((d / "preview_pages.json").read_text()) == [{"label": "Accueil", "url": PREVIEW}]


@pytest.mark.asyncio
async def test_deploy_failure_is_reported_and_app_not_marked_installed(run, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id, _, current = run
    monkeypatch.delenv("DEPLOYER", raising=False)
    monkeypatch.setattr(api_mod.asyncio, "create_subprocess_exec", _fake_exec([], build_code=1, write_report=False))
    await api_mod._deploy(run_id)
    st = api_mod._deploy_state(run_id)
    assert st["state"] == "error" and st["error"].startswith("Erreur technique")
    assert st["installed"] is False and not current.exists()


# ---------------------------------------------------------------- routes
def test_deploy_route_errors_and_start(run, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id, d, _ = run
    client = TestClient(api_mod.app)
    assert client.post("/api/runs/inconnu-9/deploy").status_code == 404
    assert client.post("/api/runs/../etc/deploy").status_code == 404

    (d / "status.json").write_text(json.dumps({"enrichment": "running"}), encoding="utf-8")
    assert client.post(f"/api/runs/{run_id}/deploy").status_code == 409

    (d / "status.json").write_text(json.dumps({"enrichment": "done"}), encoding="utf-8")
    fake = AsyncMock()
    monkeypatch.setattr(api_mod, "_deploy", fake)
    r = client.post(f"/api/runs/{run_id}/deploy")
    assert r.status_code == 200 and r.json()["state"] == "running"
    assert client.get(f"/api/runs/{run_id}/deploy").json()["state"] == "running"


def test_preview_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(api_mod.app)
    outputs = {"--preview": f"connexion…\n{PREVIEW}\n",
               "--preview-pages": json.dumps([{"label": "Accueil", "url": PREVIEW},
                                              {"label": "Locale", "url": "http://localhost/x"}, "bruit"])}

    async def fake(*cmd, **_kw):
        return _Proc(0, outputs[cmd[-1]])

    monkeypatch.setattr(api_mod.asyncio, "create_subprocess_exec", fake)
    assert client.post("/api/preview").json() == {"preview": PREVIEW}
    assert client.get("/api/preview/pages").json() == {"pages": [{"label": "Accueil", "url": PREVIEW}]}

    outputs.update({"--preview": "", "--preview-pages": "[]"})
    assert client.post("/api/preview").status_code == 502
    assert client.get("/api/preview/pages").status_code == 502


# ---------------------------------------------------------------- build_from_run.py
def _png(path: Path) -> None:
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 30), (200, 30, 30)).save(path)


def test_build_from_run_inlines_local_images_and_copies_reports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sys.path.insert(0, str(DEPLOYER))
    import ai_app_builder
    import build_from_run
    import from_scraping

    media = tmp_path / "output"
    _png(media / "runs" / "r" / "media" / "a.png")
    monkeypatch.setattr(from_scraping._inline, "__defaults__", (media,))
    here = tmp_path / "deployer"
    here.mkdir()
    (here / "RAPPORT_DEPLOIEMENT.md").write_text("ancien", encoding="utf-8")  # rapport d'un envoi précédent
    monkeypatch.setattr(build_from_run, "HERE", here)

    seen: dict = {}

    async def fake_main(path: str, plan_only: bool, reuse_plan: bool) -> None:
        seen["payload"] = json.loads(Path(path).read_text(encoding="utf-8"))
        seen["old_report_gone"] = not (here / "RAPPORT_DEPLOIEMENT.md").exists()
        (here / "deployment_report.json").write_text("{}", encoding="utf-8")
        (here / "app_plan.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(ai_app_builder, "main", fake_main)
    payload = {"contents": {"photos": [{"image": "http://localhost:8767/files/runs/r/media/a.png"},
                                       {"image": "http://127.0.0.1/files/runs/r/media/absente.png"},
                                       {"image": "https://ex.fr/b.jpg"}]}}
    src = tmp_path / "goodbarber_payload.json"
    src.write_text(json.dumps(payload), encoding="utf-8")
    out = tmp_path / "run"
    monkeypatch.setattr(sys, "argv", ["build_from_run.py", str(src), str(out)])
    build_from_run.main()

    imgs = [p["image"] for p in seen["payload"]["contents"]["photos"]]
    assert imgs[0].startswith("data:image/jpeg;base64,") and base64.b64decode(imgs[0].split(",", 1)[1])[:2] == b"\xff\xd8"
    assert imgs[1] == "http://127.0.0.1/files/runs/r/media/absente.png"  # introuvable : laissée telle quelle
    assert imgs[2] == "https://ex.fr/b.jpg"
    assert seen["old_report_gone"]
    assert (out / "builder_payload.json").exists() and (out / "deployment_report.json").exists()
    assert (out / "app_plan.json").exists() and not (out / "RAPPORT_DEPLOIEMENT.md").exists()


# ---------------------------------------------------------------- preview_shots.py
def test_preview_shots_captures_each_page_and_skips_broken_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("playwright")
    sys.path.insert(0, str(DEPLOYER))
    import preview_shots

    monkeypatch.setattr(preview_shots, "LOAD_WAIT_MS", 50)
    monkeypatch.setattr(preview_shots, "HOME_WAIT_MS", 50)
    monkeypatch.setattr(preview_shots, "DEVICE_TIMEOUT_MS", 1500)
    page = tmp_path / "apercu.html"
    page.write_text('<div id="device" style="width:300px;height:600px;overflow:auto;background:#FE6C75">'
                    '<div style="height:2000px">app</div></div>', encoding="utf-8")
    broken = tmp_path / "vide.html"
    broken.write_text("<p>pas de téléphone</p>", encoding="utf-8")
    old = tmp_path / "shots" / "p9_1.png"
    _png(old)
    try:
        res = asyncio.run(preview_shots.capture_pages(
            [{"label": "Accueil", "url": page.as_uri()}, {"label": "Cassée", "url": broken.as_uri()}], tmp_path / "shots"))
    except Exception as exc:  # noqa: BLE001 — navigateur absent sur la machine de test
        pytest.skip(f"Chromium indisponible : {exc}")
    assert [r["label"] for r in res] == ["Accueil"]
    assert res[0]["files"][0] == "p0_1.png" and (tmp_path / "shots" / "p0_1.png").exists()
    assert not old.exists()  # les captures d'un envoi précédent sont effacées


@pytest.mark.parametrize("out, err, expected", [
    ("  ✗ JSON : identity.app_name est obligatoire.\n", "", "incomplètes : identity.app_name est obligatoire."),
    ("", "FileNotFoundError: [Errno 2] No such file or directory: 'npx'", "Node.js est introuvable"),
    ("", "[123] Error: HTTP 401 Unauthorized", "refusé la connexion"),
    ("", "Error: getaddrinfo ENOTFOUND mcp.goodbarber.dev", "injoignable"),
    ("", "google.genai.errors.ServerError: 503 UNAVAILABLE", "saturé"),
    ("", "[1] proxy log\nValueError: boom\n", "Erreur technique : ValueError: boom"),
    ("", "[401] Connecting to remote server\n[503] Press Ctrl+C\nKeyError: 'x'", "Erreur technique : KeyError"),
])
def test_deploy_failure_reason_is_readable(tmp_path: Path, out: str, err: str, expected: str) -> None:
    (tmp_path / "deploy.log").write_text(out, encoding="utf-8")
    (tmp_path / "deploy_mcp.log").write_text(err, encoding="utf-8")
    assert expected in api_mod._deploy_failure_reason(tmp_path)


def test_analysis_failure_message_is_readable(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*_a, **_kw):
        raise RuntimeError("Client error '403 Forbidden' for url 'https://x'\nTraceback…")

    monkeypatch.setattr(api_mod, "_start", boom)
    r = TestClient(api_mod.app).post("/api/runs", json={"name": "X"})
    assert r.status_code == 500
    detail = r.json()["detail"]
    assert detail.startswith("L'analyse n'a pas pu aboutir (Client error '403 Forbidden'") and "Traceback" not in detail


def test_review_page_data_without_report_file(run) -> None:
    run_id, d, _ = run
    (d / "blueprint.json").write_text("{}", encoding="utf-8")
    r = TestClient(api_mod.app).get(f"/api/jobs/{run_id}")
    assert r.status_code == 200 and r.json()["report_markdown"] == ""


def test_history_marks_installed_and_built_runs(run) -> None:
    run_id, d, current = run
    other = d.parent / "autre-1"
    other.mkdir()
    (other / "status.json").write_text(json.dumps({"name": "Autre"}), encoding="utf-8")
    (d / "deploy_status.json").write_text(json.dumps({"state": "done"}), encoding="utf-8")
    current.write_text(run_id, encoding="utf-8")
    rows = {r["id"]: r for r in TestClient(api_mod.app).get("/api/runs").json()}
    assert rows[run_id]["installed"] and rows[run_id]["built"]
    assert not rows["autre-1"]["installed"] and not rows["autre-1"]["built"]


def test_deploy_state_carries_the_quality_checks(run) -> None:
    run_id, d, current = run
    (d / "deploy_status.json").write_text(json.dumps({"state": "done"}), encoding="utf-8")
    (d / "deployment_report.json").write_text(json.dumps({"published_contents": [
        {"section": "Actualités", "type": "article", "title": "Escale", "ok": True, "image": True}]}), encoding="utf-8")
    q = TestClient(api_mod.app).get(f"/api/runs/{run_id}/deploy").json()["quality"]
    assert {c["id"] for c in q} == {"published", "images", "titles"}


def test_summary_counts_contents_like_the_app() -> None:
    from src.runs import app_contents

    gb = {"identity": {"app_name": "Corsica Ferries", "website": "https://www.corsica-ferries.fr"},
          "contents": {"articles": [
              {"title": "Bienvenue", "provenance": "ai_generated", "source_url": "https://www.corsica-ferries.fr"},
              {"title": "Boutique - Corsica Ferries", "provenance": "collected",
               "source_url": "https://www.corsica-ferries.fr/ferries/boutique.html"},
              {"title": "ESCALE À NICE", "provenance": "collected", "source_url": "https://www.instagram.com/p/1/"}],
              "places": [{"title": "Nous trouver"}]}}
    out = app_contents(gb)
    assert [a["title"] for a in out["articles"]] == ["Bienvenue", "Escale à nice"] and out["places"] == []
    assert gb["contents"]["articles"][2]["title"] == "ESCALE À NICE"  # le JSON exporté n'est pas modifié
