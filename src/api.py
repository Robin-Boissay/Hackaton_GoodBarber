"""API HTTP FastAPI + Interface web complète de saisie, vérification et édition humaine (Collecté vs Généré)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from src.adapters.goodbarber_export import blueprint_to_goodbarber_payload, validate_against_contract
from src.collectors.open_data import fetch_sirene_company
from src.collectors.prefill import (
    _domain_match_ratio,
    is_confident_match,
    prefill_from_url,
    score_discovery_hit,
)
from src.collectors.search import classify_discovered_url, discover_web_sources, is_excluded_search_host
from src.utils.matching import is_generic_name
from src.config import get_settings
from src.models.blueprint import AppBlueprint
from src.models.goodbarber_payload import GoodBarberPayload
from src.models.input import InputQuery
from src.pipeline import enrich_blueprint, enrichment_dir_for, run_data_pipeline
from src import runs
from src.quality import quality_for_run
from src.demo import install_demos

PRESETS_PATH = Path(__file__).resolve().parent.parent / "presets" / "demo_cases.json"

app = FastAPI(
    title="GoodBarber Turnkey Data Pipeline",
    version="1.0.0",
    description="Collecte multi-sources, identité visuelle et génération du payload exact GoodBarber (Collecté vs Généré).",
)


async def _install_demo_examples() -> None:
    """Exemples prêts du dossier demo/ (mode démo sans réseau) : recopiés dans output/runs s'ils manquent."""
    try:
        added = install_demos(runs.RUNS)
        if added:
            print(f"Exemples de démonstration installés : {', '.join(added)}")
    except OSError as exc:  # un exemple illisible ne doit pas empêcher le serveur de démarrer
        print(f"Exemples de démonstration non installés : {exc}")


app.router.on_startup.append(_install_demo_examples)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/status")
async def status() -> dict[str, Any]:
    """Mode d'analyse et disponibilité de l'enrichissement (navigateur Playwright)."""
    try:
        import playwright.sync_api  # noqa: F401
        browser = True
    except ImportError:
        browser = False
    cfg = get_settings()
    search_provider = (
        "tavily" if cfg.tavily_api_key else
        "serper" if cfg.serper_api_key else
        "brave" if cfg.brave_search_api_key else
        "fallback"
    )
    return {
        "llm": cfg.effective_llm_provider,
        "model": cfg.gemini_model if cfg.gemini_active else None,
        "search": search_provider,
        "browser": browser,
        "busy": ENRICH_SLOTS.locked(),
    }


class DiscoverRequest(BaseModel):
    query: str = Field(min_length=2, max_length=160)
    description: str | None = None


class PrefillRequest(BaseModel):
    url: str = Field(min_length=4, max_length=500)
    query: str | None = None


_KIND_META: dict[str, tuple[int, str, str]] = {
    "web_search": (0, "site_officiel", "Site officiel"),
    "social": (1, "reseau_social", "Réseau social"),
    "directory": (2, "fiche", "Fiche / Annuaire"),
    "wikipedia": (3, "encyclopedie", "Wikipédia"),
    "press": (4, "presse", "Presse"),
}


_FOREIGN_TLDS = ("co.uk", "uk", "de", "it", "es", "nl", "be", "ch", "us", "com.au", "ca")


async def _french_twin(domain: str, client: httpx.AsyncClient) -> str | None:
    """Site trouvé en version étrangère (corsica-ferries.co.uk) : version .fr du même nom si elle répond."""
    bare = domain.removeprefix("www.")
    tld = next((t for t in _FOREIGN_TLDS if bare.endswith("." + t)), None)
    if not tld:
        return None
    stem = bare[: -len(tld) - 1]
    if "." in stem:  # sous-domaine : on ne devine pas
        return None
    try:
        r = await asyncio.wait_for(client.get(f"https://www.{stem}.fr"), timeout=3)
    except Exception:  # noqa: BLE001
        return None
    final = r.url.host.removeprefix("www.") if r.url.host else ""
    # 401/403 : le site existe mais refuse les robots, ce qui suffit à prouver qu’il est là
    return f"www.{stem}.fr" if (r.status_code < 400 or r.status_code in (401, 403)) and final == f"{stem}.fr" else None


@app.post("/api/discover")
async def discover_candidates(req: DiscoverRequest) -> dict[str, Any]:
    """Pré-recherche rapide pour « Est-ce bien vous ? » + pré-remplissage auto si site sûr."""
    cfg = get_settings()
    q_clean = req.query.strip()
    terms = " ".join(part.strip() for part in (q_clean, req.description or "") if part and part.strip())
    headers = {"User-Agent": cfg.user_agent, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5"}

    async with httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(6.0), follow_redirects=True) as client:
        web_task = discover_web_sources(terms, client, cfg, limit=8)
        sirene_task = fetch_sirene_company(q_clean, client)
        web_hits, sirene_res = await asyncio.gather(web_task, sirene_task, return_exceptions=True)

        def _build_candidates(hits_list: list[Any]) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            seen: set[str] = set()
            ranked = sorted(
                hits_list,
                key=lambda h: score_discovery_hit(q_clean, h.url, h.category, h.title, h.snippet),
            )
            for h in ranked:
                parsed = urlparse(h.url)
                domain = parsed.netloc.lower().removeprefix("www.")
                if not domain or domain in seen:
                    continue
                seen.add(domain)
                _, kind, badge = _KIND_META.get(h.category, (9, "web", "Site web"))
                title, snippet = h.title or domain, h.snippet or ""
                if kind == "site_officiel" and (len(parsed.path) <= 1 or _domain_match_ratio(q_clean, domain)[0] >= 0.75):
                    clean_url = f"{parsed.scheme}://{parsed.netloc}"
                    if len(parsed.path) > 1:
                        # carte de la page d'accueil : pas le titre d'un PDF ou d'une page profonde trouvés par la recherche
                        home = next((o for o in hits_list if len(urlparse(o.url).path) <= 1
                                     and urlparse(o.url).netloc.lower().removeprefix("www.") == domain), None)
                        title, snippet = (home.title or domain, home.snippet or "") if home else (domain, "")
                else:
                    clean_url = h.url
                out.append(
                    {
                        "title": title[:110],
                        "url": clean_url,
                        "domain": domain,
                        "snippet": snippet[:190],
                        "kind": kind,
                        "badge": badge,
                    }
                )
                if len(out) >= 4:
                    break
            return out

        ok_hits = [
            h.model_copy(update={"category": classify_discovered_url(h.url, q_clean)})
            for h in web_hits
            if h.status == "ok" and h.url.startswith(("http://", "https://")) and not is_excluded_search_host(h.url, q_clean)
        ] if isinstance(web_hits, list) else []
        candidates = _build_candidates(ok_hits) if ok_hits else []
        confident = bool(candidates) and is_confident_match(q_clean, candidates[0], candidates)

        # Si la 1re recherche (ex. Tavily orienté articles/comparateurs) n'a pas remonté un site officiel sûr,
        # tenter une 2e requête ciblée « site officiel » rapide pour trouver les marques connues du premier coup.
        if (
            not confident
            and not is_generic_name(q_clean)
            and (cfg.tavily_api_key or cfg.serper_api_key or cfg.brave_search_api_key)
        ):
            try:
                extra_hits = await asyncio.wait_for(
                    discover_web_sources(f"{q_clean} site officiel", client, cfg, limit=5),
                    timeout=2.8,
                )
                extra_ok = [
                    h.model_copy(update={"category": classify_discovered_url(h.url, q_clean)})
                    for h in extra_hits
                    if h.status == "ok" and h.url.startswith(("http://", "https://")) and not is_excluded_search_host(h.url, q_clean)
                ]
                if extra_ok:
                    ok_hits = ok_hits + extra_ok
                    candidates = _build_candidates(ok_hits)
                    confident = bool(candidates) and is_confident_match(q_clean, candidates[0], candidates)
            except Exception:
                pass

        if candidates and candidates[0]["kind"] == "site_officiel":
            french = await _french_twin(candidates[0]["domain"], client)
            if french:
                candidates[0].update(url=f"https://{french}", domain=french, title=french.removeprefix("www."), snippet="")

        sirene_hint: dict[str, Any] | None = None
        if isinstance(sirene_res, tuple) and sirene_res[0] is not None:
            sd = sirene_res[0].structured_data
            sirene_hint = {
                "name": sd.get("nom_complet"),
                "city": " ".join(filter(None, [str(sd.get("code_postal") or ""), str(sd.get("commune") or "").title()])).strip() or None,
                "naf": sd.get("activite_principale"),
            }

        prefill: dict[str, Any] | None = None
        if confident:
            prefill = await prefill_from_url(
                candidates[0]["url"],
                client,
                web_hits=ok_hits,
                query_name=q_clean,
                sirene_hint=sirene_hint,
                settings=cfg,
                search_fn=discover_web_sources,
            )
            if prefill and prefill.get("domain") == candidates[0]["domain"]:
                # la carte montre la page d'accueil lue par le pré-remplissage
                candidates[0]["title"] = (prefill.get("home_title") or candidates[0]["title"])[:110]
                candidates[0]["snippet"] = (prefill.get("description") or candidates[0]["snippet"])[:190]

    return {
        "query": q_clean,
        "candidates": candidates,
        "sirene_hint": sirene_hint,
        "confident": confident,
        "prefill": prefill,
    }


