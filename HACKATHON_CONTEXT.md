# Contexte du Hackathon — Coding Challenge 2026 ("10 anni") × Défi GoodBarber

> Ce document est le fichier de contexte principal pour l'agent IA qui collabore avec l'équipe sur le **défi GoodBarber** lors du **Hackathon Coding Challenge 2026** à l'Université de Corse (Corte).

---

## 1. Informations générales sur l'événement

* **Événement :** Hackathon Coding Challenge — *10 anni* (10e édition)
* **Dates :** Du mercredi **9 décembre 2026** au vendredi **11 décembre 2026**
* **Lieu :** Université de Corse Pasquale Paoli — Campus Grimaldi, Corte (Corti)
* **Organisateurs :** Faculté des Sciences et Techniques (Département Informatique) & Fundazione di l'Università di Corsica
* **Contact organisation :** Antea Gallet — `gallet@univ-corse.fr` / `04 20 20 21 55`
* **Partenaires 2026 :** GoodBarber, EDF, Corsica Ferries, Corse-Matin, Petra Patrimonia
* **Format :** Sprint de développement en équipe (~36 heures sur 3 jours), mentorat par les entreprises partenaires et les enseignants, puis soutenance/démo devant le jury le vendredi 11 décembre.
* **Événement associé :** Conférence *Impresa Corse-Matin* — *« Comment l'IA transforme les entreprises et comment s'y préparer »* (jeudi 10 décembre 2026, Campus Grimaldi).

---

## 2. Le Défi — GoodBarber (Énoncé officiel)

### Titre
**Créer une application GoodBarber clés en main, à partir d'une présence en ligne.**

### Énoncé exact
> Concevoir et développer un système réutilisable qui prend en entrée un nom, une description, un lien ou un ensemble de références. Il devra identifier et exploiter les sources accessibles et pertinentes : site web, réseaux sociaux, annuaires, articles, données ouvertes ou autres.
>
> À partir de cela, le système devra comprendre l'activité et ses publics, trouver ou proposer une identité visuelle, organiser les rubriques, sélectionner ou enrichir les contenus et créer effectivement l'application dans GoodBarber.

### Décomposition fonctionnelle attendue (Pipeline bout-en-bout)
1. **Entrée flexible & réutilisable :**
   * Accepter un nom d'organisation/entreprise/projet, une courte description, une URL et/ou un ensemble de références hétérogènes.
2. **Collecte & découverte multi-sources (OSINT / Scraping / APIs publiques) :**
   * Identifier automatiquement et exploiter les sources accessibles pertinentes : site web officiel (pages, sitemap, RSS/Atom, JSON-LD / Schema.org, OpenGraph), réseaux sociaux accessibles, annuaires / fiches publiques, articles de presse, données ouvertes (Open Data, APIs publiques type Sirene/OSM/Wikipedia, etc.).
3. **Compréhension métier & publics :**
   * Analyser et structurer les informations collectées (secteur, offre/produits/services, localisation, horaires/contacts, événements, publics cibles, ton éditorial).
4. **Identité visuelle :**
   * Extraire les éléments existants (logo, favicon, palette de couleurs CSS/images, typographies, visuels clés) et/ou générer/proposer une identité visuelle cohérente si la présence en ligne est partielle.
5. **Architecture de l'application (Rubriques) :**
   * Déduire une arborescence pertinente adaptée à l'activité et aux publics (ex. Accueil, À propos, Actualités/Blog, Catalogue/Services, Événements/Agenda, Carte/Contact, Réseaux sociaux, etc.).
6. **Sélection & enrichissement des contenus :**
   * Filtrer, structurer, reformater ou enrichir les textes, médias et flux récupérés pour qu'ils soient exploitables dans une application mobile/PWA.
7. **Création effective dans GoodBarber :**
   * Ne pas s'arrêter à une simple maquette ou spécification JSON théorique : le système doit **créer/peupler concrètement l'application dans GoodBarber** (via les APIs, connecteurs/flux, MCP ou mécanismes d'automatisation fournis/disponibles).

---

## 3. Écosystème technique GoodBarber (Références publiques)

D'après la documentation officielle et les dépôts GitHub publics de **GoodBarber** (`https://github.com/goodbarber`) :

### A. APIs & Connecteurs de contenu
* **Public REST APIs (Content & eCommerce) / Builder API :**
  * Permettent d'interagir programmatiquement avec les données et la configuration des apps (gestion de contenus, utilisateurs, produits/catégories/commandes, notifications push, structure/sections selon les permissions de l'API utilisée).
