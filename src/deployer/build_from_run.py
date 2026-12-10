"""Lance le constructeur d'app (ai_app_builder.py) sur le JSON d'une analyse de l'interface web.

    python build_from_run.py PAYLOAD.json DOSSIER_SORTIE

1. Les images copiées localement par la collecte (http://localhost…/files/…) sont intégrées au JSON en
   data URI : GoodBarber ne peut pas les télécharger, et le constructeur les écarterait sinon.
2. ai_app_builder.py construit l'app (templates, plan Gemini ou repli déterministe, vérification).
3. Ses rapports (écrits à côté de lui) sont recopiés dans DOSSIER_SORTIE.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

_LOCAL = re.compile(r"^https?://(?:localhost|127\.0\.0\.1)(?::\d+)?/files/")


def inline_local_images(node: Any, counts: dict[str, int]) -> Any:
    """Remplace, partout dans le JSON, les adresses d'images locales par leur contenu (data URI)."""
    from from_scraping import _inline

    if isinstance(node, dict):
        return {k: inline_local_images(v, counts) for k, v in node.items()}
    if isinstance(node, list):
        return [inline_local_images(v, counts) for v in node]
    if isinstance(node, str) and _LOCAL.match(node):
        uri = _inline(node)
        counts["ok" if uri else "missing"] += 1
        return uri or node
    return node


def main() -> None:
    payload_path, out_dir = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    counts = {"ok": 0, "missing": 0}
    payload = inline_local_images(json.loads(payload_path.read_text(encoding="utf-8")), counts)
    prepared = out_dir / "builder_payload.json"
    prepared.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"✓ JSON préparé : {counts['ok']} image(s) locale(s) intégrée(s)"
          + (f", {counts['missing']} introuvable(s)" if counts["missing"] else ""), flush=True)

    for old in ("deployment_report.json", "RAPPORT_DEPLOIEMENT.md"):
        (HERE / old).unlink(missing_ok=True)  # pas de rapport d'un envoi précédent

    import ai_app_builder
    asyncio.run(ai_app_builder.main(str(prepared), plan_only=False, reuse_plan=False))

    for name in ("deployment_report.json", "RAPPORT_DEPLOIEMENT.md", "app_plan.json"):
        if (HERE / name).exists():
            shutil.copy2(HERE / name, out_dir / name)


if __name__ == "__main__":
    main()
