"""Contrôle qualité affiché après la création de l'app (tâche C).

Tout est calculé à partir du rapport du constructeur (`deployment_report.json`) : aucun appel réseau.
Chaque vérification : {"id", "status": "ok" | "warn", "label", "detail"} — rédigée pour le client.
Une vérification impossible (ancien rapport sans la donnée) n'est pas affichée.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent / "deployer"))
from titles import is_utility_page, tidy_title  # noqa: E402

# Gabarits de liste qui réservent une grande zone d'image à chaque élément
IMAGE_LIST_TEMPLATES = {"Visual Card", "Une Grid Visual", "Grid Visual", "Visual", "Ratio", "Immersive", "Une Story",
                        "Visual Cards", "Slideshow", "Immersive Card Banner"}
SECTION_NAMES = {"articles": "Actualités", "events": "Agenda", "places": "Lieux", "photos": "Galerie",
                 "videos": "Vidéos", "products": "Boutique"}


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def quality_checks(report: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []

    def add(cid: str, ok: bool, label: str, detail: str) -> None:
        out.append({"id": cid, "status": "ok" if ok else "warn", "label": label, "detail": detail})

    ver = report.get("verification") or {}
    checks = [c for c in ver.get("checks") or [] if c.get("section") != "about"]
    pub = report.get("published_contents") or []
    app_name = ((report.get("design_plan") or {}).get("app_name") or "")

    # 1. Rubriques : toutes en ligne, aucune vide
    if checks:
        empty = [c.get("page") or c.get("section") for c in checks if c.get("items") == 0]
        hidden = [c.get("page") or c.get("section") for c in checks if not (c.get("published") and c.get("in_menu"))]
        counts = ", ".join(f"{c.get('page')} ({c.get('items')})" for c in checks if c.get("items"))
        add("sections", not empty and not hidden, "Rubriques remplies et dans le menu",
            counts if not (empty or hidden) else
            "À compléter : " + ", ".join(sorted(set(empty + hidden))) + " (vide ou hors du menu).")

    # 2. Contenus publiés
    if pub:
        failed = [p for p in pub if not p.get("ok")]
        add("published", not failed, "Contenus publiés",
            f"{len(pub) - len(failed)} sur {len(pub)} en ligne." if not failed else
            f"{len(failed)} contenu(s) refusé(s) par GoodBarber : {', '.join(str(p.get('title'))[:40] for p in failed[:3])}.")

    # 3. Photos et cases grises
    with_flag = [p for p in pub if "image" in p and p.get("type") not in ("page", "photo")]
    if with_flag:
        bare = [p for p in with_flag if not p.get("image")]
        risky = []
        for c in checks:
            tpl = (c.get("layouts") or {}).get("list")
            sec_bare = [p for p in bare if p.get("section") == c.get("page")]
            if tpl in IMAGE_LIST_TEMPLATES and sec_bare:
                risky.append(f"{c.get('page')} (gabarit « {tpl} »)")
        add("images", not risky, "Photos et aucune case grise",
            (f"{len(with_flag) - len(bare)} contenu(s) sur {len(with_flag)} avec leur photo"
             + (f" ; {_plural(len(bare), 'contenu sans photo pertinente est présenté', 'contenus sans photo pertinente sont présentés')}"
                " sans grande zone d'image." if bare else ".")) if not risky else
            "Cases grises possibles dans : " + ", ".join(risky) + ".")
    dropped = [h for h in report.get("human_interventions") or [] if h.startswith("Image écartée")]
    if dropped:
        add("small_images", True, "Pas d'image floue",
            f"{_plural(len(dropped), 'image trop petite a été écartée', 'images trop petites ont été écartées')} "
            "pour éviter un rendu flou (un visuel plus grand peut être ajouté ensuite).")

    # 4. Contraste
    if "contrast_fixes" in report or "contrast_ratios" in report:
        fixes = report.get("contrast_fixes") or []
        ratios = report.get("contrast_ratios") or {}
        low = [k for k, v in ratios.items() if isinstance(v, (int, float)) and k in ("text", "text_muted", "accent_text")
               and v < 4.5]
        add("contrast", not low, "Textes lisibles (contraste)",
            ("Contraste vérifié sur chaque écran" + (f", {_plural(len(fixes), 'couleur corrigée', 'couleurs corrigées')}"
                                                     " automatiquement." if fixes else ".")) if not low else
            "Contraste insuffisant pour : " + ", ".join(low) + ".")

    # 5. Titres
    titles = [str(p.get("title") or "") for p in pub if p.get("type") not in ("page", "photo")]
    if titles:
        same = lambda a, b: a.replace("\u00a0", " ") == b.replace("\u00a0", " ")  # noqa: E731
        messy = [t for t in titles if is_utility_page(t) or not same(tidy_title(t, app_name), t)]
        add("titles", not messy, "Titres propres",
            "Aucun titre de page technique, en capitales ou suffixé du nom du site." if not messy else
            f"{len(messy)} titre(s) à revoir : {', '.join(t[:40] for t in messy[:3])}.")

    # 6. Restes de la boutique de démonstration
    if "foreign_in_menu" in ver:
        foreign = ver.get("foreign_in_menu") or []
        add("leftovers", not foreign, "Aucun reste de l'ancienne app",
            "Le menu ne contient que vos rubriques." if not foreign else
            "Encore dans le menu : " + ", ".join(str(f) for f in foreign[:5]) + ".")
    return out


def quality_for_run(run_dir: Path) -> list[dict[str, str]]:
    f = run_dir / "deployment_report.json"
    if not f.exists():
        return []
    try:
        return quality_checks(json.loads(f.read_text(encoding="utf-8")))
    except (ValueError, OSError):
        return []
