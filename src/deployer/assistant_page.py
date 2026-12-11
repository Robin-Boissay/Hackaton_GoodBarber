"""Assistant conversationnel de l'app : une page « Custom code » écrite par le studio GoodBarber.

L'utilisateur pose une question ; l'assistant répond UNIQUEMENT à partir des données collectées
(identité, contact, présentation, produits, actualités, lieux, événements, vidéos, réseaux).

Deux modes, choisis à l'exécution dans l'app :
- IA (si la clé Gemini est enregistrée dans le back-office) : Gemini rédige la réponse à partir des
  extraits les plus pertinents, via le proxy du studio (``gbProxyFetch``) — la clé n'est jamais dans le code ;
- recherche (sans clé, ou si Gemini ne répond pas) : l'assistant montre les fiches réelles qui
  correspondent à la question. Aucune donnée inventée dans un mode comme dans l'autre.

Le fichier génère les 4 fichiers de la page (index.html, style.css, app.js, manifest.json).
"""

from __future__ import annotations

import html
import json
import re
from typing import Any

GEMINI_HOST = "https://generativelanguage.googleapis.com"
ASSISTANT_MODEL = "gemini-3.5-flash-lite"
KEY_NAME = "GEMINI"


def _txt(v: Any, limit: int = 0) -> str:
    s = re.sub(r"<[^>]+>", " ", str(v or ""))
    s = re.sub(r"\s+", " ", html.unescape(s)).strip()
    if limit and len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip(",;:.") + "…"
    return s


def _price(v: Any) -> str | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f"{f:,.2f} €".replace(",", " ").replace(".", ",") if f > 0 else None


def _first_image(it: dict[str, Any]) -> str | None:
    if isinstance(it.get("image"), str):
        return it["image"]
    for u in it.get("images") or []:
        if isinstance(u, str):
            return u
    for b in it.get("blocks") or []:
        if isinstance(b, dict) and b.get("kind") == "photo" and isinstance(b.get("image"), str):
            return b["image"]
    return None


def _body(it: dict[str, Any], limit: int) -> str:
    parts = [it.get("summary") or ""]
    parts += [b.get("text") or "" for b in it.get("blocks") or [] if isinstance(b, dict) and b.get("kind") == "text"]
    if it.get("description"):
        parts.append(it["description"])
    return _txt(" ".join(parts), limit)


