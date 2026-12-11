"""Passe lente (≈ 20-40 s) : ce qu'un navigateur voit et que la collecte HTTP rapide ne voit pas.

- DA mesurée sur la page d'accueil affichée (couleurs de l'en-tête et des boutons, polices, arrondis),
  captures ordinateur et mobile ;
- aperçu public d'Instagram et de Facebook (profil, dernières publications), sans connexion ;
- sélection des visuels : téléchargés, mesurés, logos/icônes/doublons écartés, classés, copiés en local.

Les trois premières tâches tournent en parallèle, chacune avec son propre navigateur (l'API synchrone de
Playwright reste dans le fil qui l'a créée). Appelée depuis l'asyncio du pipeline via asyncio.to_thread.

Mémoire : chaque Chromium pèse ≈ 350-400 Mo. ENRICH_MAX_BROWSERS (défaut 2) borne le nombre de navigateurs
ouverts en même temps : 3 ≈ 1,4 Go et le plus rapide ; 2 ≈ 0,8 Go ; 1 ≈ 0,5 Go mais ≈ 10 s de plus.
"""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from src.models.enriched import EnrichmentResult, ImageCandidate


def _timed(result: EnrichmentResult, key: str, fn, *args, on_step=None):
    if on_step:
        on_step(key, "running")
    t0 = time.perf_counter()
    try:
        return fn(*args)
    finally:
        result.timings[key] = round(time.perf_counter() - t0, 1)
        if on_step:
            on_step(key, "done")


def _design(result: EnrichmentResult, website: str, out_dir: Path, as_visitor: bool = False):
    from src.enrich.browser import browser
    from src.enrich.visual import measure_site
    for attempt in (1, 2):  # une nouvelle tentative si le navigateur échoue (démarrage, plantage)
        try:
            with browser(as_visitor=as_visitor) as b:
                return measure_site(b, website, out_dir)
        except Exception:
            if attempt == 2:
                raise
            time.sleep(1)


def run_enrichment(
    website: str | None,
    social_links: dict[str, str],
    seed_images: list[ImageCandidate],
    out_dir: Path,
    *,
    with_social: bool = True,
    on_step=None,
    logo_url: str | None = None,
    as_visitor: bool = False,
) -> EnrichmentResult:
    """as_visitor : site autorisé par le client, consulté comme avec un Chrome ordinaire (seulement son site,
    pas Instagram ni Facebook)."""
    """on_step(clé, "running"|"done") : suivi de progression (direction_artistique, reseaux_sociaux, visuels)."""
    result = EnrichmentResult(website=website, out_dir=str(out_dir))
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        from src.enrich.social import collect_social
    except ImportError:
        result.errors.append("Playwright absent : enrichissement impossible "
                             "(pip install playwright curl_cffi && playwright install chromium)")
        return result

    t0 = time.perf_counter()
    max_browsers = max(1, int(os.getenv("ENRICH_MAX_BROWSERS", "2")))
    with ThreadPoolExecutor(max_workers=min(2, max_browsers)) as ex:
        f_design = (ex.submit(_timed, result, "direction_artistique", _design, result, website, out_dir, as_visitor,
                              on_step=on_step)
                    if website else None)
        f_social = (ex.submit(_timed, result, "reseaux_sociaux", collect_social, social_links, max(1, max_browsers - 1),
                              on_step=on_step) if with_social else None)
        if f_design is not None:
            try:
                design, images, logos, error = f_design.result()
                result.design, result.logo_candidates = design, logos
                seed_images = images + seed_images
                if error:
                    result.errors.append(error)
            except Exception as e:  # noqa: BLE001 - navigateur introuvable, etc.
                result.errors.append(f"Navigateur indisponible : {e.__class__.__name__} : {str(e)[:150]}")
        if f_social is not None:
            try:
                result.social = f_social.result()
            except Exception as e:  # noqa: BLE001
                result.errors.append(f"Réseaux sociaux : {e.__class__.__name__} : {str(e)[:150]}")
    for prof in result.social:
        if prof.error:
            result.errors.append(f"{prof.network} ({prof.url}) : {prof.error}")
        seed_images += [ImageCandidate(url=p.image, source=prof.network, alt=p.text[:150],  # type: ignore[arg-type]
                                       context=f"publication {p.url}") for p in prof.posts if p.image]

    from src.enrich.media import logo_colors, select_images
    from src.utils.colors import vivid
    logo = (result.logo_candidates or [None])[0] or logo_url
    if logo and logo.startswith("http"):
        result.logo_colors = logo_colors(logo, as_visitor=as_visitor)
    if logo_url and logo_url != logo and logo_url.startswith("http") and not any(vivid(c) for c in result.logo_colors):
        # logo vu sur la page sans couleur de marque : celles du logo de la passe rapide
        result.logo_colors = result.logo_colors + logo_colors(logo_url, as_visitor=as_visitor)
    result.images = _timed(result, "visuels", select_images, seed_images, out_dir, set(result.logo_candidates),
                           on_step=on_step)
    result.timings["total"] = round(time.perf_counter() - t0, 1)
    return result
