# Déployeur GoodBarber piloté par IA

Transforme le JSON produit par le groupe collecte (`goodbarber_payload.json`) en application GoodBarber
configurée et consultable en prévisualisation, via le **serveur MCP GoodBarber** et **Gemini**.
Le builder ne récupère aucune donnée lui-même : **tout vient du JSON**, dont le format est décrit dans
[`FORMAT_JSON.md`](FORMAT_JSON.md) et [`goodbarber_payload.schema.json`](goodbarber_payload.schema.json).

## Installation

```bash
cd Hackaton_GoodBarber
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # Windows (Linux/macOS : .venv/bin/python)
```

Node.js est nécessaire : la connexion MCP passe par `npx mcp-remote`, qui gère l'OAuth GoodBarber.
Au premier lancement, une fenêtre de navigateur demande la connexion au compte GoodBarber ; le jeton
est ensuite mis en cache dans `~/.mcp-auth`.

`.env` (jamais versionné) :

```ini
MCP_SERVER_URL=https://mcp.goodbarber.dev/v2/<APP_ID>/mcp
GEMINI_API_KEY=...
# optionnels
GEMINI_MODEL=gemini-3.5-flash       # 3 essais si Gemini est surchargé (503)
# GEMINI_FALLBACK_MODEL=…           # optionnel : modèle de secours après ces essais
AI_LABEL=1                          # mention « rédigé avec l'aide de l'IA » sur les contenus générés
HEADER_USE_LOGO=1                   # 1 (défaut) = logo dans le header s'il existe et reste lisible, sinon le nom ; 0 = toujours le nom
ASSISTANT_ENABLED=1                 # 1 (défaut) = page « Assistant » ouverte par la bulle du header
ASSISTANT_AI=0                      # 0 (défaut) = recherche dans les données ; 1 = réponses Gemini (clé GEMINI à donner dans le studio)
GEMINI_PRICE_IN_PER_M=0.30          # tarifs pour l'estimation du coût
GEMINI_PRICE_OUT_PER_M=2.50
```

## Utilisation

```bash
cd src/deployer
../../.venv/Scripts/python ai_app_builder.py goodbarber_payload.json --check      # contrôle du format du JSON
../../.venv/Scripts/python ai_app_builder.py goodbarber_payload.json              # génération complète
../../.venv/Scripts/python ai_app_builder.py goodbarber_payload.json --plan-only  # plan Gemini seul, sans toucher l'app
../../.venv/Scripts/python ai_app_builder.py goodbarber_payload.json --reuse-plan # rejoue app_plan.json (démo, 0 appel Gemini)
```

Sorties : `app_plan.json` (plan de conception), `deployment_report.json` (rapport complet),
`RAPPORT_DEPLOIEMENT.md` (synthèse lisible), `ai_deployment_trace.json` (chaque appel MCP).

## Architecture

| Fichier | Rôle |
| --- | --- |
| `payload_contract.py` | Contrat du JSON : contrôle du format (erreurs bloquantes / avertissements) et traduction de la charte collectée (`visual_identity`) en réglages de design. |
| `design_director.py` | Gemini (sortie JSON contrainte par schéma Pydantic) conçoit l'app : nom, accroche, registre, palette, polices, rubriques, libellés d'onglets, icônes, gabarits, textes de présentation, justification. Une couche déterministe valide le plan et dérive des jetons de couleur **conformes WCAG AA**. Repli déterministe sans clé. |
| `gb_mcp.py` | Passerelle MCP : analyse les refus `Refused (code)…`, isole les changements qui doivent partir seuls (image, logo…), découpe par 20, rejoue un par un en cas de lot refusé, trace tout. |
| `ai_app_builder.py` | Orchestration en 6 étapes : identité → rubriques → contenus → mise en forme → accueil → vérification/rapport. |

Choix techniques :

- **Pilotage par les adresses du serveur.** Chaque réglage est lu avec `myapp_get_app` (target + intent),
  puis la couleur est choisie selon son `role` (`backgrounds`, `titles`, `texts`, `borders`, `active_state`…).
  Seuls les `detail: color` sont modifiés, jamais les opacités. Le code ne dépend donc pas d'un gabarit précis.
- **Idempotence sans suppression de page.** Les pages existantes du bon type sont réutilisées et renommées ;
  les pages en trop sont masquées et sorties du menu. Supprimer une page demande une confirmation humaine
  dans GoodBarber, d'où ce choix.
- **Liaison page ↔ contenus par identifiant.** L'id de section renvoyé par `content_get` est égal à l'id de page,
  ce qui évite de retrouver une rubrique par son titre (source des erreurs 422 « category does not exist »).