def build_knowledge(payload: dict[str, Any], app_name: str, about_html: str = "", practical_html: str = "") -> dict[str, Any]:
    """Base de connaissance compacte : une fiche par élément, avec son lien quand il existe."""
    ident = payload.get("identity") or {}
    contact = ident.get("contact") or {}
    contents = payload.get("contents") or {}
    https = lambda u: u if isinstance(u, str) and u.startswith("https://") else None  # noqa: E731
    docs: list[dict[str, Any]] = []

    about = " ".join(_txt(b.get("text")) for b in ident.get("about_blocks") or [] if isinstance(b, dict))
    profile = [f"{app_name} — {ident.get('tagline') or ''}", _txt(about_html) or about]
    docs.append({"t": "profil", "title": f"À propos de {app_name}", "text": _txt(" ".join(profile), 1500),
                 "url": https(ident.get("website"))})
    infos = []
    for label, key in (("Adresse", "address"), ("Téléphone", "phone"), ("Email", "email"), ("Horaires", "opening_hours")):
        if contact.get(key):
            infos.append(f"{label} : {_txt(contact[key])}")
    if ident.get("website"):
        infos.append(f"Site web : {ident['website']}")
    if _txt(practical_html):
        infos.append(_txt(practical_html, 600))
    if infos:
        docs.append({"t": "contact", "title": "Contact et infos pratiques", "text": " · ".join(infos),
                     "url": https(ident.get("website"))})
    socials = ident.get("social_links") or (payload.get("social_and_links") or {}).get("socials") or []
    if isinstance(socials, dict):
        socials = [{"name": k, "url": v} for k, v in socials.items()]
    soc = [s for s in socials if isinstance(s, dict) and https(s.get("url"))]
    if soc:
        docs.append({"t": "reseaux", "title": "Réseaux sociaux",
                     "text": " · ".join(f"{s.get('name') or 'Lien'} : {s['url']}" for s in soc), "url": None})

    for p in (contents.get("products") or [])[:40]:
        price, old = _price(p.get("price")), _price(p.get("compare_at_price"))
        meta = [f"Prix : {price}" if price else "", f"au lieu de {old} (en promotion)" if old else "",
                f"Catégorie : {p['category']}" if p.get("category") else "", f"Marque : {p['brand']}" if p.get("brand") else "",
                "En stock" if p.get("in_stock") is True else ("Rupture de stock" if p.get("in_stock") is False else "")]
        docs.append({"t": "produit", "title": _txt(p.get("title"), 120),
                     "text": _txt(" · ".join(m for m in meta if m) + ". " + _body(p, 300), 500),
                     "url": https(p.get("url")), "img": https(_first_image(p)), "price": price, "old": old})
    for a in (contents.get("articles") or [])[:25]:
        date = (a.get("date") or "")[:10]
        docs.append({"t": "actualite", "title": _txt(a.get("title"), 140),
                     "text": (f"Publié le {date}. " if date else "") + _body(a, 450),
                     "url": https(a.get("source_url")), "img": https(_first_image(a))})
    for e in (contents.get("events") or [])[:15]:
        when = " → ".join(x[:16].replace("T", " ") for x in (e.get("starts_at"), e.get("ends_at")) if x)
        docs.append({"t": "evenement", "title": _txt(e.get("title"), 140),
                     "text": _txt(f"Quand : {when}. Où : {e.get('address') or ''}. " + _body(e, 350), 500),
                     "url": https(e.get("source_url") or e.get("event_url")), "img": https(_first_image(e))})
    for pl in (contents.get("places") or [])[:15]:
        docs.append({"t": "lieu", "title": _txt(pl.get("title"), 140),
                     "text": _txt(f"Adresse : {pl.get('address') or ''}. Téléphone : {pl.get('phone') or ''}. " + _body(pl, 300), 450),
                     "url": https(pl.get("website") or pl.get("source_url"))})
    for v in (contents.get("videos") or [])[:12]:
        docs.append({"t": "video", "title": _txt(v.get("title"), 140), "text": _body(v, 250),
                     "url": https(v.get("url") or v.get("video_url") or v.get("source_url"))})
    docs = [d for d in docs if d.get("title")]
    for d in docs:  # clés vides retirées : base plus légère
        for k in [k for k, v in d.items() if v in (None, "")]:
            del d[k]
    return {"name": app_name, "website": ident.get("website"), "phone": contact.get("phone"),
            "email": contact.get("email"), "docs": docs}


def _suggestions(kb: dict[str, Any]) -> list[str]:
    types = {d["t"] for d in kb["docs"]}
    out = []
    if "produit" in types:
        out += ["Quels produits sont en promotion ?", "Que me conseillez-vous ?"]
    if "actualite" in types:
        out.append("Quelles sont les dernières actualités ?")
    if "evenement" in types:
        out.append("Quels sont les prochains événements ?")
    if "contact" in types:
        out.append("Comment vous contacter ?")
    out.append(f"Qui est {kb['name']} ?")
    return out[:4]


def _font(spec: str | None, fallback: str) -> str:
    name = (spec or fallback).split(":")[0].strip() or fallback
    return f'"{name}", system-ui, sans-serif'


