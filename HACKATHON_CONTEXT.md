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

## 2. Le Défi — GoodBarber (Énoncé officiel complet)

### Titre
**Créer une application GoodBarber clés en main, à partir d'une présence en ligne.**

### Énoncé complet
> Une entreprise, une collectivité, une association ou une personnalité publique dispose souvent d'informations dispersées sur plusieurs supports. Nous proposons de transformer cette présence en ligne en une application GoodBarber clés en main, afin de faciliter sa création et de proposer des usages mobiles adaptés à son activité.
>
> Concevez un système réutilisable qui prend en entrée un nom, une description, un lien ou un ensemble de références. Il devra identifier et exploiter les sources accessibles pertinentes : sites web, réseaux sociaux, annuaires, articles, données ouvertes ou autres références. La créativité dans la recherche et le croisement des sources fait partie du défi.
>
> Le système devra comprendre l'activité et ses publics, trouver ou proposer une identité visuelle, organiser les rubriques, sélectionner ou enrichir les contenus et créer effectivement l'application dans GoodBarber. Le résultat devra être configuré et consultable en prévisualisation, avec une navigation cohérente et une intervention humaine limitée et explicitée. Les informations collectées et les contenus générés devront être distingués.
>
> Les équipes choisiront librement leurs méthodes et outils : MCP, API publiques GoodBarber, agent IA pilotant le backoffice ou combinaison de ces approches. Les accès et la documentation GoodBarber seront mis à disposition. L'objectif est un prototype fonctionnel démontrant la création de bout en bout.

### Mots clés officiels
* Intelligence artificielle et agents
* Collecte et exploitation de données issues de plusieurs sources
* Automatisation et intégration GoodBarber
* Applications mobiles et personnalisation

### Rendus attendus (Livrables obligatoires)
1. **Prototype réutilisable & démonstration de bout en bout :** depuis les informations d'entrée jusqu'à l'application créée, en présentant clairement les **étapes automatiques** et les **interventions humaines**.
2. **Application réellement créée dans GoodBarber :** accessible dans le **backoffice** et en **prévisualisation**, avec une identité visuelle, une navigation cohérente, des contenus et des fonctionnalités adaptés au cas choisi.
3. **Code source & documentation de reprise :** installation, configuration, architecture et choix techniques.
4. **Courte synthèse projet :** sources utilisées, résultats, limites, approfondissements réalisés ou envisagés, avec une **estimation du temps et du coût de génération**.

### Exigences techniques clés déduites de l'énoncé
1. **Entrée flexible & multi-profils :** Supporter aussi bien une entreprise, une collectivité, une association ou une personnalité publique à partir d'un nom, d'une description, d'une URL ou d'un ensemble de références.
2. **Collecte créative & croisement multi-sources :** Sites web, réseaux sociaux accessibles, annuaires, articles de presse, données ouvertes (Open Data, APIs publiques, Schema.org, OpenGraph, RSS/Atom, sitemaps).
3. **Traçabilité stricte (Collecté vs Généré) :** Le modèle de données et les sorties doivent **distinguer explicitement** les informations factuelles collectées (avec leur source/URL) des contenus générés ou enrichis par l'IA.
4. **Human-in-the-loop explicite et minimal :** Limiter les interventions humaines au strict nécessaire et les tracer/expliquer clairement dans le workflow et la démo.
5. **Métrologie temps & coût :** Instrumenter le pipeline dès le départ (durée par étape, appels API/LLM, tokens consommés et coût estimé par application générée) pour produire automatiquement les données de la synthèse finale.
6. **Création réelle et prévisualisable dans GoodBarber :** Combiner librement MCP, API publiques GoodBarber et/ou agent IA pilotant le backoffice pour aboutir à une app réellement configurée, navigable et prévisualisable.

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

1. **Preuve de réutilisabilité :** Éviter tout hardcoding lié à un seul exemple ; concevoir un pipeline générique piloté par schéma capable de s'adapter à une entreprise, une collectivité, une association ou une personnalité publique.
2. **Robustesse et créativité de la collecte :** Croiser plusieurs sources (web, réseaux sociaux, annuaires, articles, données ouvertes) et gérer proprement les échecs de scraping (sites JS, anti-bot, liens cassés, données partielles) avec des fallbacks propres.
3. **Distinction Collecté vs Généré :** Toujours marquer la provenance des données (`collected` + URL source vs `generated`/`enriched` par IA) dans les structures intermédiaires et les rendus.
4. **Création réelle et prévisualisable prioritaire :** Sécuriser très tôt le maillon "écriture réelle dans GoodBarber" (MCP, APIs publiques et/ou automatisation backoffice) et vérifier que l'app est navigable et consultable en prévisualisation.
5. **Métrologie temps, coût et interventions humaines :** Tracer la durée de chaque étape, les tokens/coûts LLM et expliciter les points d'intervention humaine (ex. validation de l'identité visuelle ou saisie des accès) pour alimenter directement la synthèse finale.
6. **Sécurité :** Ne jamais committer de clés API, tokens OAuth ou identifiants GoodBarber/LLM dans Git (utiliser `.env` ignoré par `.gitignore`).
7. **Orientation démo & reprise :** Maintenir une documentation claire (installation, config, architecture) et un scénario de démo reproductible de bout en bout.
