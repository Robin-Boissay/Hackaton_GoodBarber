"""Mode démo (tâche D) : export d'un exemple versionnable et installation au démarrage, sans réseau."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from src.demo import export_demo, install_demos

TOKEN = "https://mcp.goodbarber.dev/v2/mcp/preview/#t=eyJ0eXAiOiJKV1QiLCJhbGc.secret&device=phone"


def _run(root: Path) -> Path:
    src = root / "runs" / "orig-1"
    (src / "media").mkdir(parents=True)
    (src / "preview").mkdir()
    Image.new("RGB", (1800, 1200), (10, 120, 200)).save(src / "media" / "a.png")
    Image.new("RGB", (804, 1748), (250, 230, 0)).save(src / "preview" / "p0_1.png")
    run = root / "runs" / "copie-2"
    run.mkdir()
    (run / "status.json").write_text(json.dumps({"name": "Essai"}), encoding="utf-8")
    (run / "blueprint.json").write_text("{}", encoding="utf-8")
    (run / "goodbarber_payload.json").write_text(json.dumps(
        {"photos": [{"image": "http://localhost:8000/files/runs/orig-1/media/a.png"}]}), encoding="utf-8")
    (run / "preview").mkdir()
    (run / "preview" / "p0_1.png").write_bytes((src / "preview" / "p0_1.png").read_bytes())
    (run / "deploy_status.json").write_text(json.dumps(
        {"state": "done", "preview": TOKEN, "shots": [{"label": "Accueil", "files": ["preview/p0_1.png"]}]}), encoding="utf-8")
    (run / "deployment_report.json").write_text(json.dumps(
        {"app": {"preview_url": {"raw": "Aperçu : " + TOKEN}}, "verification": {"preview_url": TOKEN, "checks": []}}),
        encoding="utf-8")
    return run


def test_export_is_small_tokenless_and_self_contained(tmp_path: Path) -> None:
    out = export_demo(_run(tmp_path), "demo-essai", tmp_path / "demo")
    files = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert files == {"status.json", "blueprint.json", "goodbarber_payload.json", "deploy_status.json",
                     "deployment_report.json", "preview/p0_1.jpg", "media/a.png"}
    assert "eyJ0eXAi" not in "".join((out / f).read_text(encoding="utf-8") for f in files if f.endswith(".json"))
    dep = json.loads((out / "deploy_status.json").read_text(encoding="utf-8"))
    assert dep == {"state": "done", "demo": True, "shots": [{"label": "Accueil", "files": ["preview/p0_1.jpg"]}]}
    assert json.loads((out / "status.json").read_text(encoding="utf-8"))["demo"] is True
    assert "/files/runs/demo-essai/media/a.png" in (out / "goodbarber_payload.json").read_text(encoding="utf-8")
    assert Image.open(out / "preview" / "p0_1.jpg").width == 600 and Image.open(out / "media" / "a.png").width == 1000


def test_install_copies_missing_examples_only(tmp_path: Path) -> None:
    export_demo(_run(tmp_path), "demo-essai", tmp_path / "demo")
    runs = tmp_path / "output-runs"
    assert install_demos(runs, tmp_path / "demo") == ["demo-essai"]
    (runs / "demo-essai" / "status.json").write_text(json.dumps({"name": "modifié"}), encoding="utf-8")
    assert install_demos(runs, tmp_path / "demo") == []  # un exemple déjà présent n'est jamais écrasé
    assert json.loads((runs / "demo-essai" / "status.json").read_text(encoding="utf-8"))["name"] == "modifié"
    assert install_demos(runs, tmp_path / "absent") == []
