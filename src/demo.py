"""Mode démo fiable (tâche D) : exemples prêts, versionnés dans `demo/`, ouverts sans réseau.

    python -m src.demo export RUN_ID SLUG     # fige une analyse + son app créée dans demo/SLUG
    (au démarrage du serveur, install_demos() recopie demo/* dans output/runs/ s'ils n'y sont pas)

Un exemple contient : status.json (marqué « demo »), blueprint.json, goodbarber_payload.json,
deploy_status.json (captures par rubrique), deployment_report.json (contrôle qualité), preview/*.jpg
(captures compressées) et media/*.jpg (photos locales utilisées par le JSON, réduites). Les liens d'aperçu
GoodBarber (jetons temporaires) sont retirés. Le bouton « Recréer l'app » reste utilisable en direct.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEMO_DIR = ROOT / "demo"
SHOT_WIDTH = 600   # captures : affichées à ~360 px CSS, nettes sur écran Retina
MEDIA_MAX = 1000   # photos locales : suffisant pour l'app, léger dans le dépôt
_TOKEN = re.compile(r"https://mcp\.goodbarber\.dev/[^\s\"']*preview[^\s\"']*")


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _strip_tokens(node: Any) -> Any:
    """Retire les liens d'aperçu GoodBarber (jeton d'accès d'une heure) partout dans un JSON."""
    if isinstance(node, dict):
        return {k: _strip_tokens(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_strip_tokens(v) for v in node]
    if isinstance(node, str) and _TOKEN.search(node):
        return _TOKEN.sub("", node).strip() or None
    return node


def _jpeg(src: Path, dst: Path, max_w: int) -> None:
    from PIL import Image

    img = Image.open(src).convert("RGB")
    if img.width > max_w:
        img = img.resize((max_w, round(img.height * max_w / img.width)), Image.LANCZOS)
    img.save(dst, "JPEG", quality=80, optimize=True, progressive=True)


def export_demo(run_dir: Path, slug: str, out_root: Path = DEMO_DIR) -> Path:
    out = out_root / slug
    if out.exists():
        shutil.rmtree(out)
    (out / "preview").mkdir(parents=True)

    st = _json(run_dir / "status.json")
    st.update(demo=True)
    _write(out / "status.json", st)
    shutil.copy2(run_dir / "blueprint.json", out / "blueprint.json")

    # photos locales du JSON (de cette analyse ou de celle dont elle est la copie) : copiées réduites,
    # adresses réécrites vers l'exemple
    payload_txt = (run_dir / "goodbarber_payload.json").read_text(encoding="utf-8")
    refs = set(re.findall(r"/files/runs/([a-z0-9-]+)/media/([^\"?/]+)", payload_txt))
    for src_id, name in refs:
        src = run_dir.parent / src_id / "media" / name
        if src.exists():
            (out / "media").mkdir(exist_ok=True)
            _jpeg(src, out / "media" / name, MEDIA_MAX)  # même nom (le JSON y renvoie), contenu JPEG réduit
        payload_txt = payload_txt.replace(f"/files/runs/{src_id}/media/{name}", f"/files/runs/{slug}/media/{name}")
    # mêmes règles que le constructeur (titres, pertinence) : la page de résultat montre ce que l'app montre
    payload = json.loads(payload_txt)
    sys.path.insert(0, str(ROOT / "src" / "deployer"))
    from relevance import curate
    from titles import tidy_contents
    ident = payload.get("identity") or {}
    contents, _ = tidy_contents(payload.get("contents") or {}, ident.get("app_name", ""))
    payload["contents"], _ = curate(contents, ident.get("website"), ident.get("app_name", ""))
    _write(out / "goodbarber_payload.json", payload)

    dep = _json(run_dir / "deploy_status.json")
    shots = []
    for group in dep.get("shots") or []:
        files = []
        for f in group.get("files") or []:
            name = Path(f).with_suffix(".jpg").name
            _jpeg(run_dir / f, out / "preview" / name, SHOT_WIDTH)
            files.append(f"preview/{name}")
        shots.append({"label": group.get("label"), "files": files})
    _write(out / "deploy_status.json", {"state": "done", "shots": shots, "demo": True})
    _write(out / "deployment_report.json", _strip_tokens(_json(run_dir / "deployment_report.json")))
    return out


def install_demos(runs_dir: Path, demo_root: Path = DEMO_DIR) -> list[str]:
    """Recopie les exemples absents dans le dossier des analyses (ne remplace jamais un dossier existant)."""
    done = []
    if not demo_root.is_dir():
        return done
    for d in sorted(p for p in demo_root.iterdir() if (p / "status.json").exists()):
        target = runs_dir / d.name
        if not target.exists():
            runs_dir.mkdir(parents=True, exist_ok=True)
            shutil.copytree(d, target)
            done.append(d.name)
    return done


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "export":
        print(export_demo(ROOT / "output" / "runs" / sys.argv[2], sys.argv[3]))
    else:
        raise SystemExit(__doc__)