* **Custom Feeds JSON (Content API / Item Types) :**
  * Possibilité d'exposer des flux JSON conformes aux spécifications GoodBarber (articles, vidéos, événements, photos, cartes/POI, etc.) et de les connecter à des rubriques via connecteur Custom URL (`https://github.com/goodbarber/contentapi_custom_feeds_example`).
* **Custom Code & App API (`https://github.com/goodbarber/appapi_demo`) :**
  * Injection HTML/CSS/JS dans des **Custom Code Sections**, **Custom Code Widgets** (accueil) et **Custom Code Navigation**.
  * App API interne pour dialoguer avec le moteur natif : session utilisateur (`appapi_user_example`), stockage (`appapi_storage_example`), requêtes (`appapi_request_example`), liens internes (`appapi_link_example`).

### B. Écosystème IA & MCP GoodBarber
* **Serveur MCP hébergé GoodBarber :**
  * Endpoint : `https://mcp.goodbarber.dev/v2/mcp` (ou multi-app : `https://mcp.goodbarber.dev/{app_id}/mcp`) via HTTP/SSE + OAuth.
  * Expose ~150 outils MCP répartis par type d'app (Content/CMS ~61 outils : articles, blocs texte/photo/embed, événements/agendas ; Shop ~58 outils ; Community/Membership ~30 outils ; Push notifications ; Diagnostics).
* **Open-Source Skills :** `https://github.com/goodbarber/goodbarber-skills` (44 workflows structurés suivant la boucle *discover → act → verify*).
* **No-code / Automatisations :** Connecteurs Make / Zapier disponibles.

> **Point de vérification critique avec les mentors GoodBarber :** Confirmer dès le départ quels endpoints/tokens sont ouverts pour le hackathon (création d'une nouvelle app via Builder/Partner API vs configuration/peuplement d'une app sandbox pré-créée via Public API / MCP / flux JSON / export-import).

---

## 4. Paramètres locaux du projet (À compléter par l'équipe)

* **Accès GoodBarber fournis pour le défi :** *(compte sandbox, `app_id`, clé API / token OAuth, doc Builder API interne distribuée sur place)*
* **Stack technique choisie :** *(ex. Python / TypeScript, FastAPI / Next.js, LLM utilisé, libs de scraping/extraction)*
* **Heure exacte de rendu / soutenance (vendredi 11/12/2026) :** *(à compléter)*
* **Cas de démo prévus pour le jury :** *(ex. 2 ou 3 entités réelles très différentes : un commerce/restaurant local, une association/événement, un média ou service public, pour prouver la réutilisabilité)*

---

## 5. Lignes directrices pour l'agent IA

1. **Preuve de réutilisabilité :** Éviter tout hardcoding lié à un seul exemple ; concevoir un pipeline générique piloté par schéma capable de s'adapter à différents types d'activités (commerce, contenu/média, événementiel, institution, service).
2. **Robustesse de la collecte web :** Toujours gérer proprement les échecs de scraping (sites JS, anti-bot, liens cassés, données partielles) avec des fallbacks propres (recherche web, métadonnées OpenGraph/JSON-LD, flux RSS, génération assistée transparente).
3. **Création réelle prioritaire :** Sécuriser très tôt le maillon "écriture réelle dans GoodBarber" (POC validé sur une rubrique + un contenu + un réglage visuel) avant d'enrichir l'intelligence d'analyse.
4. **Sécurité :** Ne jamais committer de clés API, tokens OAuth ou identifiants GoodBarber/LLM dans Git (utiliser `.env` ignoré par `.gitignore`).
5. **Orientation démo :** Préparer un mode reproductible et rapide à démontrer en direct (ex. logs clairs des sources découvertes, justification des rubriques/couleurs choisies, puis affichage immédiat de l'app créée dans GoodBarber).
