# Rapport de nuit — branche nuit-11-12

**Bilan de la deuxième partie (07:46)** : A, B, C et D faits, vérifiés et commités sur `nuit-11-12`
(rien poussé). 109 tests verts sans réseau. 8 / 8 reconstructions utilisées. App GoodBarber installée :
**A Muvrella**. Fusion locale de `origin/dev` (travail d'AyScorp sur l'e-commerce et le contrôle d'images).
Pour la démo devant le jury : les 3 cartes « App prête » de l'accueil ouvrent les exemples de `demo/`
immédiatement, même sans réseau ; « Recréer l'app en direct » reste disponible.

**Questions pour Yann (deuxième partie)**
1. Pages du site sans date : elles prennent la date de la collecte et passent en tête des actualités.
   Leur donner une date plus ancienne serait inventer une date : à trancher.
2. Règles de pertinence dès l'export (et non plus seulement dans le constructeur) : plus cohérent, mais
   change 3 tests du contrat de l'équipe (« Nous trouver » dans les lieux) → à décider avec l'équipe.
3. Cartes vides dans l'aperçu GoodBarber (sa CSP bloque Google Maps) : garder le bloc carte d'accueil ?
4. Les exemples `demo/` sont figés à la nuit du 11/12 ; pour en refaire un :
   `python -m src.demo export <analyse> demo-<nom>` après une création réussie.

**En bref (première partie)** : les 5 tâches sont faites, testées et commitées (rien n'est poussé). 90 tests verts, sans
réseau et indépendants du `.env`. 5 reconstructions réelles sur 6 ; l'app de démo 4661763 contient
Corsica Ferries construite avec le constructeur par défaut (`current_app.txt` = `corsica-ferries-nuit-r1`).

Compteur de reconstructions réelles de l'app 4661763 : 5 / 6

## 1. Fenêtre téléphone — FAIT
- Commit 9501f57 (avant minuit). Vérifié : 56 tests verts ; captures `nuit-captures/n1-*.png`
  (popup 440×960, accueil, rubrique, refus de fenêtre).

## 2. ai_app_builder — FAIT (commits 2cbe9f5, 42cd9e9, c13e614)
- **Réseaux sociaux** : l'export perdait tous les réseaux (YouTube, TikTok, X, LinkedIn…).
  `identity.social_links` ajouté (champ optionnel du contrat strict, absent si vide → JSON existants
  inchangés). Ancienne chaîne : TikTok/Threads/WhatsApp en liens sociaux, YouTube/LinkedIn en tuiles.
- **Titres** (`deployer/titles.py`) : suffixes/préfixes de marque retirés, titres en CAPITALES remis
  en casse normale (noms propres repris du résumé), sélecteurs d'emoji orphelins retirés, mentions
  légales / confidentialité / cookies écartées, doublons écartés. `TIDY_TITLES=0` pour désactiver.
- **Cases grises** : cause principale = le template d'app « contenu » imposait `places → Visual`
  (grande image vide) et des gabarits visuels même sans images. Ses valeurs sont maintenant des
  préférences que les règles du builder peuvent écarter (design_overrides reste prioritaire).
  En plus, `deployer/illustrate.py` donne une photo inutilisée du client aux articles sans photo
  quand d'autres en ont (jamais le logo). `ILLUSTRATE=0` pour désactiver.
- **Trouvés en regardant les captures** : texte foncé illisible sur le diaporama d'accueil (→ textes
  blancs sur les gabarits à texte sur photo) ; onglet « plus » libellé `GBPANELAPP_12` (→ « Plus »).
- Vérifié : tests (67 verts) + reconstruction n°1 via `POST /api/runs/corsica-ferries-nuit-r1/deploy`
  (copie de la dernière analyse Corsica Ferries). Captures `nuit-captures/n2-*.png`.
- Reste : la carte (MapView / Split Enriched) est vide sur les captures sans navigateur visible
  (tuiles non chargées en headless ?) — à vérifier à l'œil dans l'aperçu réel.
- Note : `output/` est un lien vers le dossier voisin ; la reconstruction y a créé
  `output/runs/corsica-ferries-nuit-r1` et mis à jour `current_app.txt` (= app réellement installée).

## 3. Tests — FAIT (commits 142c8e6, 2b365d5)
- `tests/conftest.py` : chaque test tourne avec `LLM_PROVIDER=none` et des clés d'API vides →
  `test_goodbarber_export.py` (qui appelait Gemini dès que le `.env` avait une clé) ne dépend plus
  du `.env`. Vérifié : `pytest -q` **sans** `LLM_PROVIDER` → vert, en ~1 s de moins.
- `tests/test_deploy.py` (7 tests) : chaîne `_deploy` (builder, legacy, échec), routes deploy /
  preview / preview/pages, `build_from_run.py` (data URI, rapports), `preview_shots.py` dans Chromium.
  Tous les fichiers écrits vont dans un dossier temporaire (`RUNS` et `current_app.txt` redirigés).
- Aussi : `tests/test_titles.py`, `tests/test_illustrate.py`, `tests/test_builder_rules.py`, 2 tests
  réseaux sociaux. Total : 74 tests verts.

## 4. README — FAIT (commit 3626052)
- Section « 0. Démarrage rapide » : prérequis (Node.js pour `npx mcp-remote`, Chromium), `.env`
  (`MCP_SERVER_URL` = app écrasée à chaque envoi, `GEMINI_API_KEY`, `DEPLOYER`, `PUBLIC_BASE_URL`),
  lancement, parcours dans l'interface (noms de boutons vérifiés), réglages du constructeur, tests.
  `.env.example` complété (MCP_SERVER_URL, DEPLOYER, TIDY_TITLES, ILLUSTRATE, AI_LABEL, HEADER_USE_LOGO).

## 5. Relecture de l'interface et vitesse — FAIT (commits 42a96b1, e94ab19, bff3a66, 671f439, b89cb69)
- **Téléphone** : en-tête sur une ligne, plus de défilement horizontal (22 px de trop) — vérifié à
  390 et 320 px (`nuit-captures/n5-mobile-apres.png`).
- **Analyse sans site** (essai fictif, serveur hors IA) : la palette proposée était affichée « 5 couleurs
  extraites » (l'enrichissement relisait les couleurs du monogramme généré) et 3 textes IA étaient
  listés sous « Ce que nous avons repris ». Corrigé : « Palette thème », « Aucun contenu trouvé en
  ligne » + « 3 textes de départ rédigés par l'IA ». Étiquette IA rendue lisible (2:1 → 5,6:1).
- **Messages d'erreur** : échec de création de l'app → cause lisible (données incomplètes, Node absent,
  connexion GoodBarber refusée, serveur injoignable, IA saturée) au lieu de « voir deploy_mcp.log » ;
  échec d'analyse → message clair affiché 8 s (au lieu de 2,6 s).
- **Vitesse** : 40 % du temps = lectures `myapp_get_app` ; gains sûrs faits : contenus par 4 en
  parallèle (étape ≈ 50 → 28 s), 5 appels refusés supprimés (marges). Envoi total ≈ 180-190 s
  (les étapes de style restent séquentielles : modifier la même app en parallèle me semble risqué).
- Reconstructions : n°2 A Muvrella (`output/runs/a-muvrella-nuit-r2`), n°3 Università di Corsica
  (`output/runs/universita-nuit-r3`, app installée actuellement). Captures `nuit-captures/n5-r*`.

## Après les 5 tâches (même esprit : relecture, cohérence)
- **Titres dès l'export** (8d7923e) : la page de résultat et le JSON montrent les titres de l'app.
- **/revue** (6329f8d) : champs qui débordaient sur téléphone ; 404 si `SYNTHESE_RUN.md` manquait.
- **Chaîne legacy vérifiée** (reconstruction n°4, `DEPLOYER=legacy`, 162 s) : bloc réseaux avec
  Instagram, Facebook, X, **TikTok** ; tuiles « Chaîne YouTube » et « LinkedIn »
  (`nuit-captures/n2-legacy-reseaux-tiktok-youtube.png`). Défaut préexistant non corrigé (legacy) :
  icônes noires sur fond ardoise dans ce bloc, police « Market Pro » refusée.
- **Cartes vides dans l'aperçu** : ce n'est pas la capture. La page d'aperçu GoodBarber bloque le
  script Google Maps par sa propre politique de sécurité (CSP, erreur visible dans la console).
  Rien à faire de notre côté sans contourner leur CSP (exclu).

- **Défaut legacy observé** : après la reconstruction legacy, cartes d'accueil ardoise (#4B5563) avec
  titres bleu nuit (#262C6C) = illisible. La chaîne legacy ne règle pas `main.color_3/4` de la palette
  globale et hérite de ceux laissés par les envois précédents. Non corrigé (deviner la sémantique des
  emplacements coûterait des reconstructions) → voir questions.
- **App de démo remise au propre** (reconstruction n°5, constructeur par défaut, Corsica Ferries,
  230 s, 0 refus) : `current_app.txt` = `corsica-ferries-nuit-r1` (copie de ta dernière analyse
  Corsica Ferries). Captures `nuit-captures/n7-app-installee-*.png`.

## Vitesse : ce qui reste
Sur un envoi de ≈ 190 s, les 76 lectures d'options et 40 modifications sont des appels séquentiels
d'≈ 0,8-1 s ; seules 2 lectures étaient redondantes. Pour gagner encore ≈ 40 s, il faudrait styler
les rubriques / blocs d'accueil en parallèle (cibles différentes de la même app). Pas fait : risque
de conflits côté GoodBarber la veille de la démo.

## Questions pour Yann
1. **Cartes vides dans l'aperçu** (CSP de l'aperçu GoodBarber qui bloque Google Maps) : on garde le
   bloc d'accueil « carte » (vide en démo, correct dans la vraie app) ou on passe les lieux en liste
   (adresse visible en démo) ? Une ligne à changer : `prefs = ["MapView", *prefs]` dans `step_home`.
2. **Chaîne legacy** : corriger ses couleurs de cartes (régler `main.color_3/4` de la palette globale) ?
   Il faudrait 1-2 reconstructions pour vérifier la signification de ces emplacements.
3. **Réglages par défaut** : `CONTENT_CONCURRENCY=4`, `TIDY_TITLES=1`, `ILLUSTRATE=1` (photo du client
   donnée aux articles sans photo, ce qui fait qu'une même photo peut revenir). Ça te va pour la démo ?
4. Les dossiers `output/runs/*-nuit-r*` (copies d'analyses pour les essais) sont dans le dossier
   `output` partagé : à garder ou supprimer, à toi de voir (je n'ai rien supprimé).

## Comment vérifier rapidement
```bash
.venv/bin/python -m pytest -q                       # 90 tests, ~6 s, sans réseau
git log --oneline 9501f57..nuit-11-12               # les commits de la nuit
.venv/bin/uvicorn src.api:app --port 8000           # puis ouvrir l'analyse corsica-ferries-nuit-r1
```
Captures : `nuit-captures/` (n1 fenêtre téléphone, n2 constructeur, n5 interface, n7 app installée).

---
# Deuxième partie de nuit

Compteur de reconstructions réelles (nouveau budget) : **8 / 8** (budget épuisé). Branches des collègues : `git fetch`
au début de chaque tâche, aucune n'avait de commit absent de nuit-11-12 à 01:21.

## A. Interface premium — FAIT (01:21 → 01:32 ; commits 608aa48, 1fdb6a1, 3c4fc4c, c69a90b, + A5)
Skill frontend-design chargé à ta demande ; charte goodbarber.com gardée (Plus Jakarta Sans, corail
`#FE6C75`, bleu nuit `#1C2A39`), un seul fichier, aucune dépendance. Chaque lot est un bloc CSS
commenté en fin de feuille (facile à retirer).
- **Plan de design** : accueil calme (une seule entrée animée), l'élément fort = le téléphone de la
  page de résultat ; mouvements seulement en réponse à une action (onglets, création, fin de création).
  J'ai retiré de mon premier jet ce qui faisait « page générée » : fondu sur chaque élément, flèche sur
  chaque carte, bandeau de promesses, majuscules espacées.
- **A1** focus clavier visibles, sélection, barres de défilement, retours au survol/clic, favicon,
  `prefers-reduced-motion` respecté.
- **A2** accueil : étapes « Analyse / Création / Test », libellés en casse normale, étiquettes
  d'exemple lisibles (5,6:1 au lieu de 2,7:1).
- **A3** résultat : captures dans un cadre de téléphone ; pendant la création, barre de progression
  tirée des étapes réelles du journal + téléphone squelette ; fondu au changement de rubrique.
- **A4** parcours d'analyse : étape active lisible, étapes sur une ligne en téléphone, formulaire sans
  émoticônes, téléphone vide dans le même cadre.
- **Historique** : « Dans l'app » / « App créée » au lieu de « Enrichi » partout.
- **A5** fin de création : coche animée + message « Votre app GoodBarber est prête. ».
- Vérifié à chaque lot : parcours complet (analyse existante, 5 onglets de rubrique, fenêtre téléphone
  440×960 avec boutons de rubrique, historique) en 1280 et 390 px, 0 erreur de page, aucun débordement.
  Captures `nuit-captures/n3-ui-avant-*` / `n3-ui-a1…a5-*`.
- Note : le nombre de boutons de rubrique de la fenêtre téléphone apparaît selon le délai de réponse de
  GoodBarber (5 à 1280 ou 390 selon le passage) : délai réseau, pas une régression.

## B. Pertinence des apps générées — diagnostic (01:33, avant de coder)
Aucune branche de collègue sur le sujet (fetch à 01:32). Pas d'analyse « La trattoria » dans
`output/runs` : diagnostic sur Corsica Ferries, A Muvrella, Università di Corsica (captures de la
première partie de nuit + JSON envoyés).

**Photos**
- *Photo au hasard* : `illustrate.py` (ajouté cette nuit) donne à 6 articles sur 10 de A Muvrella une
  photo « inutilisée » sans lien : le badge **Lonely Planet** (pictogramme) illustre « Randonnées en
  Corse en automne » et « Tarifs » ; Università : « Contacts », « Présentation » illustrés par des
  photos de bâtiments prises au hasard.
- *Même photo répétée* : A Muvrella, 2 images reprises 3 fois ; Corsica, `resa.jpg` (Boutique +
  Check-in) et `Slider_ME_Bastia` (Bienvenue + page d'accueil).
- *Doublons entre rubriques* : la galerie reprend les images des articles (A Muvrella : les 5 ;
  Corsica : 2 vignettes YouTube « Yellow friday », « Top départ » ; Università : 4).
- *Vignettes YouTube dans la galerie* (Corsica « Carte Main Street ») : ce ne sont pas des photos.

**Pages**
- *Pages de navigation devenues actualités* : Corsica « Réservez votre ferry Corse » (= page
  d'accueil), « Boutique », « Check-in carte d'embarquement », « Billets… tarifs » ; Università
  « Contacts », « Présentation & données clés », « Università di Corsica Pasquale Paoli » (accueil) ;
  A Muvrella « Guide Corse » (présentation), « Randonnées Corse » (page liste).
- *Rubrique creuse* : Corsica et Università ont un onglet lieux (« Escales », « Campus ») avec un seul
  élément « Nous trouver » (l'adresse, déjà dans « À propos »).
- Ordre : correct (articles par date, bienvenue IA en tête).

**Plan de correction (déterministe, à la source)** : 1) écarter des actualités la page d'accueil et les
pages de navigation (contact, présentation, boutique, réservation, check-in, compte…) ; 2) `illustrate`
ne donne une photo que si elle est *plausiblement liée* (mots significatifs communs avec le titre ou le
résumé), jamais deux fois la même, jamais une vignette vidéo, sinon **pas d'image** (gabarit sans
grande image) ; 3) galerie sans les images déjà en actualité ni vignettes YouTube ; 4) rubrique lieux à
un seul élément générique (« Nous trouver ») supprimée — l'adresse reste dans « À propos ».

**B — fait (commit « Pertinence B1 »)** : `deployer/relevance.py` (pages de navigation, images répétées,
rubrique lieux creuse, doublons de galerie), `illustrate.py` (photo liée seulement, sinon aucune),
collecte RSS/Atom (photo propre à chaque publication : A Muvrella passe de 0 à 5 articles sur 8 avec
leur vraie photo). Simulation sur les 3 clients : Corsica −3 pages de navigation, onglet « Escales »
creux supprimé ; Università −3 pages, onglet « Campus » supprimé ; A Muvrella −2 pages. 96 tests verts.

**Reprise à 03:41 (après la limite d'utilisation)**
- **Fusion de `origin/dev`** (commit d'AyScorp à 01:40 : collecte e-commerce, template ecommerce,
  `image_qa.py` = contrôle de la taille réelle des images). Conflits réglés en gardant les deux apports
  (détail dans le message du commit 46ca3e9) ; texte clair sur photo = version du collègue (plus
  complète que la mienne) ; prétraitement : titres → pertinence → illustration → contrôle d'images.
- **Vérifié par reconstruction** (compteur : 3 / 8) :
  - n°1 et n°3 A Muvrella (nouvelle analyse `a-muvrella-randonnees-1211-034142`) : avant, 6 articles
    sur 10 illustrés au hasard (badge Lonely Planet sur « Tarifs »…) ; après, chaque article de blog a
    **sa** photo (mouflons, Bavella…), sinon pas d'image ; pages « Guide » et « Randonnées » écartées ;
    bienvenue illustrée par une photo du guide au lieu du badge. Captures `b-muvrella-avant|apres-*`.
  - n°2 Corsica Ferries : pages Boutique / Check-in / accueil écartées, onglet « Escales » (un seul
    « Nous trouver ») supprimé : 4 onglets. Captures `b-corsica-avant|apres-*`.
- Corrections trouvées sur ces captures : variante HD Jimdo (photos de 400 px écartées par le contrôle
  d'images du collègue), titres de galerie hérités d'un menu vidés, « Nous trouver » retiré à côté de
  vrais lieux, espace insécable avant « ! ? : ; », badge PNG du texte de bienvenue remplacé.
- Gemini en complément : non ajouté. Le vérificateur Gemini existant de la collecte
  (`planner/verifier.py`) juge déjà la pertinence des éléments ; les règles déterministes suffisaient
  pour les défauts constatés.
- Reste connu : les pages du site sans date reçoivent la date de la collecte et passent donc en tête des
  actualités (« Tarifs » chez A Muvrella).


## C. Contrôle qualité affiché — FAIT (04:00, commit 46d42f0)
- `src/quality.py` : 7 vérifications calculées **sans réseau** depuis `deployment_report.json` —
  rubriques remplies et dans le menu, contenus publiés, photos sans case grise (gabarit visuel + contenu
  sans photo = alerte), images floues écartées, contraste, titres propres, restes de l'ancienne app au
  menu. Libellés pour un client ; une vérification impossible (ancien rapport) n'est pas affichée.
- Le constructeur note désormais la photo de chaque contenu, le gabarit de chaque rubrique et les pages
  étrangères restées au menu. `GET /api/runs/{id}/deploy` renvoie `quality`.
- Affichage sobre sous les actions (✓ vert / ! ambre, « Tout est en ordre »). Vérifié 1280 / 390 px ;
  reconstructions n°4-6 (Università, A Muvrella, Corsica) : tout au vert. Captures `c-controle-qualite*`.

## D. Mode démo fiable — FAIT (04:16, commit 5fed69f)
- `demo/` (3,5 Mo, versionné) : 3 exemples prêts (Corsica Ferries, A Muvrella, Università di Corsica),
  construits par les reconstructions n°4-6 : données, captures par rubrique (JPEG 600 px), rapport
  (contrôle qualité), photos locales réduites. Liens d'aperçu à jeton retirés ; vérifié : aucun chemin
  local, aucune clé, seules les adresses publiques des entreprises.
- Au démarrage, les exemples absents sont recopiés dans `output/runs` (jamais écrasés). Accueil : cartes
  « App prête » qui ouvrent le résultat tout de suite ; page « Exemple d'app GoodBarber » avec captures,
  contrôle qualité et « Recréer l'app en direct » (confirmation). « Ville de Corte » remplacée par
  « Università di Corsica » dans les exemples.
- **Vérifié réseau coupé** (`MCP_SERVER_URL` invalide, sans clé IA) : les 3 exemples s'ouvrent en 0,1 s,
  onglets + contrôle qualité, 0 erreur, 1280 et 390 px. Capture `d-mode-demo.png`.
- Refaire un exemple : `python -m src.demo export <analyse> demo-<nom>` après une création réussie.
- App GoodBarber installée à la fin : **A Muvrella** (`a-muvrella-randonnees-1211-034142`, reconstruction n°8).

## Tour critique des captures (04:17 → 04:28)
- Università : le texte de bienvenue IA était illustré par une affiche avec texte recadrée (« US DE ») ;
  galeries Università et A Muvrella : photo titrée « img_8 (mcms) » (titre vide → nom technique
  GoodBarber, en partie causé par ma règle qui vide les titres trompeurs).
- Corrigé (commit ca66ba4) : bienvenue = 1re photo libre de la galerie (PNG en dernier, jamais la photo
  propre d'une actualité) ; photo sans titre = nom de l'app ; jamais de vignette vidéo en galerie.
- Vérifié par les reconstructions n°7 (Università) et n°8 (A Muvrella) ; exemples `demo/` réexportés.
  Le visuel de bienvenue Università (300×400) est écarté par le contrôle d'images du collègue : le texte
  de bienvenue reste sans photo (pas de case grise), c'est voulu.

## Tour critique n°2 (05:09)
- Cartes d'exemple sur téléphone : correctes. Contrôle qualité avec alertes (simulé) : lisible ;
  ajout de « (dernière création) » quand l'app a été remplacée depuis. Parcours complet rejoué.
- Essai **annulé** : appliquer les règles de pertinence dès l'export (pour que la page d'une nouvelle
  analyse compte comme l'app) cassait 3 tests du contrat de l'équipe (« Nous trouver » attendu dans les
  lieux). Laissé au constructeur seul → **proposition pour Yann** (à décider avec l'équipe).
- Question pour Yann : les pages du site sans date reçoivent la date de la collecte et passent donc en
  tête des actualités (« Tarifs » chez A Muvrella, « Billets » chez Corsica). Leur donner une date plus
  ancienne serait inventer une date : à trancher.

## Tour critique n°3 (06:02)
- Page de résultat de l'app installée (A + C) : propre. Écart restant relevé : « Ce que nous avons
  repris » annonçait 9 actualités · 2 lieux · 10 photos quand l'app en a 8 · 1 · 5. Corrigé sans toucher
  au contrat : le résumé calcule, pour l'affichage seulement, les contenus tels que le constructeur les
  enverra (`runs.app_contents`). Parcours complet rejoué, 109 tests verts.

## Tour critique n°4 (06:54)
- Balayage des écrans secondaires : historique OK ; `/revue` débordait de 118 px sur téléphone (bouton
  « Retirer » hors écran sur les contenus longs). Corrigé (texte qui se replie), 0 débordement, 0 erreur.