@app.post("/api/prefill")
async def prefill_site(req: PrefillRequest) -> dict[str, Any]:
    """Inspecte rapidement une URL saisie (ou choisie) pour pré-remplir site, réseaux, logo et description."""
    cfg = get_settings()
    headers = {"User-Agent": cfg.user_agent, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5"}
    async with httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(6.0), follow_redirects=True) as client:
        return await prefill_from_url(
            req.url,
            client,
            query_name=req.query,
            settings=cfg,
            search_fn=discover_web_sources,
        )


@app.get("/api/presets")
async def list_presets() -> dict[str, Any]:
    if not PRESETS_PATH.exists():
        return {"target_personas": [], "demo_cases": []}
    return json.loads(PRESETS_PATH.read_text(encoding="utf-8"))


@app.get("/api/schema")
async def blueprint_schema() -> dict[str, Any]:
    """Expose le JSON Schema interne AppBlueprint."""
    return AppBlueprint.model_json_schema()


@app.get("/api/schema/goodbarber")
async def goodbarber_payload_schema() -> dict[str, Any]:
    """Expose le JSON Schema exact attendu par le binôme GoodBarber (MCP/API)."""
    return GoodBarberPayload.model_json_schema()


@app.post("/api/generate")
async def generate_blueprint(query: InputQuery) -> dict[str, Any]:
    try:
        blueprint, bundle, report_md = await run_data_pipeline(
            query,
            out_json_path=Path("output/latest_blueprint.json"),
            out_goodbarber_path=Path("output/goodbarber_payload.json"),
            out_report_path=Path("output/SYNTHESE_RUN.md"),
        )
        gb_payload = blueprint_to_goodbarber_payload(blueprint, bundle)
        return {
            "goodbarber_payload": gb_payload.to_mcp_dict(),
            "blueprint": blueprint.model_dump(),
            "report_markdown": report_md,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ------------------------------------------------------------------ deux vitesses
# POST /api/runs : la version rapide (≈ 2-5 s) est enregistrée et renvoyée tout de suite ; l'enrichissement
# (navigateur, ≈ 20-40 s) continue en arrière-plan dans le même dossier output/runs/<id>/. Une seule passe
# lente à la fois : chaque navigateur pèse ≈ 350-400 Mo de RAM.
ENRICH_SLOTS = asyncio.Semaphore(1)
_BACKGROUND: set[asyncio.Task] = set()  # référence forte : une tâche non référencée peut être interrompue
ENRICH_STEPS = ("direction_artistique", "reseaux_sociaux", "visuels")


async def _enrich_run(run_id: str, blueprint: AppBlueprint, bundle, with_social: bool,
                      as_visitor: bool = False, query: InputQuery | None = None) -> None:
    steps = {k: "waiting" for k in ENRICH_STEPS if with_social or k != "reseaux_sociaux"}
    runs.write_status(run_id, enrichment="queued", steps=steps)
    async with ENRICH_SLOTS:
        runs.write_status(run_id, enrichment="running", enrich_started=time.time())

        def on_step(key: str, state: str) -> None:  # appelé depuis les fils du navigateur
            steps[key] = state
            runs.write_status(run_id, steps=dict(steps))

        try:
            changes = await enrich_blueprint(blueprint, bundle, runs.run_dir(run_id), with_social=with_social,
                                             on_step=on_step, as_visitor=as_visitor, query=query)
            runs.save_outputs(run_id, blueprint, bundle)
            runs.write_status(run_id, enrichment=blueprint.enrichment, changes=changes,
                              steps={k: "done" for k in steps})
        except Exception as exc:  # noqa: BLE001 - la version rapide reste valable
            runs.write_status(run_id, enrichment="failed", changes=[f"{exc.__class__.__name__} : {exc}"])


async def _start(query: InputQuery, enrich: bool, social: bool, confirmed: str | None = None) -> str:
    human_notes = [confirmed] if confirmed and confirmed.strip() else None
    blueprint, bundle, _ = await run_data_pipeline(query, human_interventions=human_notes)
    run_id = runs.new_run_id(query.name or query.display_label())
    runs.write_status(run_id, name=query.name or query.display_label(), created=time.time(),
                      query=query.model_dump(), enrichment="queued" if enrich else "none")
    runs.save_outputs(run_id, blueprint, bundle)
    if enrich:
        task = asyncio.create_task(_enrich_run(run_id, blueprint.model_copy(deep=True),
                                               bundle.model_copy(deep=True), social,
                                               query.authorized_site, query))
        _BACKGROUND.add(task)
        task.add_done_callback(_BACKGROUND.discard)
    return run_id


@app.post("/api/runs")
async def start_run(
    query: InputQuery,
    enrich: bool = True,
    social: bool = True,
    confirmed: str | None = None,
) -> dict[str, Any]:
    """Version rapide immédiate + enrichissement en arrière-plan. Renvoie le résumé du tableau de bord."""
    try:
        run_id = await _start(query, enrich, social, confirmed=confirmed)
    except Exception as exc:
        detail = str(exc).strip().splitlines()[0][:200] if str(exc).strip() else type(exc).__name__
        raise HTTPException(status_code=500, detail=f"L'analyse n'a pas pu aboutir ({detail}). Vérifiez le nom ou "
                                                    "ajoutez l'adresse du site, puis réessayez.") from exc
    return runs.summarize(run_id)


class PayloadEditRequest(BaseModel):
    goodbarber_payload: dict[str, Any]
    human_interventions: list[str] = Field(default_factory=list)


@app.put("/api/runs/{run_id}/payload")
async def update_run_payload(run_id: str, body: PayloadEditRequest) -> dict[str, Any]:
    """Sauvegarde les retouches effectuées dans le Studio GoodBarber et re-valide le contrat MCP."""
    try:
        return runs.save_edited_payload(run_id, body.goodbarber_payload, body.human_interventions)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/runs")
async def list_runs() -> list[dict[str, Any]]:
    return runs.list_runs()


@app.delete("/api/runs")
async def clear_all_runs() -> dict[str, int]:
    """Supprime tout l'historique des analyses locales."""
    if _DEPLOY_LOCK.locked():
        raise HTTPException(status_code=409, detail="un envoi GoodBarber est en cours")
    return {"deleted": runs.clear_runs()}


@app.delete("/api/runs/{run_id}")
async def delete_single_run(run_id: str) -> dict[str, str]:
    """Supprime une analyse précise de l'historique."""
    if _DEPLOY_LOCK.locked():
        raise HTTPException(status_code=409, detail="un envoi GoodBarber est en cours")
    try:
        deleted = runs.delete_run(run_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="exécution inconnue") from None
    if not deleted:
        raise HTTPException(status_code=404, detail="exécution inconnue")
    return {"deleted": run_id}


@app.get("/api/runs/{run_id}")
async def run_summary(run_id: str) -> dict[str, Any]:
    try:
        if not runs.run_dir(run_id).exists():
            raise ValueError
        return runs.summarize(run_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="exécution inconnue") from None


# ---------- Envoi vers l'app GoodBarber (MCP_SERVER_URL du .env) ----------
_DEPLOY_LOCK = asyncio.Lock()
_CURRENT_APP = Path("output/runs/current_app.txt")  # exécution actuellement installée dans l'app  # une seule app cible : un envoi à la fois


def _deploy_state(run_id: str) -> dict[str, Any]:
    f = runs.run_dir(run_id) / "deploy_status.json"
    st = runs._read_json_safe(f) or {"state": "none"}
    log = runs.run_dir(run_id) / "deploy.log"
    st["log"] = log.read_text(encoding="utf-8", errors="replace").splitlines()[-60:] if log.exists() else []
    # une seule app GoodBarber cible : seule la dernière exécution installée y est encore
    st["installed"] = _CURRENT_APP.exists() and _CURRENT_APP.read_text(encoding="utf-8").strip() == run_id
    if st.get("state") == "done":  # contrôle qualité de l'app obtenue (rapport du constructeur, sans réseau)
        st["quality"] = quality_for_run(runs.run_dir(run_id))
    return st


def _write_deploy(run_id: str, **fields: Any) -> None:
    runs.atomic_write_text(runs.run_dir(run_id) / "deploy_status.json", json.dumps(fields, ensure_ascii=False))


_FAILURE_HINTS = [  # (motif dans les journaux, cause lisible) — le premier qui correspond l'emporte
    (re.compile(r"No such file or directory: '?npx|npx: command not found|FileNotFoundError.*npx", re.I),
     "Node.js est introuvable sur ce poste (la connexion à GoodBarber passe par « npx mcp-remote »)."),
    (re.compile(r"\b401 [A-Za-z]|unauthori[sz]ed|invalid_token|invalid_grant|OAuth.*(error|fail)", re.I),
     "GoodBarber a refusé la connexion : reconnectez le compte (une fenêtre de connexion s'ouvre au prochain essai)."),
    (re.compile(r"ENOTFOUND|ECONNREFUSED|ECONNRESET|ETIMEDOUT|getaddrinfo|fetch failed|Connection (refused|reset)", re.I),
     "Le serveur GoodBarber est injoignable : vérifiez la connexion internet puis réessayez."),
    (re.compile(r"\b(503|429) [A-Za-z]|RESOURCE_EXHAUSTED|UNAVAILABLE|overloaded|quota", re.I),
     "Le service d'IA est momentanément saturé : réessayez dans une minute."),
]


def _deploy_failure_reason(d: Path) -> str:
    """Cause lisible d'un envoi qui a échoué, tirée de deploy.log (sortie) et deploy_mcp.log (erreurs)."""
    out = (d / "deploy.log").read_text(encoding="utf-8", errors="replace") if (d / "deploy.log").exists() else ""
    err = (d / "deploy_mcp.log").read_text(encoding="utf-8", errors="replace") if (d / "deploy_mcp.log").exists() else ""
    json_errors = [ln.split("JSON :", 1)[1].strip() for ln in out.splitlines() if "✗ JSON :" in ln]
    if json_errors:
        return "Les données de l'analyse sont incomplètes : " + json_errors[0]
    for pattern, reason in _FAILURE_HINTS:
        if pattern.search(err) or pattern.search(out):
            return reason
    last = next((ln.strip() for ln in reversed(err.splitlines()) if ln.strip() and not ln.startswith("[")), "")
    return f"Erreur technique : {last[:200]}" if last else "Erreur technique (détails dans deploy_mcp.log)."


async def _deploy(run_id: str) -> None:
    d = runs.run_dir(run_id)
    async with _DEPLOY_LOCK:
        _write_deploy(run_id, state="running")
        try:
            report = d / "deployment_report.json"
            report.unlink(missing_ok=True)  # pas de rapport d'un envoi précédent
            # DEPLOYER=builder (défaut) : constructeur ai_app_builder.py (templates, plan Gemini) ;
            # DEPLOYER=legacy : ancienne chaîne from_scraping.py + scraping_orchestrator.py
            if os.getenv("DEPLOYER", "builder").strip().lower() == "legacy":
                cmd = ["src/deployer/from_scraping.py", str(d / "goodbarber_payload.json"), str(d / "blueprint.json"),
                       "--out", str(d / "mcp_blueprint.json"), "--deploy"]
            else:
                cmd = ["src/deployer/build_from_run.py", str(d / "goodbarber_payload.json"), str(d)]
            with open(d / "deploy.log", "w") as out, open(d / "deploy_mcp.log", "w") as err:
                proc = await asyncio.create_subprocess_exec(sys.executable, "-u", *cmd, stdout=out, stderr=err)
                code = await proc.wait()
            preview = None
            if report.exists():
                rep = json.loads(report.read_text(encoding="utf-8"))
                info = (rep.get("app") or {}).get("preview_url") or rep.get("preview_info") or {}
                m = re.search(r"https://\S+", info.get("raw", "") if isinstance(info, dict) else str(info))
                preview = m.group(0) if m else None
            if code == 0 and report.exists():
                shots: list[dict[str, Any]] = []
                # l'app est prête dès maintenant (bouton « Tester l'app ») ; les captures suivent en arrière-plan
                _write_deploy(run_id, state="done", preview=preview, shots=[], shots_pending=bool(preview))
                _CURRENT_APP.write_text(run_id, encoding="utf-8")
                if preview:  # captures du vrai rendu GoodBarber, accueil puis chaque rubrique (X-Frame DENY)
                    links = await asyncio.create_subprocess_exec(
                        sys.executable, "src/deployer/from_scraping.py", "--preview-pages",
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                    out, _ = await links.communicate()
                    try:
                        pages = json.loads(out.decode().strip().splitlines()[-1])
                    except (ValueError, IndexError):
                        pages = [{"label": "Accueil", "url": preview}]
                    (d / "preview_pages.json").write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
                    cap = await asyncio.create_subprocess_exec(
                        sys.executable, "src/deployer/preview_shots.py", "--pages", str(d / "preview_pages.json"),
                        str(d / "preview"), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                    out, _ = await cap.communicate()
                    try:
                        shots = [{"label": x["label"], "files": [f"preview/{f}" for f in x["files"]]}
                                 for x in json.loads(out.decode().strip().splitlines()[-1])]
                    except (ValueError, IndexError, KeyError):
                        shots = []
                _write_deploy(run_id, state="done", preview=preview, shots=shots)
            else:
                _write_deploy(run_id, state="error", error=_deploy_failure_reason(d), code=code)
        except Exception as exc:  # noqa: BLE001
            _write_deploy(run_id, state="error", error=f"Erreur technique : {exc}")


@app.post("/api/runs/{run_id}/deploy")
async def deploy_run(run_id: str) -> dict[str, Any]:
    """Vide l'app GoodBarber du .env et y installe cette exécution (≈ 3 min, en arrière-plan)."""
    try:
        d = runs.run_dir(run_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="exécution inconnue") from None
    if not (d / "goodbarber_payload.json").exists():
        raise HTTPException(status_code=404, detail="exécution inconnue")
    if runs.read_status(run_id).get("enrichment") in ("queued", "running"):
        raise HTTPException(status_code=409, detail="enrichissement en cours : attendez la fin")
    if _DEPLOY_LOCK.locked():
        raise HTTPException(status_code=409, detail="un envoi est déjà en cours")
    _write_deploy(run_id, state="running")
    task = asyncio.create_task(_deploy(run_id))
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    return _deploy_state(run_id)


@app.post("/api/preview")
async def new_preview() -> dict[str, Any]:
    """Nouveau lien d'aperçu de l'app GoodBarber (les liens expirent au bout d'une heure)."""
    proc = await asyncio.create_subprocess_exec(sys.executable, "src/deployer/from_scraping.py", "--preview",
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    url = out.decode().strip().splitlines()[-1] if out.strip() else ""
    if not url.startswith("https://"):
        raise HTTPException(status_code=502, detail="aperçu indisponible")
    return {"preview": url}


@app.get("/api/preview/pages")
async def preview_pages() -> dict[str, Any]:
    """Liens d'aperçu frais (1 h) de l'accueil puis de chaque rubrique du menu : [{label, url}].

    Sert la fenêtre « téléphone » de l'interface : la page d'aperçu GoodBarber y est ouverte normalement
    (fenêtre à part, pas de cadre), et les boutons de rubrique y chargent la page voulue."""
    proc = await asyncio.create_subprocess_exec(sys.executable, "src/deployer/from_scraping.py", "--preview-pages",
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    try:
        pages = json.loads(out.decode().strip().splitlines()[-1])
    except (ValueError, IndexError):
        pages = []
    pages = [p for p in pages if isinstance(p, dict) and str(p.get("url", "")).startswith("https://")]
    if not pages:
        raise HTTPException(status_code=502, detail="aperçu indisponible")
    return {"pages": pages}


@app.get("/api/runs/{run_id}/deploy")
async def deploy_status(run_id: str) -> dict[str, Any]:
    try:
        return _deploy_state(run_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="exécution inconnue") from None


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


@app.get("/files/{path:path}")
async def public_file(path: str) -> FileResponse:
    """Images copiées localement (photos Instagram/Facebook…), référencées dans le JSON GoodBarber.
    Lecture seule, limitée aux images du dossier output/."""
    from src.config import OUTPUT_DIR
    base = OUTPUT_DIR.resolve()
    target = (base / path).resolve()
    if base not in target.parents or target.suffix.lower() not in IMAGE_SUFFIXES or not target.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(target)


@app.get("/api/runs/{run_id}/files/{path:path}")
async def run_file(run_id: str, path: str) -> FileResponse:
    """Fichiers d'une exécution (lecture seule, sans sortir de son dossier)."""
    try:
        base = runs.run_dir(run_id).resolve()
    except ValueError:
        raise HTTPException(status_code=404) from None
    target = (base / path).resolve()
    if base not in target.parents or not target.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(target)


# Compatibilité avec l'interface de revue (/revue) : mêmes données au format blueprint / payload
def _legacy(run_id: str) -> dict[str, Any]:
    d = runs.run_dir(run_id)
    st = runs.read_status(run_id)
    bp = json.loads((d / "blueprint.json").read_text(encoding="utf-8"))
    return {"job_id": run_id, "enrichment": st.get("enrichment", "none"),
            "status": {"queued": "queued", "running": "running"}.get(st.get("enrichment"), st.get("enrichment")),
            "changes": st.get("changes", []), "contract": st.get("contract"), "blueprint": bp,
            "goodbarber_payload": json.loads((d / "goodbarber_payload.json").read_text(encoding="utf-8")),
            # rapport facultatif : son absence ne doit pas rendre l'analyse illisible dans /revue
            "report_markdown": (d / "SYNTHESE_RUN.md").read_text(encoding="utf-8")
            if (d / "SYNTHESE_RUN.md").exists() else ""}


@app.post("/api/jobs")
async def start_job(query: InputQuery, enrich: bool = True, social: bool = True) -> dict[str, Any]:
    try:
        return _legacy(await _start(query, enrich, social))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/jobs/{job_id}")
async def job_state(job_id: str) -> dict[str, Any]:
    try:
        return _legacy(job_id)
    except (ValueError, FileNotFoundError):
        raise HTTPException(status_code=404, detail="tâche inconnue") from None


@app.get("/api/jobs/{job_id}/files/{path:path}")
async def job_file(job_id: str, path: str) -> FileResponse:
    return await run_file(job_id, path)


REVIEW_UI_HTML = """<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>GoodBarber Turnkey — Collecte Multi-Sources &amp; Vérification Client</title>
  <style>
    * { box-sizing: border-box; }
    body { font-family: system-ui, -apple-system, Segoe UI, sans-serif; margin: 0; background: #f1f5f9; color: #0f172a; }
    header { background: linear-gradient(135deg, #0f172a, #1e3a8a); color: #fff; padding: 1.25rem 2rem; }
    *, *::before, *::after { box-sizing: border-box; }  /* champs à 100 % + marge intérieure : débordaient sur téléphone */
    main { max-width: 1120px; margin: 1.5rem auto; padding: 0 1rem 3rem; display: grid; gap: 1.25rem; }
    main > * { min-width: 0; }
    .card { background: #fff; border-radius: 12px; padding: 1.25rem 1.5rem; box-shadow: 0 1px 4px rgba(15,23,42,.08); }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 1rem; }
    .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: .75rem; }
    label { display: block; font-weight: 600; margin-top: .65rem; font-size: .88rem; color: #334155; }
    input, textarea, select { width: 100%; padding: .55rem .7rem; margin-top: .25rem; border: 1px solid #cbd5e1; border-radius: 8px; font-size: .92rem; }
    input[type="color"] { height: 40px; padding: 3px; cursor: pointer; }
    button { margin-top: .9rem; background: #2563eb; color: #fff; border: 0; padding: .68rem 1.15rem; border-radius: 8px; font-weight: 600; cursor: pointer; font-size: .9rem; }
    button:hover { background: #1d4ed8; }
    button.secondary { background: #334155; }
    button.secondary:hover { background: #1e293b; }
    button.danger { background: #fee2e2; color: #991b1b; padding: .3rem .65rem; margin-top: 0; font-size: .78rem; }
    button.danger:hover { background: #fecaca; }
    .btn-row { display: flex; flex-wrap: wrap; gap: .6rem; align-items: center; }
    .badge { display: inline-block; padding: .15rem .55rem; border-radius: 999px; font-size: .74rem; font-weight: 700; vertical-align: middle; }
    .collected { background: #dcfce7; color: #166534; }
    .generated, .ai_generated { background: #f3e8ff; color: #6b21a8; }
    .hybrid { background: #fef3c7; color: #92400e; }
    .status-ok, .status-success { background: #dcfce7; color: #166534; }
    .status-failed { background: #fee2e2; color: #991b1b; }
    .status-skipped { background: #e2e8f0; color: #475569; }
    .steps { display: flex; flex-wrap: wrap; gap: .5rem; margin-top: .9rem; }
    .step { flex: 1; min-width: 170px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: .55rem .75rem; font-size: .82rem; color: #64748b; }
    .step.active { border-color: #2563eb; background: #eff6ff; color: #1d4ed8; font-weight: 600; }
    .step.done { border-color: #16a34a; background: #f0fdf4; color: #15803d; font-weight: 600; }
    .tabs { display: flex; flex-wrap: wrap; gap: .4rem; border-bottom: 1px solid #e2e8f0; padding-bottom: .6rem; margin-bottom: 1rem; }
    .tab { background: #f1f5f9; color: #334155; margin-top: 0; padding: .45rem .85rem; font-size: .84rem; }
    .tab.active { background: #0f172a; color: #fff; }
    .item-row { border: 1px solid #e2e8f0; border-radius: 8px; padding: .75rem; margin-bottom: .6rem; display: flex; justify-content: space-between; gap: 1rem; align-items: flex-start; }
    .item-row > div { flex: 1; min-width: 0; overflow-wrap: anywhere; }  /* le texte se replie, le bouton reste visible */
    .item-row > button { flex: none; }
    .photo-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: .75rem; }
    .photo-card { border: 1px solid #e2e8f0; border-radius: 8px; overflow: hidden; background: #f8fafc; }
    .photo-card img { width: 100%; height: 110px; object-fit: cover; display: block; }
    .photo-card .meta { padding: .45rem; font-size: .78rem; display: flex; justify-content: space-between; align-items: center; }
    .logo-preview { width: 68px; height: 68px; border-radius: 14px; object-fit: contain; border: 1px solid #cbd5e1; background: #fff; }
    .alert-warn { background: #fef3c7; color: #92400e; padding: .8rem 1rem; border-radius: 8px; margin: .75rem 0; font-size: .88rem; }
    table { width: 100%; border-collapse: collapse; font-size: .84rem; }
    th, td { text-align: left; padding: .45rem .6rem; border-bottom: 1px solid #e2e8f0; }
    pre { background: #0f172a; color: #e2e8f0; padding: 1rem; border-radius: 8px; overflow: auto; max-height: 400px; font-size: .78rem; }
  </style>
</head>
<body>
  <header>
    <h1 style="margin:0;font-size:1.35rem;">GoodBarber Turnkey — Collecte Multi-Sources &amp; Vérification Client</h1>
    <p style="margin:.25rem 0 0;opacity:.85;font-size:.9rem;">Hackathon Université de Corse 2026 • Collecté vs IA Généré • Human-in-the-Loop • Export contrat GoodBarber</p>
  </header>

  <main>
    <!-- ECRAN 1 : SAISIE -->
    <div class="card">
      <h2 style="margin-top:0;">1. Décrire l'entité cible</h2>
      <div class="grid-2">
        <div>
          <label>Cas de démo rapide</label>
          <select id="presetSelect"><option value="">-- Saisie libre --</option></select>
        </div>
        <div>
          <label>Catégorie (optionnel)</label>
          <select id="entityType">
            <option value="">Détection automatique</option>
            <option value="collectivite">Collectivité / Mairie / Tourisme</option>
            <option value="entreprise">Entreprise / Commerce / Restaurant</option>
            <option value="association">Association / Festival / Club</option>
            <option value="personnalite">Personnalité publique / Créateur</option>
            <option value="autre">Autre</option>
          </select>
        </div>
      </div>
      <div class="grid-2">
        <div>
          <label>Nom de l'entité</label>
          <input id="name" placeholder="Ex: Ville de Corte, Brasserie Pietra, Boulangerie U Fornu..." />
        </div>
        <div>
          <label>URL du logo (optionnel, utile si pas de site)</label>
          <input id="logoInput" placeholder="https://.../logo.png" />
        </div>
      </div>
      <label>Description libre (optionnel)</label>
      <textarea id="description" rows="2" placeholder="Activité, ville, publics visés..."></textarea>
      <label>URLs de référence (une par ligne, optionnel)</label>
      <textarea id="urls" rows="2" placeholder="https://..."></textarea>

      <label style="display:flex;gap:.5rem;align-items:center;font-weight:400;margin-top:.6rem;">
        <input type="checkbox" id="enrichChk" checked style="width:auto;">
        Enrichir ensuite (≈ 30 s) : DA mesurée sur le site affiché, Instagram/Facebook, sélection des visuels
      </label>

      <div class="btn-row">
        <button id="runBtn">Lancer la collecte &amp; générer le projet</button>
        <span id="status" style="font-size:.9rem;color:#475569;margin-top:.85rem;"></span>
      </div>

      <!-- ECRAN 2 : PROGRESSION -->
      <div id="progressSteps" class="steps" style="display:none;">
        <div class="step" id="st1">1. Découverte multi-sources</div>
        <div class="step" id="st2">2. Crawl Web &amp; Open Data</div>
        <div class="step" id="st3">3. Identité visuelle &amp; WCAG</div>
        <div class="step" id="st4">4. Structuration &amp; Export GoodBarber</div>
      </div>
    </div>

    <!-- ECRAN 3 & 4 : VERIFICATION, EDITION & EXPORT -->
    <div id="resultArea" style="display:none;" class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:.5rem;">
        <h2 style="margin:0;">2. Vérification &amp; ajustements rapides</h2>
        <div id="kpiLine" style="font-size:.86rem;color:#334155;"></div>
      </div>

      <div id="coldStartBanner"></div>
      <div id="enrichBanner"></div>

      <!-- Identité & Branding éditables -->
      <div class="grid-3" style="margin-top:.75rem;padding:.9rem;background:#f8fafc;border-radius:10px;border:1px solid #e2e8f0;">
        <div>
          <label style="margin-top:0;">Nom de l'app (<span id="charCount">0</span>/30 car.)</label>
          <input id="editAppName" maxlength="30" />
          <label>Secteur GoodBarber</label>
          <select id="editSector">
            <option value="collectivite_tourisme">collectivite_tourisme</option>
            <option value="restaurant">restaurant</option>
            <option value="ecommerce">ecommerce</option>
            <option value="association">association</option>
            <option value="media">media</option>
            <option value="other_content">other_content</option>
          </select>
        </div>
        <div>
          <label style="margin-top:0;">Couleur primaire &amp; secondaire</label>
          <div style="display:flex;gap:.5rem;align-items:center;margin-top:.25rem;">
            <input type="color" id="editPrimary" style="width:60px;" />
            <input type="color" id="editSecondary" style="width:60px;" />
            <span id="wcagLive" style="font-size:.8rem;color:#334155;"></span>
          </div>
          <label>Logo de l'application</label>
          <div style="display:flex;gap:.6rem;align-items:center;margin-top:.25rem;">
            <img id="logoPreview" class="logo-preview" alt="Logo" />
            <input id="editLogoUrl" placeholder="https://.../logo.png" />
          </div>
        </div>
        <div>
          <label style="margin-top:0;">Coordonnées (Lieu principal)</label>
          <input id="editAddress" placeholder="Adresse postale complète" />
          <input id="editPhone" placeholder="Téléphone (+33...)" style="margin-top:.4rem;" />
          <input id="editWebsite" placeholder="Site web (https://...)" style="margin-top:.4rem;" />
        </div>
      </div>

      <!-- Onglets de vérification -->
      <div class="tabs" style="margin-top:1rem;">
        <button class="tab active" data-tab="articles">Articles (<span id="cntArticles">0</span>)</button>
        <button class="tab" data-tab="events">Événements (<span id="cntEvents">0</span>)</button>
        <button class="tab" data-tab="places">Lieux (<span id="cntPlaces">0</span>)</button>
        <button class="tab" data-tab="photos">Photos (<span id="cntPhotos">0</span>)</button>
        <button class="tab" data-tab="synthesis">Sources &amp; Synthèse Jury</button>
        <button class="tab" data-tab="json">JSON GoodBarber</button>
      </div>

      <div id="tabContent"></div>

      <div class="btn-row" style="margin-top:1rem;border-top:1px solid #e2e8f0;padding-top:.75rem;">
        <button id="downloadGbBtn">Télécharger goodbarber_payload.json (Contrat Binôme GoodBarber)</button>
        <button id="downloadReportBtn" class="secondary">Télécharger SYNTHESE_RUN.md</button>
        <button id="downloadBpBtn" class="secondary">Télécharger blueprint.json</button>
      </div>
    </div>
  </main>

  <script>
    let lastBlueprint = null;
    let lastGbPayload = null;
    let lastReportMd = '';
    let activeTab = 'articles';
    let humanLog = [];

    function logHuman(msg) {
      if (!humanLog.includes(msg)) humanLog.push(msg);
      if (lastBlueprint) lastBlueprint.metrics.human_interventions = [...new Set([...lastBlueprint.metrics.human_interventions, msg])];
      if (activeTab === 'json' || activeTab === 'synthesis') renderActiveTab();
    }

    function relLum(hex) {
      const rgb = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
      const lin = rgb.map(c => c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
      return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
    }
    function wcagOnWhite(hex) {
      const l = relLum(hex);
      return ((1.05) / (l + 0.05)).toFixed(2);
    }

    async function loadPresets() {
      const res = await fetch('/api/presets');
      const data = await res.json();
      const sel = document.getElementById('presetSelect');
      (data.demo_cases || []).forEach(c => {
        const opt = document.createElement('option');
        opt.value = JSON.stringify(c.input);
        opt.textContent = `${c.label}`;
        sel.appendChild(opt);
      });
      sel.addEventListener('change', () => {
        if (!sel.value) return;
        const inp = JSON.parse(sel.value);
        document.getElementById('name').value = inp.name || '';
        document.getElementById('description').value = inp.description || '';
        document.getElementById('urls').value = (inp.urls || []).join('\\n');
        document.getElementById('entityType').value = inp.entity_type_hint || '';
      });
    }
    loadPresets();

    document.querySelectorAll('.tab').forEach(btn => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        activeTab = btn.dataset.tab;
        renderActiveTab();
      });
    });

    document.getElementById('runBtn').addEventListener('click', async () => {
      const status = document.getElementById('status');
      const stepsDiv = document.getElementById('progressSteps');
      stepsDiv.style.display = 'flex';
      const stepIds = ['st1', 'st2', 'st3', 'st4'];
      stepIds.forEach(id => document.getElementById(id).className = 'step');

      let stepIdx = 0;
      const t0 = performance.now();
      document.getElementById(stepIds[0]).classList.add('active');
      const timer = setInterval(() => {
        const elapsed = ((performance.now() - t0) / 1000).toFixed(1);
        status.textContent = `Collecte & analyse en cours (${elapsed}s)...`;
        if (stepIdx < stepIds.length - 1 && Number(elapsed) > (stepIdx + 1) * 1.1) {
          document.getElementById(stepIds[stepIdx]).className = 'step done';
          stepIdx++;
          document.getElementById(stepIds[stepIdx]).className = 'step active';
        }
      }, 250);

      const urls = document.getElementById('urls').value.split('\\n').map(s => s.trim()).filter(Boolean);
      const payload = {
        name: document.getElementById('name').value.trim() || null,
        description: document.getElementById('description').value.trim() || null,
        urls,
        entity_type_hint: document.getElementById('entityType').value || null,
        logo_url: document.getElementById('logoInput').value.trim() || null
      };

      try {
        const enrich = document.getElementById('enrichChk').checked;
        const res = await fetch('/api/jobs?enrich=' + enrich, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        const data = await res.json();
        clearInterval(timer);
        if (!res.ok) throw new Error(data.detail || 'Erreur API');
        stepIds.forEach(id => document.getElementById(id).className = 'step done');
        lastBlueprint = data.blueprint;
        lastGbPayload = data.goodbarber_payload;
        lastReportMd = data.report_markdown;
        humanLog = [...(lastBlueprint.metrics.human_interventions || [])];
        bindEditorFields();
        renderActiveTab();
        document.getElementById('resultArea').style.display = 'block';
        status.textContent = `Version rapide en ${lastBlueprint.metrics.total_duration_sec}s`;
        showContract(data.contract);
        if (data.enrichment === 'queued') followEnrichment(data.job_id, humanLog.length);
        else document.getElementById('enrichBanner').innerHTML = '';
      } catch (e) {
        clearInterval(timer);
        status.textContent = 'Erreur : ' + e.message;
      }
    });

    function esc(v) {
      return String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }

    function showContract(c) {
      if (!c) return;
      const box = document.getElementById('enrichBanner');
      const line = c.ok
        ? `<p style="margin:.4rem 0;color:#166534;font-weight:600;">Contrat MCP de l'équipe respecté</p>`
        : `<p style="margin:.4rem 0;color:#b91c1c;font-weight:600;">${c.errors.length} écart(s) au contrat MCP : ${esc(c.errors.slice(0, 3).join(' ; '))}</p>`;
      box.dataset.contract = line;
    }

    let enrichTimer = null;
    function followEnrichment(jobId, humanEditsAtStart) {
      const box = document.getElementById('enrichBanner');
      const started = Date.now();
      clearInterval(enrichTimer);
      const paint = (html) => { box.innerHTML = `<div style="border:1px solid #fed7aa;background:#fff7ed;border-radius:10px;padding:.8rem 1rem;margin:.8rem 0;">${html}${box.dataset.contract || ''}</div>`; };
      paint(`<strong>Enrichissement en cours…</strong> DA mesurée sur le site affiché, réseaux sociaux, visuels (≈ 30 s). La version rapide ci-dessous est déjà utilisable.`);
      enrichTimer = setInterval(async () => {
        const r = await fetch('/api/jobs/' + jobId);
        const j = await r.json();
        if (j.status === 'queued' || j.status === 'running') {
          paint(`<strong>Enrichissement en cours… ${Math.round((Date.now() - started) / 1000)} s</strong> DA mesurée sur le site affiché, réseaux sociaux, visuels. La version rapide ci-dessous est déjà utilisable.`);
          return;
        }
        clearInterval(enrichTimer);
        const vi = j.blueprint ? j.blueprint.visual_identity : null;
        const shot = vi && vi.screenshot_path ? `<img src="/api/jobs/${jobId}/files/${esc(vi.screenshot_path)}" alt="Capture du site" style="max-width:360px;width:100%;border:1px solid #e2e8f0;border-radius:8px;margin-top:.5rem;">` : '';
        const list = `<ul style="margin:.4rem 0 .2rem 1.1rem;">${(j.changes || []).map(c => `<li>${esc(c)}</li>`).join('')}</ul>`;
        const apply = () => {
          lastBlueprint = j.blueprint; lastGbPayload = j.goodbarber_payload; lastReportMd = j.report_markdown;
          humanLog = [...(lastBlueprint.metrics.human_interventions || [])];
          bindEditorFields(); renderActiveTab(); showContract(j.contract);
        };
        if (j.status !== 'done') { paint(`<strong>Enrichissement indisponible</strong>, la version rapide reste valable.${list}`); return; }
        if (humanLog.length === humanEditsAtStart) {
          apply();
          paint(`<strong>Enrichissement appliqué</strong> (${Math.round((Date.now() - started) / 1000)} s)${list}${shot}`);
        } else {
          paint(`<strong>Enrichissement prêt</strong>, non appliqué car vous avez modifié le projet entre-temps.${list}<button id="applyEnrich" class="secondary">Appliquer l'enrichissement</button>${shot}`);
          document.getElementById('applyEnrich').onclick = () => { apply(); paint(`<strong>Enrichissement appliqué.</strong>${list}`); };
        }
      }, 1500);
    }

    // Ouverture d'une exécution existante depuis le tableau de bord : /revue?run=<id>
    (async () => {
      const runId = new URLSearchParams(location.search).get('run');
      if (!runId) return;
      const r = await fetch('/api/jobs/' + encodeURIComponent(runId));
      if (!r.ok) return;
      const j = await r.json();
      lastBlueprint = j.blueprint; lastGbPayload = j.goodbarber_payload; lastReportMd = j.report_markdown;
      humanLog = [...(lastBlueprint.metrics.human_interventions || [])];
      document.getElementById('name').value = lastBlueprint.app_name;
      bindEditorFields(); renderActiveTab(); showContract(j.contract);
      document.getElementById('resultArea').style.display = 'block';
      document.getElementById('status').textContent = 'Exécution ' + runId + ' chargée';
    })();

    function bindEditorFields() {
      const m = lastBlueprint.metrics;
      const gb = lastGbPayload;
      document.getElementById('kpiLine').innerHTML = `
        Richesse: <code>${m.data_richness}</code> •
        <span class="badge collected">Collecté: ${m.collected_items_count}</span>
        <span class="badge ai_generated">Généré: ${m.generated_items_count}</span> •
        <strong>${m.total_duration_sec}s</strong> • <strong>$${m.estimated_cost_usd}</strong>`;

      const qs = m.recommended_human_questions || [];
      document.getElementById('coldStartBanner').innerHTML = qs.length
        ? `<div class="alert-warn"><strong>Points de vérification humaine recommandés (mode ${m.data_richness}) :</strong>
           <ul style="margin:.35rem 0 0 1.2rem;">${qs.map(q => `<li>${q}</li>`).join('')}</ul></div>`
        : '';

      const nameEl = document.getElementById('editAppName');
      nameEl.value = gb.identity.app_name;
      document.getElementById('charCount').textContent = nameEl.value.length;
      nameEl.oninput = () => {
        gb.identity.app_name = nameEl.value.slice(0, 30);
        document.getElementById('charCount').textContent = nameEl.value.length;
        logHuman(`Nom d'application ajusté : "${gb.identity.app_name}".`);
      };

      const secEl = document.getElementById('editSector');
      secEl.value = gb.identity.sector;
      secEl.onchange = () => {
        gb.identity.sector = secEl.value;
        logHuman(`Secteur ajusté manuellement : ${secEl.value}.`);
      };

      const pEl = document.getElementById('editPrimary');
      const sEl = document.getElementById('editSecondary');
      pEl.value = gb.visual_identity.primary_hex;
      sEl.value = gb.visual_identity.secondary_hex;
      const updateWcag = () => {
        const ratio = wcagOnWhite(pEl.value);
        document.getElementById('wcagLive').textContent = `Contraste WCAG : ${ratio}:1`;
      };
      updateWcag();
      pEl.oninput = () => {
        gb.visual_identity.primary_hex = pEl.value.toUpperCase();
        gb.contents.places.forEach(pl => pl.pin_color = gb.visual_identity.primary_hex);
        updateWcag();
        logHuman(`Couleur primaire ajustée : ${gb.visual_identity.primary_hex}.`);
      };
      sEl.oninput = () => {
        gb.visual_identity.secondary_hex = sEl.value.toUpperCase();
        logHuman(`Couleur secondaire ajustée : ${gb.visual_identity.secondary_hex}.`);
      };

      const logoEl = document.getElementById('editLogoUrl');
      const logoImg = document.getElementById('logoPreview');
      logoEl.value = gb.visual_identity.logo_url || '';
      logoImg.src = logoEl.value || '';
      logoEl.onchange = () => {
        gb.visual_identity.logo_url = logoEl.value.trim() || null;
        logoImg.src = gb.visual_identity.logo_url || '';
        logHuman('Logo modifié manuellement dans l\\'UI.');
      };

      const place0 = gb.contents.places[0] || null;
      const addrEl = document.getElementById('editAddress');
      const phoneEl = document.getElementById('editPhone');
      const webEl = document.getElementById('editWebsite');
      addrEl.value = place0?.address || lastBlueprint.contact.address || '';
      phoneEl.value = place0?.phone || lastBlueprint.contact.phone || '';
      webEl.value = place0?.website || lastBlueprint.contact.website || '';

      const syncContact = () => {
        if (!gb.contents.places.length && (addrEl.value.trim() || phoneEl.value.trim() || webEl.value.trim())) {
          gb.contents.places.push({
            title: gb.identity.app_name,
            summary: 'Coordonnées saisies par le client',
            address: addrEl.value.trim() || null,
            latitude: null,
            longitude: null,
            phone: phoneEl.value.trim() || null,
            website: webEl.value.trim() || null,
            pin_color: gb.visual_identity.primary_hex,
            provenance: 'collected',
            source_url: 'Saisie client',
            blocks: [{ kind: 'text', text: `<p>${addrEl.value.trim()}</p>` }]
          });
        } else if (gb.contents.places[0]) {
          gb.contents.places[0].address = addrEl.value.trim() || null;
          gb.contents.places[0].phone = phoneEl.value.trim() || null;
          gb.contents.places[0].website = webEl.value.trim() || null;
        }
        updateCounts();
        logHuman('Coordonnées complétées/vérifiées manuellement.');
      };
      addrEl.onchange = syncContact;
      phoneEl.onchange = syncContact;
      webEl.onchange = syncContact;

      updateCounts();
    }

    function updateCounts() {
      const c = lastGbPayload.contents;
      document.getElementById('cntArticles').textContent = c.articles.length;
      document.getElementById('cntEvents').textContent = c.events.length;
      document.getElementById('cntPlaces').textContent = c.places.length;
      document.getElementById('cntPhotos').textContent = c.photos.length;
    }

    function removeItem(kind, idx) {
      const removed = lastGbPayload.contents[kind].splice(idx, 1)[0];
      updateCounts();
      logHuman(`Élément retiré (${kind}) : "${removed?.title || idx}".`);
      renderActiveTab();
    }

    function renderActiveTab() {
      const box = document.getElementById('tabContent');
      const c = lastGbPayload.contents;

      if (activeTab === 'articles') {
        box.innerHTML = c.articles.length
          ? c.articles.map((a, i) => `
              <div class="item-row">
                <div>
                  <strong>${a.title}</strong> <span class="badge ${a.provenance}">${a.provenance}</span>
                  <div style="font-size:.84rem;color:#475569;margin-top:.2rem;">${a.summary || ''}</div>
                  ${a.source_url ? `<a href="${a.source_url}" target="_blank" style="font-size:.78rem;">Source : ${a.source_url}</a>` : ''}
                </div>
                <button class="danger" onclick="removeItem('articles', ${i})">Retirer</button>
              </div>`).join('')
          : '<p style="color:#64748b;">Aucun article.</p>';
      } else if (activeTab === 'events') {
        box.innerHTML = c.events.length
          ? c.events.map((e, i) => `
              <div class="item-row">
                <div>
                  <strong>${e.title}</strong> <span class="badge ${e.provenance}">${e.provenance}</span>
                  <div style="font-size:.82rem;color:#475569;">${e.starts_at || ''} • ${e.address || ''}</div>
                </div>
                <button class="danger" onclick="removeItem('events', ${i})">Retirer</button>
              </div>`).join('')
          : '<p style="color:#64748b;">Aucun événement détecté.</p>';
      } else if (activeTab === 'places') {
        box.innerHTML = c.places.length
          ? c.places.map((p, i) => `
              <div class="item-row">
                <div>
                  <strong>${p.title}</strong> <span class="badge ${p.provenance}">${p.provenance}</span>
                  <div style="font-size:.82rem;color:#475569;">${p.address || ''} ${p.phone ? '• ' + p.phone : ''}</div>
                </div>
                <button class="danger" onclick="removeItem('places', ${i})">Retirer</button>
              </div>`).join('')
          : '<p style="color:#64748b;">Aucun lieu configuré (complétez les coordonnées ci-dessus).</p>';
      } else if (activeTab === 'photos') {
        box.innerHTML = c.photos.length
          ? `<div class="photo-grid">${c.photos.map((ph, i) => `
              <div class="photo-card">
                <img src="${ph.image}" alt="${ph.title}" />
                <div class="meta">
                  <span class="badge ${ph.provenance}">${ph.provenance}</span>
                  <button class="danger" onclick="removeItem('photos', ${i})">Retirer</button>
                </div>
              </div>`).join('')}</div>`
          : '<p style="color:#64748b;">Aucune photo collectée.</p>';
      } else if (activeTab === 'synthesis') {
        const t = lastGbPayload.telemetry;
        const rows = t.sources_consulted.map(s => `
          <tr>
            <td><code>${s.type}</code></td>
            <td><a href="${s.target}" target="_blank">${s.target.slice(0, 75)}</a></td>
            <td><span class="badge status-${s.status}">${s.status}</span></td>
            <td>${s.items_extracted}</td>
          </tr>`).join('');
        box.innerHTML = `
          <h3 style="margin-top:0;">Sources consultées (${t.sources_consulted.length})</h3>
          <table><thead><tr><th>Type</th><th>URL / Cible</th><th>Statut</th><th>Items</th></tr></thead><tbody>${rows}</tbody></table>
          <h3>Journal explicite des interventions humaines</h3>
          <ul>${humanLog.map(h => `<li>${h}</li>`).join('')}</ul>
          <h3>Temps &amp; Coût LLM</h3>
          <p>Collection : <strong>${t.timings_seconds.collection || 0}s</strong> • Identité visuelle : <strong>${t.timings_seconds.visual_identity || 0}s</strong> • Synthèse : <strong>${t.timings_seconds.llm_synthesis || 0}s</strong></p>
          <p>Modèle : <code>${t.llm_usage.model}</code> • Tokens : ${t.llm_usage.prompt_tokens} in / ${t.llm_usage.completion_tokens} out • Coût estimé : <strong>$${t.llm_usage.estimated_cost_usd}</strong></p>`;
      } else if (activeTab === 'json') {
        box.innerHTML = `<pre>${JSON.stringify(lastGbPayload, null, 2)}</pre>`;
      }
    }

    function downloadFile(filename, content, mime) {
      const blob = new Blob([content], { type: mime });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      a.click();
    }
    document.getElementById('downloadGbBtn').onclick = () => lastGbPayload && downloadFile('goodbarber_payload.json', JSON.stringify(lastGbPayload, null, 2), 'application/json');
    document.getElementById('downloadBpBtn').onclick = () => lastBlueprint && downloadFile('blueprint.json', JSON.stringify(lastBlueprint, null, 2), 'application/json');
    document.getElementById('downloadReportBtn').onclick = () => lastReportMd && downloadFile('SYNTHESE_RUN.md', lastReportMd, 'text/markdown');
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
async def dashboard_ui() -> str:
    """Interface principale : formulaire, progression des deux vitesses, tableau de bord, historique."""
    return (Path(__file__).resolve().parent / "web" / "index.html").read_text(encoding="utf-8")


@app.get("/revue", response_class=HTMLResponse)
async def review_ui() -> str:
    """Interface de revue humaine détaillée (édition des contenus avant export)."""
    return REVIEW_UI_HTML
