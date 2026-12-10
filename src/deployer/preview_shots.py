"""Captures de l'aperçu GoodBarber (le vrai rendu de l'app, pas une maquette).

La page d'aperçu de GoodBarber refuse d'être affichée dans une autre page (X-Frame-Options: DENY) :
on en prend donc des captures du téléphone (#device), en faisant défiler l'accueil jusqu'en bas.

    python preview_shots.py URL_APERCU DOSSIER          → captures de l'accueil
    python preview_shots.py --pages pages.json DOSSIER  → accueil + chaque rubrique (manifeste JSON)
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from pathlib import Path

LOAD_WAIT_MS = int(os.getenv("PREVIEW_WAIT_MS", "7000"))  # chargement de l'app dans le téléphone
HOME_WAIT_MS = int(os.getenv("PREVIEW_HOME_WAIT_MS", "12000"))  # accueil : diaporama de grandes photos, plus lent
DEVICE_TIMEOUT_MS = 30000  # au-delà, la page d'aperçu est considérée comme en échec


async def _shoot(page, url: str, out_dir: Path, prefix: str, max_shots: int, wait_ms: int | None = None) -> list[Path]:
    """Ouvre un aperçu et capture le téléphone (#device), en faisant défiler jusqu'en bas."""
    await page.goto(url)
    device = page.locator("#device")
    await device.wait_for(timeout=DEVICE_TIMEOUT_MS)
    await page.wait_for_timeout(LOAD_WAIT_MS if wait_ms is None else wait_ms)  # l'app se charge dans le téléphone
    box = await device.bounding_box()
    shots: list[Path] = []
    seen: set[str] = set()
    for i in range(max_shots):
        png = await device.screenshot()
        digest = hashlib.md5(png).hexdigest()
        if digest in seen:  # plus rien à faire défiler
            break
        seen.add(digest)
        f = out_dir / f"{prefix}_{i + 1}.png"
        f.write_bytes(png)
        shots.append(f)
        if box and i + 1 < max_shots:
            await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            for _ in range(3):
                await page.mouse.wheel(0, 250)
                await page.wait_for_timeout(250)
            await page.wait_for_timeout(min(1500, LOAD_WAIT_MS))
    return shots


async def capture_pages(pages: list[dict], out_dir: Path) -> list[dict]:
    """pages : [{"label", "url"}], l'accueil en premier. Renvoie [{"label", "files": [noms]}]."""
    from playwright.async_api import async_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.png"):
        old.unlink()
    result: list[dict] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 900, "height": 1000}, device_scale_factor=2)
        for i, entry in enumerate(pages):
            try:
                files = await _shoot(page, entry["url"], out_dir, f"p{i}", 3 if i == 0 else 2,
                                     max(HOME_WAIT_MS, LOAD_WAIT_MS) if i == 0 else LOAD_WAIT_MS)
            except Exception:  # noqa: BLE001 — une rubrique qui ne se charge pas n'empêche pas les autres
                files = []
            if files:
                result.append({"label": entry["label"], "files": [f.name for f in files]})
        await browser.close()
    return result


async def capture(url: str, out_dir: Path, max_shots: int = 4) -> list[Path]:
    res = await capture_pages([{"label": "Accueil", "url": url}], out_dir)
    return [out_dir / f for r in res for f in r["files"]]


if __name__ == "__main__":
    import json

    if sys.argv[1] == "--pages":  # preview_shots.py --pages pages.json DOSSIER → manifeste JSON
        pages = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        print(json.dumps(asyncio.run(capture_pages(pages, Path(sys.argv[3]))), ensure_ascii=False))
    else:
        files = asyncio.run(capture(sys.argv[1], Path(sys.argv[2])))
        print("\n".join(str(f) for f in files))
