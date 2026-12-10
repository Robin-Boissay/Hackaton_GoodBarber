# GoodBarber Turnkey — Module Data & IA (Hackathon Coding Challenge 2026)

Système réutilisable de **collecte multi-sources, analyse IA, extraction d'identité visuelle et génération d'un `AppBlueprint` JSON** prêt à être consommé par le connecteur **GoodBarber (MCP / API)** pour créer une application mobile clés en main à partir d'une présence en ligne.

---

## 1. Publics cibles (Personas)

Cet outil s'adresse à toute organisation ou personnalité dont la présence en ligne est dispersée sur plusieurs supports mais qui manque de temps ou de compétences techniques pour créer une application mobile :

1. **Collectivités locales, mairies & offices de tourisme** *(ex. Ville de Corte)* — infos réparties entre site institutionnel, agenda, Wikipedia, OpenStreetMap et réseaux sociaux.
2. **PME, artisans, producteurs & commerces locaux** *(ex. Brasserie Pietra)* — présence éclatée entre site vitrine, fiche SIRENE/annuaires, Instagram/Facebook et presse locale.
3. **Associations, clubs sportifs & festivals culturels** *(ex. Festival du Film de Lama)* — besoins événementiels/communautaires rapides avec des équipes bénévoles réduites.
4. **Personnalités publiques, artistes, créateurs & conférenciers** — hub mobile unifiant biographie, actualités, dates et réseaux sociaux.

Les personas détaillés et 3 cas de démo contrastés sont définis dans [`presets/demo_cases.json`](presets/demo_cases.json).

---

## 2. Architecture du pipeline

```text
Entrée (Nom / Description / URLs / Références)
   │
   ├── 1. Découverte & Collecte multi-sources (parallèle, asyncio)
   │      ├── Site officiel : HTML, OpenGraph, JSON-LD (Schema.org / Event), RSS/Atom, CSS, Logos, Contacts, Liens sociaux
   │      ├── Recherche Web : Tavily / Serper / Brave ou fallback gratuit DuckDuckGo HTML (presse, annuaires, réseaux)
   │      └── Open Data gratuites (sans clé) : API Recherche d'entreprises (SIRENE), OpenStreetMap Nominatim, Wikipedia FR
   │
   ├── 2. Identité visuelle (branding.py)
   │      ├── Validation logo + extraction palette CSS / Pillow (couleurs dominantes)
   │      ├── Vérification du contraste WCAG 2.1
   │      └── Fallback sectoriel explicitement taggé `generated`
   │
   ├── 3. Compréhension & Structuration (synthesizer.py)
   │      ├── LLM multi-fournisseurs (OpenAI / Anthropic / Gemini / Ollama) + fallback heuristique hors-ligne
   │      ├── Architecture des rubriques + mapping suggéré GoodBarber (`home`, `cms_articles`, `cms_events`, `cms_map`, `social_links`, etc.)
   │      └── Distinction stricte `collected` (URL source obligatoire) vs `generated`
   │
   └── 4. Validation humaine explicitée + Exports
          ├── `output/blueprint.json` (contrat JSON prêt à être adapté/lu par le binôme GoodBarber MCP/API)
          └── `output/SYNTHESE_RUN.md` (sources, ratio Collecté/Généré, interventions humaines, temps & coût estimé)
```

---

## 3. Installation & Configuration

Prérequis : **Python 3.11+** (testé avec Python 3.14).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

* Le pipeline fonctionne **immédiatement sans aucune clé API** (mode `LLM_PROVIDER=none` + Open Data gratuites + DuckDuckGo).
* Pour activer l'enrichissement LLM et le calcul précis de tokens/coût, renseignez `LLM_PROVIDER` (`openai`, `anthropic`, `gemini` ou `ollama`) et la clé correspondante dans `.env`.
* Pour renforcer la découverte web, renseignez `TAVILY_API_KEY`, `SERPER_API_KEY` ou `BRAVE_SEARCH_API_KEY`.

---

## 4. Utilisation

### A. En ligne de commande (CLI)

Avec un cas de démo intégré :
```bash
.venv/bin/python -m src.cli --preset ville_de_corte --review
```

Avec n'importe quelle entité libre (nom seul, URL ou combinaison) :
```bash
.venv/bin/python -m src.cli \
  --name "Brasserie Pietra" \
  --url "https://www.brasseriepietra.com" \
  --out output/pietra_blueprint.json \
  --report output/pietra_synthese.md
```

### B. Via l'API HTTP & l'Interface Web de Revue Humaine

```bash
.venv/bin/uvicorn src.api:app --reload --port 8000
```

* **Interface Web de revue (Collecté vs Généré) :** `http://localhost:8000/`
* **Endpoint de génération :** `POST http://localhost:8000/api/generate`
* **JSON Schema du contrat `AppBlueprint` (pour le binôme GoodBarber) :** `GET http://localhost:8000/api/schema`
* **Presets & Personas :** `GET http://localhost:8000/api/presets`

---

## 5. Adaptation facile pour le binôme GoodBarber (MCP / API)

Tout le contrat de sortie est centralisé dans [`src/models/blueprint.py`](src/models/blueprint.py) (`AppBlueprint`). Chaque rubrique expose déjà un `goodbarber_suggested_type` (`home`, `cms_about`, `cms_articles`, `cms_events`, `cms_map`, `social_links`, `contact`) et chaque item embarque son objet `provenance` (`origin: "collected" | "generated" | "hybrid"` + `source_urls`). Il suffit d'ajouter un petit adaptateur de mapping si le binôme 2 choisit une structure particulière pour ses appels MCP/API.

---

## 6. Tests

```bash
.venv/bin/pytest -v
```
