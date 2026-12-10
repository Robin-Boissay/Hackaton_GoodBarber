"""Tests unitaires hors-ligne de l'extracteur HTML, JSON-LD, CSS et RSS/Atom."""

from __future__ import annotations

from src.collectors.feeds import extract_youtube_channel_id
from src.collectors.orchestrator import _dedup_rss_items
from src.collectors.web_extractor import (
    extract_colors_from_css,
    extract_events_from_json_ld,
    parse_html_page,
    parse_rss_xml,
    parse_web_manifest,
)
from src.models.collected import RSSItem
from src.utils.cache import TTLCache

SAMPLE_HTML = """<!doctype html>
<html lang="fr">
<head>
  <title>Brasserie Pietra — Bière Corse</title>
  <meta name="description" content="Brasserie artisanale corse depuis 1996 à Furiani." />
  <meta name="theme-color" content="#8b1e1e" />
  <meta property="og:title" content="Brasserie Pietra" />
  <meta property="og:image" content="/assets/og.jpg" />
  <link rel="icon" href="/favicon.png" />
  <link rel="alternate" type="application/rss+xml" href="/feed.xml" />
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Montserrat:wght@600&display=swap" />
  <style>:root { --brand-primary: #8b1e1e; --accent-color: #d4a017; }</style>
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "Event",
    "name": "Visite de la Brasserie",
    "startDate": "2026-12-15T15:00:00+01:00",
    "location": {"@type": "Place", "name": "Brasserie Pietra", "address": "Route de la Marana, Furiani"}
  }
  </script>
</head>
<body>
  <header><img src="/img/logo-pietra.png" alt="Logo Pietra" class="site-logo" /></header>
  <h1>La bière à la châtaigne corse</h1>
  <p>Fondée en 1996, la Brasserie Pietra brasse des bières emblématiques au cœur de la Corse.</p>
  <a href="mailto:info@brasseriepietra.com">Email</a>
  <a href="tel:+33495301470">Appeler</a>
  <a href="https://www.instagram.com/brasseriepietra/">Instagram</a>
  <a href="/a-propos">À propos</a>
  <a href="/actualites">Actualités</a>
</body>
</html>"""

SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Actus Pietra</title>
    <item>
      <title>Nouvelle cuvée d'hiver</title>
      <link>https://www.brasseriepietra.com/cuvee-hiver</link>
      <description><![CDATA[<p>Découvrez notre bière de saison brassée à Furiani.</p>]]></description>
      <pubDate>Thu, 10 Dec 2026 09:00:00 +0100</pubDate>
    </item>
  </channel>
</rss>"""


def test_parse_html_page_extracts_signals() -> None:
    page = parse_html_page("https://www.brasseriepietra.com", SAMPLE_HTML)
    assert page.title == "Brasserie Pietra — Bière Corse"
    assert page.theme_color == "#8b1e1e"
    assert "#8b1e1e" in page.css_colors
    assert "#d4a017" in page.css_colors
    assert "Montserrat" in page.fonts
    assert "https://www.brasseriepietra.com/img/logo-pietra.png" in page.logo_candidates
    assert "info@brasseriepietra.com" in page.emails
    assert "+33495301470" in page.phones
    assert page.social_links["instagram"] == "https://www.instagram.com/brasseriepietra/"
    assert "https://www.brasseriepietra.com/feed.xml" in page.rss_feeds

    events = extract_events_from_json_ld(page)
    assert len(events) == 1
    assert events[0].name == "Visite de la Brasserie"


def test_parse_rss_xml() -> None:
    items = parse_rss_xml("https://www.brasseriepietra.com/feed.xml", SAMPLE_RSS)
    assert len(items) == 1
    assert items[0].title == "Nouvelle cuvée d'hiver"
    assert "Furiani" in items[0].summary


def test_parse_web_manifest() -> None:
    manifest = {
        "short_name": "Pietra",
        "theme_color": "#8b1e1e",
        "background_color": "#ffffff",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192"},
            {"src": "/icon-512.png", "sizes": "512x512"},
        ],
    }
    colors, icons = parse_web_manifest("https://www.brasseriepietra.com/manifest.json", manifest)
    assert colors == ["#8b1e1e"]
    assert icons[0] == "https://www.brasseriepietra.com/icon-512.png"


def test_youtube_channel_id_and_atom_thumbnail() -> None:
    assert extract_youtube_channel_id("https://www.youtube.com/channel/UC1234567890abcdefghij") == "UC1234567890abcdefghij"
    yt_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/">
      <entry>
        <title>Visite guidée de Corte</title>
        <link href="https://www.youtube.com/watch?v=abc123" />
        <published>2026-12-01T10:00:00+00:00</published>
        <media:group>
          <media:thumbnail url="https://i.ytimg.com/vi/abc123/hqdefault.jpg" />
          <media:description>Découvrez la citadelle de Corte.</media:description>
        </media:group>
      </entry>
    </feed>"""
    items = parse_rss_xml("https://www.youtube.com/feeds/videos.xml?channel_id=UC123", yt_xml)
    assert len(items) == 1
    assert items[0].image_url == "https://i.ytimg.com/vi/abc123/hqdefault.jpg"
    assert "citadelle" in items[0].summary


def test_ttl_cache_roundtrip(tmp_path) -> None:
    cache = TTLCache(cache_dir=tmp_path)
    assert cache.get("sirene", "Pietra") is None
    cache.set("sirene", "Pietra", {"siren": "123456789"}, ttl_seconds=60)
    assert cache.get("sirene", "pietra") == {"siren": "123456789"}


def test_extract_colors_from_css_ignores_wordpress_presets() -> None:
    css = """
    body { --wp--preset--color--vivid-red: #cf2e2e; --wp--preset--color--vivid-purple: #9b51e0; }
    :root { --brand-primary: #143d59; --accent-color: #f4b41a; }
    """
    colors = extract_colors_from_css(css)
    assert "#cf2e2e" not in colors
    assert "#9b51e0" not in colors
    assert colors[0] == "#143d59"
    assert "#f4b41a" in colors


def test_dedup_rss_items() -> None:
    a = RSSItem(title="Inauguration du musée", source_url="https://a.fr/rss")
    b = RSSItem(title="inauguration du musée ", source_url="https://news.google.com/rss")
    deduped = _dedup_rss_items([a, b])
    assert len(deduped) == 1