def build_files(kb: dict[str, Any], tokens: dict[str, str], title_font: str | None, body_font: str | None,
                use_ai: bool = True) -> dict[str, str]:
    t = tokens
    # une fiche par ligne : lignes courtes (le studio coupe les lignes de plus de 8000 caractères à la lecture)
    head = {k: v for k, v in kb.items() if k != "docs"}
    kb_json = (json.dumps(head, ensure_ascii=False)[:-1] + ', "docs": [\n'
               + ",\n".join(json.dumps(d, ensure_ascii=False) for d in kb["docs"]) + "\n]}").replace("</", "<\\/")
    sugg = json.dumps(_suggestions(kb), ensure_ascii=False)
    name = html.escape(kb["name"])
    index = f"""<div class="gb-microapp-root">
<main class="chat" aria-label="Assistant {name}">
  <section id="log" class="log" aria-live="polite"></section>
  <div id="chips" class="chips"></div>
  <form id="ask" class="ask" autocomplete="off">
    <input id="q" type="text" maxlength="400" placeholder="Posez votre question…" aria-label="Votre question">
    <button id="send" type="submit" aria-label="Envoyer">➤</button>
  </form>
</main>
</div>
"""
    css = f"""*{{box-sizing:border-box}}
html,body{{margin:0;background:{t['background']};color:{t['text']};font-family:{_font(body_font, 'Inter')};font-size:16px}}
.chat{{display:flex;flex-direction:column;height:100vh;max-width:760px;margin:0 auto;
  padding-bottom:calc(env(safe-area-inset-bottom) + 92px)}}  /* place pour la barre d'onglets flottante */
.log{{flex:1;overflow-y:auto;padding:16px 16px 8px;display:flex;flex-direction:column;gap:10px}}
.msg{{max-width:88%;padding:12px 14px;border-radius:18px;line-height:1.45;white-space:pre-wrap;word-wrap:break-word}}
.bot{{align-self:flex-start;background:{t['surface']};border:1px solid {t['border']};border-bottom-left-radius:6px}}
.me{{align-self:flex-end;background:{t['primary']};color:{t['on_primary']};border-bottom-right-radius:6px}}
.bot a{{color:{t['accent_text']};font-weight:600}}
.who{{font-family:{_font(title_font, 'Inter')};font-size:13px;color:{t['text_muted']};margin:0 0 4px 4px}}
.cards{{display:flex;gap:10px;overflow-x:auto;padding:2px 2px 6px;max-width:100%}}
.card{{flex:0 0 150px;background:{t['surface']};border:1px solid {t['border']};border-radius:14px;overflow:hidden;
  text-decoration:none;color:{t['text']};display:flex;flex-direction:column}}
.card img{{width:100%;aspect-ratio:1/1;object-fit:cover;background:{t['border']}}}
.card b{{font-size:14px;padding:8px 10px 2px;line-height:1.25}}
.card span{{font-size:13px;padding:0 10px 10px;color:{t['text_muted']}}}
.card s{{margin-left:4px}}
.chips{{display:flex;gap:8px;overflow-x:auto;padding:4px 16px 8px}}
.chip{{flex:0 0 auto;border:1px solid {t['primary']};color:{t['text']};background:{t['surface']};border-radius:999px;
  padding:8px 14px;font-size:14px;cursor:pointer}}
.ask{{display:flex;gap:8px;padding:10px 12px calc(10px + env(safe-area-inset-bottom));border-top:1px solid {t['border']};background:{t['surface']}}}
.ask input{{flex:1;border:1px solid {t['border']};border-radius:999px;padding:12px 16px;font-size:16px;background:{t['background']};color:{t['text']}}}
.ask input:focus{{outline:2px solid {t['primary']};outline-offset:1px}}
.ask button{{width:46px;height:46px;border:0;border-radius:50%;background:{t['accent']};color:{t['on_accent']};font-size:18px;cursor:pointer}}
.ask button:disabled{{opacity:.5}}
.typing{{color:{t['text_muted']};font-style:italic}}
.note{{font-size:12px;color:{t['text_muted']};margin-top:6px}}
"""
    js = f"""// Assistant {name} : répond uniquement à partir des données collectées pour l'app (KB ci-dessous).
const KB = {kb_json};
const SUGGESTIONS = {sugg};
const USE_AI = {'true' if use_ai else 'false'};
const MODEL = "{ASSISTANT_MODEL}";
const history = [];

const $ = (id) => document.getElementById(id);
const STOP = new Set("les des une un le la de du et en au aux pour par sur avec dans est sont que qui quoi quel quelle quels quelles vous votre vos nous notre nos ils elle ce ces cette mon ma mes ton ta tes son sa ses plus moins tres bien faire fait comment pourquoi combien quand ou y a il je tu on pas ne".split(" "));
const norm = (s) => (s || "").toLowerCase().normalize("NFD").replace(/[\\u0300-\\u036f]/g, "");
const SYN = {{ sweat: ["hoodie", "sweatshirt", "crewneck"], capuche: ["hoodie", "zip"], pull: ["sweater", "knit", "crewneck"],
  tshirt: ["shirt", "tee"], chaussette: ["socks", "sock"], pantalon: ["pants", "jogger", "jog"], jogging: ["jog", "jogger"],
  veste: ["jacket", "veste"], manteau: ["coat", "jacket"], casquette: ["cap", "hat"], bonnet: ["beanie"], sac: ["bag", "duffle", "backpack"],
  chaussure: ["shoes", "sneakers", "boots"], basket: ["sneakers"], maillot: ["jersey", "maillot"], robe: ["dress"], affiche: ["poster"],
  promo: ["promotion"], cadeau: ["gift", "pack"], short: ["shorts"], accessoire: ["accessories"], bijou: ["jewelry"] }};
const stem = (w) => w.length > 4 && w.endsWith("s") ? w.slice(0, -1) : w;
const words = (s) => {{
  const out = [];
  for (const w0 of norm(s).replace(/t-shirt/g, "tshirt").split(/[^a-z0-9]+/)) {{
    if (w0.length <= 2 || STOP.has(w0)) continue;
    const w = stem(w0); out.push(w);
    (SYN[w] || []).forEach((x) => out.push(x));
  }}
  return out;
}};
const esc = (s) => String(s || "").replace(/[&<>"']/g, (c) => ({{"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}}[c]));

const INTENTS = [
  [/(horaire|ouvert|ferme|adresse|ou se trouve|ou etes|ou sont|bureau|locaux|siege|agence|magasin|venir|trouver|contact|telephone|appeler|mail|joindre)/, ["contact", "lieu"]],
  [/(promo|solde|reduction|remise|moins cher|bon plan|offre)/, ["produit"]],
  [/(produit|acheter|prix|boutique|article a vendre|vetement|collection|conseill|recommand|cadeau)/, ["produit"]],
  [/(actu|nouveaute|dernier|news|blog|info|quoi de neuf|sport)/, ["actualite"]],
  [/(evenement|agenda|date|quand|concert|salon|festival)/, ["evenement"]],
  [/(reseau|instagram|facebook|tiktok|suivre|youtube|linkedin)/, ["reseaux"]],
  [/(qui etes|qui est|presentation|histoire|propos|marque|entreprise|societe)/, ["profil"]],
  [/(video|regarder)/, ["video"]],
];

function search(q, k = 8) {{
  const qn = norm(q), qw = words(q);
  const boost = new Set();
  for (const [re, types] of INTENTS) if (re.test(qn)) types.forEach((t) => boost.add(t));
  const promo = /(promo|solde|reduction|remise|bon plan)/.test(qn);
  const scored = KB.docs.map((d, i) => {{
    const tw = norm(d.title), xw = norm(d.text);
    let s = 0;
    for (const w of qw) {{ if (tw.includes(w)) s += 3; else if (xw.includes(w)) s += 1; }}
    if (boost.has(d.t)) s += 2.5;
    if (promo && d.old) s += 3;
    return {{ d, s, i }};
  }}).filter((x) => x.s > 0);
  scored.sort((a, b) => b.s - a.s || a.i - b.i);
  return scored.slice(0, k).map((x) => x.d);
}}

function linkify(text) {{
  let h = esc(text);
  h = h.replace(/\\[([^\\]]+)\\]\\((https:\\/\\/[^\\s)]+)\\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  h = h.replace(/(^|[\\s(])(https:\\/\\/[^\\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">lien</a>');
  return h.replace(/\\*\\*([^*]+)\\*\\*/g, "<strong>$1</strong>");
}}

function bubble(cls, html) {{
  const el = document.createElement("div");
  el.className = "msg " + cls;
  el.innerHTML = html;
  $("log").appendChild(el);
  $("log").scrollTop = $("log").scrollHeight;
  return el;
}}

function cards(docs) {{
  const withLink = docs.filter((d) => d.url && (d.img || d.price)).slice(0, 6);
  if (!withLink.length) return;
  const row = document.createElement("div");
  row.className = "cards";
  row.innerHTML = withLink.map((d) => `<a class="card" href="${{esc(d.url)}}" target="_blank" rel="noopener">` +
    (d.img ? `<img src="${{esc(d.img)}}" alt="" loading="lazy">` : "") +
    `<b>${{esc(d.title)}}</b><span>${{d.price ? esc(d.price) + (d.old ? `<s>${{esc(d.old)}}</s>` : "") : esc(d.t)}}</span></a>`).join("");
  $("log").appendChild(row);
  $("log").scrollTop = $("log").scrollHeight;
}}

function contactLine() {{
  const c = [KB.phone && "au " + KB.phone, KB.email && "par email (" + KB.email + ")", KB.website && "sur " + KB.website].filter(Boolean);
  return c.length ? " Vous pouvez contacter " + KB.name + " " + c.join(", ") + "." : "";
}}

function searchAnswer(q, docs) {{
  if (!docs.length) return "Je n'ai pas trouvé cette information dans les données de " + KB.name + "." + contactLine();
  const lines = docs.slice(0, 4).map((d) => "• **" + d.title + "** — " + d.text.slice(0, 220) + (d.text.length > 220 ? "…" : "") + (d.url ? " " + d.url : ""));
  return "Voici ce que j'ai trouvé :\\n" + lines.join("\\n");
}}

async function aiAnswer(q, docs) {{
  if (!USE_AI || typeof gbProxyFetch !== "function") throw new Error("ai_off");
  if (docs.length < 3) {{  // peu de correspondances : on donne aussi le catalogue complet (titres + prix) à l'IA
    const more = KB.docs.filter((d) => d.t === "produit" && !docs.includes(d));
    docs = docs.concat(more.map((d) => ({{ ...d, text: (d.price ? "Prix : " + d.price : "") }})));
  }}
  const context = docs.map((d, i) => `[${{i + 1}}] (${{d.t}}) ${{d.title}} : ${{d.text}}${{d.price ? " | prix " + d.price : ""}}${{d.url ? " | lien " + d.url : ""}}`).join("\\n");
  const system = `Tu es l'assistant de l'application de « ${{KB.name}} ». Réponds en français, en 2 à 5 phrases, de façon chaleureuse et précise.
Règles strictes : n'utilise QUE les informations des EXTRAITS fournis ; n'invente jamais un prix, une date, un horaire, une adresse ou un produit.
Si la réponse n'est pas dans les extraits, dis-le simplement et propose de contacter ${{KB.name}}${{KB.phone ? " (" + KB.phone + ")" : ""}}${{KB.email ? " ou " + KB.email : ""}}.
Quand tu cites un produit ou un article, ajoute son lien au format [titre](url). Pas de titres markdown.
Ne commence pas tes réponses par une salutation (la conversation est déjà engagée) et ne parle jamais d'« extraits » ni de « données » : parle naturellement, au nom de ${{KB.name}}.`;
  const contents = [...history.slice(-6), {{ role: "user", parts: [{{ text: "EXTRAITS :\\n" + (context || "(aucun extrait pertinent)") + "\\n\\nQUESTION : " + q }}] }}];
  const res = await gbProxyFetch("{KEY_NAME}", "/v1beta/models/" + MODEL + ":generateContent", {{
    method: "POST",
    headers: {{ "Content-Type": "application/json" }},
    body: JSON.stringify({{ systemInstruction: {{ parts: [{{ text: system }}] }}, contents,
      generationConfig: {{ temperature: 0.2, maxOutputTokens: 600 }} }}),
  }});
  if (!res.ok) throw new Error("http_" + res.status);
  const data = await res.json();
  const text = (((data.candidates || [])[0] || {{}}).content || {{}}).parts?.map((p) => p.text || "").join("").trim();
  if (!text) throw new Error("empty");
  history.push({{ role: "user", parts: [{{ text: q }}] }}, {{ role: "model", parts: [{{ text }}] }});
  return text;
}}

async function ask(q) {{
  q = (q || "").trim();
  if (!q) return;
  $("chips").innerHTML = "";
  bubble("me", esc(q));
  $("q").value = "";
  $("send").disabled = true;
  const wait = bubble("bot typing", "…");
  const docs = search(q, 10);
  let text, note = "";
  try {{
    text = await aiAnswer(q, docs);
  }} catch (e) {{
    text = searchAnswer(q, docs);
    if (USE_AI && e && e.kind) note = e.kind === "init" ? "Mode recherche : l'assistant IA n'est pas encore disponible sur cet appareil (une mise à jour de l'app peut aider)."
      : e.kind === "auth" ? "Mode recherche : le service d'IA a refusé la connexion." : "Mode recherche : le service d'IA est momentanément indisponible, réessayez plus tard.";
  }}
  wait.className = "msg bot";
  wait.innerHTML = linkify(text) + (note ? `<div class="note">${{esc(note)}}</div>` : "");
  cards(docs.filter((d) => text.includes(d.title) || /trouvé/.test(text)).slice(0, 6));
  $("send").disabled = false;
  $("log").scrollTop = $("log").scrollHeight;
}}

function start() {{
  bubble("bot", linkify("Bonjour 👋 Je suis l'assistant de **" + KB.name + "**. Posez-moi vos questions : je réponds à partir des informations de " + KB.name + "."));
  $("chips").innerHTML = SUGGESTIONS.map((s) => `<button type="button" class="chip">${{esc(s)}}</button>`).join("");
  $("chips").addEventListener("click", (e) => {{ if (e.target.classList.contains("chip")) ask(e.target.textContent); }});
  $("ask").addEventListener("submit", (e) => {{ e.preventDefault(); ask($("q").value); }});
}}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
"""
    manifest: dict[str, Any] = {
        "name": "Assistant",
        "description": f"Assistant conversationnel qui répond aux questions sur {kb['name']} à partir des données de l'app.",
        "summary": f"Posez vos questions sur {kb['name']} : produits, actualités, contact…",
        "technical_summary": "Base de connaissance embarquée (données collectées) + recherche locale ; "
                             "réponse rédigée par Gemini via gbProxyFetch quand la clé est configurée.",
        "design_spec": "Fil de discussion, bulles aux couleurs de l'app, suggestions de questions, cartes produits/articles.",
        "external_scripts": [],
        "external_styles": [],
        "api_requirements": [],
        "storage_requirements": {"local_storage": False},
        "gb_api": {"enabled": False, "methods_used": []},
        "backend_requirements": {"tables": [], "seed_rows": {}},
    }
    if use_ai:
        manifest["api_requirements"] = [{
            "name": "Google Gemini (génération de texte)",
            "method": "POST",
            "url": f"{GEMINI_HOST}/v1beta",
            "auth": "api_key",
            "why": "Rédiger les réponses de l'assistant à partir des données de l'app.",
            "required_credentials": [{
                "key": KEY_NAME, "label": "Clé API Google Gemini (Google AI Studio)",
                "description": "Créée sur https://aistudio.google.com/apikey",
                "auth_scheme": "api_key_header", "injection_name": "x-goog-api-key",
            }],
            "secret": True,
        }]
    return {"index.html": index, "style.css": css, "app.js": js,
            "manifest.json": json.dumps(manifest, ensure_ascii=False, indent=2)}
