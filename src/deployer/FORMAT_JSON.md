# Format du JSON « collecte → GoodBarber » (v1.1.0)

Ce fichier est le contrat entre les deux groupes :
- **groupe collecte** : récupère les informations (site, réseaux, annuaires, open data…) et écrit **un seul fichier JSON** ;
- **groupe builder** : lit ce JSON et crée l'application dans GoodBarber (`ai_app_builder.py`). Le builder ne va chercher
  aucune donnée lui-même : ce qui n'est pas dans le JSON n'existera pas dans l'app (sauf les textes et le design que
  Gemini peut proposer).

Schéma formel : [`goodbarber_payload.schema.json`](goodbarber_payload.schema.json) (JSON Schema 2020-12).
Vérification rapide avant de transmettre le fichier :

```bash
python ai_app_builder.py mon_fichier.json --check
```

Le builder refuse de démarrer si une **erreur** est trouvée, et affiche les **avertissements** sans bloquer.

## Format « sections » accepté aussi

Le builder accepte aussi le format plat de la collecte (`app_name` à la racine, liste `sections[]` avec `items[]`,
`visual_identity.primary_color`…). Il est converti automatiquement, et `--check` affiche ce que la conversion a fait :

| `section_type` | Devient dans l'app |
| --- | --- |
| `home` | texte d'accueil (titre + texte du 1er élément) |
| `about` | page de présentation ; les éléments qui pointent vers un réseau social (« Instagram : 62K abonnés ») vont dans « Suivez-nous » |
| `articles`, `news`, `blog`… | actualités, triées par date ; `external_url` devient un lien « Voir sur Instagram » / « En savoir plus sur le site » |
| `videos` | rubrique Vidéos : `external_url` YouTube (watch, shorts, youtu.be) ou Vimeo -> lecteur intégré |
| `events`, `agenda` | agenda (`date_iso`, `end_date_iso`) |
| `contact`, `map` | carte (`location.address` + `location.lat`/`lng` ou `latitude`/`longitude`) |
| `gallery`, `photos` | galerie |
| `products`, `shop`, `boutique`… | rubrique Boutique (template `ecommerce`) : voir « Produits » ci-dessous |
| `social` + `social_links` | bloc « Suivez-nous » de la page de présentation (un lien par réseau) |

Couleurs : `primary_color` = header ; couleur des boutons = `button_bg` si relevé, sinon la couleur de marque la plus
lisible sur le fond parmi `link_color`, `secondary_color`, `accent_color`. `font_suggestion` est utilisée si c'est une
police Google Fonts (« Montserrat »), ignorée si c'est une police privée du site (« mundial-demibold »).

**Images : uniquement des URL `https://` publiques (ou des data URI).** Une URL `http://localhost:8000/…` n'est pas
lisible par GoodBarber : l'élément est publié sans image. Une image nommée `thumbnail.`, `placeholder`… est ignorée.
Un lieu sans coordonnées GPS n'apparaît pas sur la carte.

## Structure générale

```json
{
  "schema_version": "1.1.0",
  "execution_id": "run_20261210_chez_papa_corte",
  "identity":        { ... },   // obligatoire : qui est l'organisation
  "visual_identity": { ... },   // optionnel  : sa charte graphique (couleurs, header, boutons, polices, logo)
  "app_template":    "contenu", // optionnel : template d'app (voir app_templates.json), défaut = contenu
  "design_brief":    "...",     // NE PAS REMPLIR : consigne de style libre pour Gemini (client / builder)
  "design_overrides":{ ... },   // NE PAS REMPLIR (réservé au groupe builder / au client)
  "contents":        { ... },   // obligatoire : au moins une rubrique non vide
  "telemetry":       { ... }    // recommandé : sources, temps, coût (repris dans le rapport final)
}
```

## `identity` (obligatoire)

