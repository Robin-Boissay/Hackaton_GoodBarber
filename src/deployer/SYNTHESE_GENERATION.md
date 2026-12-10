# Synthèse de Génération — Corte Tourisme & Patrimoine

*Généré automatiquement le 10/12/2026 à 10:46 | ID Exécution : `run_20261210_corte_test`*

## 1. Résultat du Déploiement GoodBarber

- **Statut :** `COMPLETED`
- **Identifiant Application (`app_id`) :** `gb_demo_app_42`
- **Nombre de contenus injectés via MCP :** 4 élément(s)
- **Étapes MCP exécutées :** `myapp_propose`, `myapp_create`, `myapp_change_palette`, `myapp_get_preview`

### Détail des contenus créés dans l'application

| Type | Titre / Détail | Provenance |
| :--- | :--- | :--- |
| `article` | Ouverture de la saison culturelle à la Citadelle | Collecté (Source web/API) |
| `event` | Marché de Noël des Artisans du Centre Corse | Collecté (Source web/API) |
| `map` | Citadelle de Corte & Musée de la Corse | Collecté (Source web/API) |
| `photo_batch` | Lot de 1 photo(s) | Collecté (Source web/API) |

## 2. Traçabilité : Collecté vs Généré par IA

| Catégorie de donnée | Nombre d'éléments | Part (%) |
| :--- | :---: | :---: |
| **Données collectées (sources externes)** | 4 | 80.0 % |
| **Contenus générés / harmonisés (IA)** | 1 | 20.0 % |
| **Total des blocs tracés** | **5** | **100 %** |

### Sources exploitées

- `OpenStreetMap / Nominatim`
- `https://www.corte-tourisme.com/actus/saison-citadelle`
- `https://www.corte-tourisme.com/agenda/marche-noel`

## 3. Performance, Temps et Coût de Génération

| Étape du pipeline | Durée (secondes) |
| :--- | :---: |
| 1. Collecte & extraction multi-sources | 0.0 s |
| 2. Synthèse sémantique & structuration LLM | 0.0 s |
| 3. Déploiement & injection MCP GoodBarber | 0.0 s |
| **Temps total automatisé (hors validation humaine)** | **0.0 s** |

- **Modèle IA utilisé :** `Non renseigné (mode mock)`
- **Consommation de tokens :** 0 tokens (entrée) + 0 tokens (sortie)
- **Coût estimé par application générée :** **$0.0000 USD** (soit < 0,01 €)

## 4. Limites identifiées et Pistes d'approfondissement

- **Validation humaine (Human-in-the-Loop) :** Une relecture rapide avant exécution MCP permet de valider la palette HEX extraite et de filtrer d'éventuelles rubriques hors sujet.
- **Qualité des médias tiers :** Certaines URLs d'images extraites peuvent être protégées contre le hotlinking ; un stockage intermédiaire sur CDN ou conversion Base64 garantit l'affichage mobile.
- **Évolutions envisagées :** Synchronisation récurrente via flux RSS/JSON automatisés pour maintenir l'application à jour après sa création initiale.