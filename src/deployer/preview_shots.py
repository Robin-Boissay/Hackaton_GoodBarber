"""Captures de l'aperçu GoodBarber (le vrai rendu de l'app, pas une maquette).

La page d'aperçu de GoodBarber refuse d'être affichée dans une autre page (X-Frame-Options: DENY) :
on en prend donc des captures du téléphone (#device), en faisant défiler l'accueil jusqu'en bas.

    python preview_shots.py URL_APERCU DOSSIER   → écrit preview_1.png, preview_2.png…
"""

from __future__ import annotations

import asyncio
import hashlib
import sys
from pathlib import Path


async def capture(url: str, out_dir: Path, max_shots: int = 4) -> list[Path]:
    from playwright.async_api import async_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("preview_*.png"):
        old.unlink()
    shots: list[Path] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 900, "height": 1000}, device_scale_factor=2)
        await page.goto(url)
        device = page.locator("#device")
        await device.wait_for(timeout=30000)
        await page.wait_for_timeout(7000)  # l'app se charge dans l'iframe du téléphone
        box = await device.bounding_box()
        seen: set[str] = set()
        for i in range(max_shots):
            png = await device.screenshot()
            digest = hashlib.md5(png).hexdigest()
            if digest in seen:  # plus rien à faire défiler
                break
            seen.add(digest)
            f = out_dir / f"preview_{i + 1}.png"
            f.write_bytes(png)
            shots.append(f)
            if box:
                await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                for _ in range(3):
                    await page.mouse.wheel(0, 250)
                    await page.wait_for_timeout(250)
                await page.wait_for_timeout(1500)
        await browser.close()
    return shots


if __name__ == "__main__":
    files = asyncio.run(capture(sys.argv[1], Path(sys.argv[2])))
    print("\n".join(str(f) for f in files))