- **Collecté vs généré.** Chaque contenu garde sa `provenance` ; les textes rédigés par l'IA portent une mention
  visible dans l'app, et le rapport donne le décompte.

## Interventions humaines (explicitées dans le rapport)

1. Connexion OAuth GoodBarber au premier lancement.
2. **Publier** depuis le back-office : le design reste en brouillon (visible dans l'aperçu) ; les contenus sont en ligne immédiatement.
3. Suppression éventuelle des anciennes pages masquées.

## Templates d'application (`app_templates.json`)

Un template fixe les gabarits de chaque écran pour toutes les apps d'un même type. Le JSON d'une app choisit le sien
avec `"app_template": "contenu"` à la racine ; sans ce champ, c'est le template `default` du fichier qui s'applique.
Priorité : `design_overrides.sections.<clé>` > template > choix automatique.

| Template `contenu` (actus, vidéos, carte) | Gabarit |
| --- | --- |
| Accueil : dernières actus / vidéos / carte (dans cet ordre) | Slideshow (5 actus) / Visual Cards / MapView |
| Liste des articles / page d'un article | Une Grid Visual / ToolBar Down |
| Liste des vidéos | Visual Card |
| Page des adresses (carte) | Visual |
| À propos | Banner |

| Template `ecommerce` (vitrine) | Gabarit |
| --- | --- |
| Menu | Boutique, Promos/Actus, Magasins, Vidéos, Photos, À propos |
| Accueil : promos / produits / carte (dans cet ordre) | Slideshow / Visual Cards Small / MapView |
| Liste des produits / fiche produit | Grid Visual / ToolBar Down (photos, prix barré, « Acheter en ligne ») |
| Liste des promos-actus | Visual Card |
| Magasins | Split Enriched |
| À propos | Banner |

La vitrine renvoie vers le site marchand pour l'achat : panier et paiement intégrés demandent une app GoodBarber
**eCommerce** (outils `catalog_*` du MCP, absents d'une app classique).

Pour ajouter un template : copier le bloc `contenu` dans `app_templates.json` sous un autre nom, avec les valeurs
données par `python ai_app_builder.py --list-styles`.

## Brief optionnel (`design_brief`)

Il n'y a pas de brief général : la charte relevée par la collecte (`visual_identity`) prime toujours.
Un champ texte `design_brief` (2000 caractères max, `null` par défaut) permet au besoin d'ajouter une consigne propre
à une app ; il ne passe jamais avant `design_overrides` ni avant la charte collectée. Essai sans modifier le fichier :
`python ai_app_builder.py goodbarber_payload.json --brief "…" --plan-only`.

## Imposer un style depuis le JSON (`design_overrides`)

**Un seul fichier pilote tout** : le bloc `design_overrides` se place dans le payload lui-même
(voir `goodbarber_payload.json`, juste après `visual_identity`). Tout est optionnel : une valeur `null`
ou absente = choix automatique (Gemini, ou adaptation à la présence d'images pour les gabarits).
Ce qui est renseigné prime sur Gemini, et Gemini conçoit le reste en cohérence.
Seuls les secrets restent dans `.env` (clé Gemini, URL MCP) : ils ne doivent jamais aller dans le JSON.

| Clé | Effet | Valeurs |
| --- | --- | --- |
| `ui_preset` | préréglage d'interface | `modern_cards` : cartes flottantes arrondies, ombre douce, marges latérales, header centré, menu flottant ; `null` = classique |
| `corner_radius` | arrondi des cartes et miniatures (avec `modern_cards`) | 0 à 40 (px) |
| `menu_type` | type de navigation | `tab_bar`, `floating_tab_bar`, `clean_tab_bar`, `bold_tab_bar`, `minimal_tab_bar`, `side_menu`, `little_side_menu`, `slate`, `grid`… |
| `menu_style` | barre de menu claire ou couleur de marque | `light`, `brand` |
| `header_layout` | hauteur du header | `Small`, `Medium`, `Large` |
| `button_shape` | forme des boutons | `Square`, `Rounded`, `Round` |
| `style_register` | registre transmis à Gemini | `neutral`, `editorial`, `elegant`, `warm`, `handcrafted`, `playful`, `tech`, `natural`, `institutional`, `expressive` |
| `palette` | `primary`, `accent`, `background`, `surface`, `text`, `text_muted` (#RRGGBB) | contrastes recalculés automatiquement |
| `fonts` | `title`, `title_weight`, `body` (Google Fonts) | police inconnue → repli Montserrat / Open Sans |
| `app_name`, `tagline`, `about_title`, `home_intro_title`, `home_intro_text` | textes imposés | |
| `sections_order` | ordre des rubriques | `["articles", "events", "places", "photos"]` |
| `sections.<clé>` | `title`, `icon`, `show_on_home`, `home_title`, `list_style`, `list_template`, `item_template`, `home_template` | gabarits : voir `--list-styles`. Pour `places`, le gabarit de liste par défaut est toujours « Split Enriched » (le seul qui affiche la carte) ; « Enriched » ou « Visual » donnent une liste sans carte |

Les gabarits disponibles dépendent de l'app et du type de rubrique : `python ai_app_builder.py --list-styles`
les lit en direct dans GoodBarber. Un gabarit inconnu n'interrompt pas la génération : le choix automatique
s'applique, et le rapport liste les valeurs possibles.

## Charte graphique fournie par la collecte

Le groupe collecte décrit la charte du client dans `visual_identity` : couleurs, header (fond, texte, graisse),
boutons (fond, texte, arrondi), polices, logo (voir [`FORMAT_JSON.md`](FORMAT_JSON.md)).
Priorité : `design_overrides` > `visual_identity` > Gemini (qui reçoit la charte pour concevoir le reste).
Le contrôle de contraste final s'applique aussi : un header jaune reçoit un texte noir si le texte fourni était illisible.

## Assistant conversationnel (`assistant_page.py`)

Chaque app reçoit une page **« Assistant »** (type *Custom code*, écrite via le studio GoodBarber),
ouverte par la **bulle de conversation du header**. L'utilisateur pose une question, l'assistant répond
**uniquement à partir des données collectées** : présentation, contact, horaires, produits (prix, promos,
liens), actualités, événements, lieux, vidéos, réseaux sociaux. Ces données sont embarquées dans la page.

- **Mode IA** : Gemini rédige la réponse à partir des fiches les plus pertinentes, avec les liens.
  La clé n'est **jamais dans le code** : elle est déclarée dans le manifeste et appelée par le proxy du
  studio (`gbProxyFetch("GEMINI", …)`). Elle s'enregistre **une fois, par un humain**, dans le back-office
  (le rapport indique où). Sans clé, le déploiement bascule automatiquement en mode recherche.
- **Mode recherche** (sans clé, ou si Gemini ne répond pas) : recherche locale (synonymes FR→EN du
  commerce, pluriels, intentions « promo », « contact »…) et affichage des fiches réelles correspondantes.
- Aucune réponse inventée : si l'information n'existe pas, l'assistant le dit et donne le contact.
- La page apparaît dans l'app après la prochaine **publication** depuis le back-office.

## Garde-fous qualité (appliqués à chaque génération)

- **Contraste** : à la fin, chaque texte, titre, icône et texte de bouton est comparé à son fond réel
  (`X.text` ↔ `X.background`, sinon fond de carte/page, sinon fond de l'app). Tout ce qui passe sous
  4,5:1 (texte) ou 3:1 (boutons, icônes) est corrigé et listé dans `deployment_report.json` → `contrast_fixes`.
- **Boutons pleins** : fond = accent, texte = couleur lisible sur l'accent (jamais la même couleur).
- **Images** : rubrique sans aucune image → miniatures masquées, gabarits sans grande zone visuelle ;
  rubrique en partie illustrée → gabarits « classiques » où la miniature disparaît proprement.
- **Taille réelle des images** (`image_qa.py`, avant publication) : chaque visuel est mesuré (Pillow,
  téléchargement partiel). Variante HD demandée aux CDN (Shopify `width=1200`, vignettes WordPress, Wix) ;
  image de moins de 480 px de large écartée (floue une fois agrandie) ; format de vignette calé sur la
  forme dominante (produits carrés/portrait → `Square`, photos larges → `4:3`) ; gabarit plein écran
  (Slideshow, Immersive…) remplacé par des cartes si les images sont trop petites ou pas assez larges.
- **Texte sur image** (Slideshow, Immersive…) : dégradé sombre depuis le bas + textes en blanc ;
  l'audit de contraste compare alors le texte au dégradé, pas au fond de l'app.
- **Fiches produits** : ni date de publication ni avatar d'auteur ; icône d'onglet jamais un logo de marque.
- **Pages spéciales** (« À propos ») stylées comme les autres : fond clair, titre couleur de marque.
- **État illisible** : arrêt immédiat plutôt que création de doublons.

## Format du payload

Voir [`FORMAT_JSON.md`](FORMAT_JSON.md) (contrat entre les deux groupes) et le schéma
[`goodbarber_payload.schema.json`](goodbarber_payload.schema.json). Le builder contrôle le JSON au démarrage et
refuse de générer si une erreur bloquante est trouvée.