| Champ | Oblig. | Description |
| --- | --- | --- |
| `app_name` | ✅ | Nom de l'organisation, 30 caractères max |
| `sector` | | `restaurant`, `musée`, `association`, `mairie`, `commerce`… (aide Gemini à choisir le ton et les rubriques) |
| `tagline` | | Accroche, 120 caractères max |
| `website` | | Site officiel |
| `contact` | | `address`, `phone`, `email`, `opening_hours` |
| `about_blocks` | | Blocs de présentation (même format que les `blocks` ci-dessous) avec `provenance` |

## `visual_identity` : la direction artistique (tout est optionnel)

C'est ici que vous mettez ce que vous relevez dans le CSS du site (ou ailleurs). Ce qui manque est proposé par Gemini.
Couleurs au format **`#RRGGBB`** uniquement (pas de `rgb()`, de nom de couleur, de `#RGB` ni de transparence).

| Champ | Exemple | Effet dans l'app |
| --- | --- | --- |
| `source` | `"CSS de https://www.exemple.fr"` | traçabilité (affiché dans le rapport) |
| `logo_url` | `"https://…/logo.png"` | page « À propos » (URL https publique ou data URI) |
| `primary_hex` | `"#0F4C5C"` | couleur de marque (aplats, menu) |
| `secondary_hex` | `"#E36414"` | couleur d'accent si `buttons.background_hex` absent |
| `background_hex` / `surface_hex` | `"#F4F7F8"` / `"#FFFFFF"` | fond de l'app / fond des cartes |
| `text_primary_hex` / `text_secondary_hex` | `"#111827"` / `"#4B5563"` | texte principal / secondaire |
| `link_hex` | `"#B65010"` | liens |
| `header.background_hex` | `"#FFD400"` | **fond du header** |
| `header.text_hex` | `"#000000"` | **texte du header** |
| `header.font_weight` | `800` | **graisse du titre du header** (400 normal, 700 gras, 800-900 très gras) |
| `buttons.background_hex` | `"#111111"` | fond des boutons (prioritaire pour l'accent) |
| `buttons.text_hex` | `"#FFD400"` | texte des boutons |
| `buttons.radius_px` | `4` | forme : 0-2 carré, 3-17 arrondi, 18+ pilule |
| `fonts.title` / `fonts.title_weight` | `"Poppins"` / `700` | police des titres (**nom exact Google Fonts**) |
| `fonts.body` | `"Inter"` | police du texte |
| `brand_colors` | `["#0F4C5C", "#E36414"]` | autres couleurs de la marque (contexte pour Gemini) |

Conseils de relevé CSS : le header est en général `header`, `nav`, `.site-header`, `.navbar` ; les boutons `button`,
`.btn`, `.button` ; les variables `--primary`, `--e-global-color-primary` (Elementor). Ignorez le CSS de WordPress
(`wp-includes`, `wp-content/plugins`), de Bootstrap et des bandeaux cookies : leurs couleurs ne sont pas la charte.
Pour une police système (Arial, Helvetica, Georgia), donnez un équivalent Google Fonts (Arimo, Inter, Merriweather).

Le builder corrige automatiquement les contrastes illisibles (ex. texte jaune sur fond blanc).

## `contents` : les rubriques de l'app

Quatre rubriques possibles. Une rubrique vide ou absente n'est pas créée.

### Champs communs (`articles`, `events`, `places`)

| Champ | Oblig. | Description |
| --- | --- | --- |
| `title` | ✅ | 250 caractères max |
| `summary` | | Résumé court, texte brut |
| `blocks` | | Corps de l'élément, 10 blocs max (voir ci-dessous) |
| `provenance` | recommandé | `collected` (repris d'une source), `ai_generated` (rédigé par IA), `user_input` |
| `source_url` | recommandé | URL d'origine |

**Blocs** (`blocks[]`) :

| `kind` | Champs | Remarque |
| --- | --- | --- |
| `text` | `text` | HTML simple : `<p>`, `<strong>`, `<em>`, `<a href>`, `<ul><li>`, `<h2>`, `<h3>` |
| `photo` | `image`, `caption`, `alt_text`, `is_thumbnail` | `image` = URL https publique ou data URI. La 1re photo sert de miniature |
| `quote` | `text` | texte brut |
| `embed` | `embed` | code `<iframe>` (vidéo YouTube, carte…) |

Un élément **sans bloc photo** est affiché sans image : le builder choisit alors des gabarits adaptés.
Ne mettez pas d'image de remplissage.

### `articles` : actualités

En plus des champs communs : `date` (format `2026-12-10T17:22:00+01:00`).

### `events` : agenda

En plus des champs communs : `starts_at` ✅, `ends_at` ✅ (même format de date, avec fuseau), `all_day`, `address`,
`tickets_url`, `event_url`.

### `places` : carte

En plus des champs communs : `address` ✅, `latitude`, `longitude` (nombres décimaux), `phone`, `email`, `website`.
**Sans coordonnées, le lieu n'est pas publié** : GoodBarber interdit d'inventer des coordonnées.
Géocodez l'adresse (ex. API Adresse data.gouv.fr ou Nominatim) côté collecte.

### `photos` : galerie

| Champ | Oblig. | Description |
| --- | --- | --- |
| `image` | ✅ | URL https publique ou data URI |
| `title`, `description` | | légende |
| `provenance`, `source_url` | recommandé | traçabilité |

### `products` : vitrine e-commerce

| Champ | Oblig. | Description |
| --- | --- | --- |
| `title` | ✅ | nom du produit |
| `price` | recommandé | nombre ou texte (`29.9`, `"29,90"`) |
| `compare_at_price` | | ancien prix, affiché barré s'il est supérieur au prix |
| `currency` | | `EUR` (défaut), `USD`, `GBP`, `CHF` |
| `images` | recommandé | liste d'URL `https://` publiques (la 1re sert de vignette, 6 max) |
| `url` | recommandé | page du produit sur le site marchand -> bouton « Acheter en ligne » |
| `summary`, `description` | | texte court / description (texte brut, retours à la ligne gardés) |
| `brand`, `category`, `in_stock` | | affichés sous le prix |
| `provenance`, `source_url` | recommandé | traçabilité |

Format « sections » : `section_type: "products"` avec, par élément, `price`, `compare_at_price`, `currency`,
`image_url` / `images`, `external_url`, `brand`, `category`, `in_stock`.
Pour obtenir la mise en page boutique, mettre `"app_template": "ecommerce"` à la racine du JSON.

## `telemetry` (recommandé)

Repris tel quel dans le rapport final (sources utilisées, temps, coût) :

```json
"telemetry": {
  "sources_consulted": [ { "type": "website", "target": "https://…", "status": "success", "items_extracted": 4 } ],
  "timings_seconds": { "collection": 1.9, "enrichment": 18.8 },
  "llm_usage": { "model": "gemini-3.5-flash-lite", "prompt_tokens": 4884, "completion_tokens": 540, "estimated_cost_usd": 0.0028 }
}
```

## Exemple minimal valide

```json
{
  "schema_version": "1.1.0",
  "identity": { "app_name": "Boulangerie Paoli", "sector": "commerce" },
  "visual_identity": {
    "header": { "background_hex": "#FFD400", "text_hex": "#000000", "font_weight": 800 },
    "fonts": { "title": "Poppins", "title_weight": 700, "body": "Inter" }
  },
  "contents": {
    "places": [ {
      "title": "La boutique", "address": "2 cours Paoli, 20250 Corte",
      "latitude": 42.3063, "longitude": 9.1497, "provenance": "collected", "source_url": "https://…"
    } ]
  }
}
```

## Pas encore exploité par le builder

`social_and_links` (réseaux sociaux, liens externes) : vous pouvez déjà le remplir
(`socials: [{ "type": "facebook_link", "name": "Facebook", "url": "…" }]`), il n'est pas encore utilisé.
