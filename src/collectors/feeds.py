"""Connecteurs flux temps réel gratuits sans clé API : Google News RSS et YouTube RSS."""

from __future__ import annotations

import re
from urllib.parse import quote_plus

import httpx

from src.collectors.web_extractor import parse_rss_xml
from src.models.collected import CollectedSource, RSSItem
from src.utils.cache import TTLCache

YOUTUBE_CHANNEL_ID_RE = re.compile(r"(?:channel/|\"channelId\"\s*:\s*\")(UC[a-zA-Z0-9_-]{20,})")


async def fetch_google_news_rss(
    query: str,
    client: httpx.AsyncClient,
    *,
    lang: str = "fr",
    max_items: int = 5,
    cache: TTLCache | None = None,
) -> tuple[list[RSSItem], CollectedSource]:
    """Récupère les actualités récentes via Google News RSS (gratuit, sans clé, cache 1h)."""
    gl = "FR" if lang == "fr" else "US"
    ceid = f"{gl}:{lang}"
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl={lang}&gl={gl}&ceid={ceid}"

    if cache is not None:
        cached = cache.get("google_news", url)
        if cached is not None:
            items = [RSSItem(**i) for i in cached]
            return items, CollectedSource(
                url=url,
                category="press",
                title=f"Google News RSS ({len(items)} articles, cache)",
                status="ok",
            )

    try:
        resp = await client.get(url, follow_redirects=True)
        resp.raise_for_status()
        items = parse_rss_xml(url, resp.text, max_items=max_items)
        if cache is not None and items:
            cache.set("google_news", url, [i.model_dump() for i in items], ttl_seconds=3600)
        return items, CollectedSource(
            url=url,
            category="press",
            title=f"Google News RSS ({len(items)} articles)",
            status="ok" if items else "skipped",
            error=None if items else "Aucun article récent trouvé",
        )
    except Exception as exc:
        return [], CollectedSource(url=url, category="press", status="failed", error=str(exc))


def extract_youtube_channel_id(text_or_url: str) -> str | None:
    m = YOUTUBE_CHANNEL_ID_RE.search(text_or_url)
    return m.group(1) if m else None


async def fetch_youtube_rss(
    youtube_url_or_channel_id: str,
    client: httpx.AsyncClient,
    *,
    max_items: int = 5,
    cache: TTLCache | None = None,
) -> tuple[list[RSSItem], CollectedSource]:
    """Récupère les dernières vidéos d'une chaîne YouTube via son flux Atom natif (sans quota API)."""
    channel_id = (
        youtube_url_or_channel_id
        if youtube_url_or_channel_id.startswith("UC")
        else extract_youtube_channel_id(youtube_url_or_channel_id)
    )

    # Si l'URL est un handle (@nom), on résout rapidement le channelId depuis la page HTML
    if not channel_id and youtube_url_or_channel_id.startswith(("http://", "https://")):
        try:
            page_resp = await client.get(youtube_url_or_channel_id, follow_redirects=True)
            if page_resp.status_code == 200:
                channel_id = extract_youtube_channel_id(page_resp.text[:150000])
        except Exception:
            channel_id = None

    if not channel_id:
        return [], CollectedSource(
            url=youtube_url_or_channel_id,
            category="social",
            status="skipped",
            error="channel_id YouTube introuvable",
        )

    feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    if cache is not None:
        cached = cache.get("youtube_rss", channel_id)
        if cached is not None:
            items = [RSSItem(**i) for i in cached]
            return items, CollectedSource(
                url=feed_url,
                category="rss",
                title=f"YouTube RSS ({len(items)} vidéos, cache)",
                status="ok",
            )

    try:
        resp = await client.get(feed_url, follow_redirects=True)
        resp.raise_for_status()
        items = parse_rss_xml(feed_url, resp.text, max_items=max_items)
        if cache is not None and items:
            cache.set("youtube_rss", channel_id, [i.model_dump() for i in items], ttl_seconds=3600)
        return items, CollectedSource(
            url=feed_url,
            category="rss",
            title=f"YouTube RSS ({len(items)} vidéos)",
            status="ok" if items else "skipped",
        )
    except Exception as exc:
        return [], CollectedSource(url=feed_url, category="rss", status="failed", error=str(exc))
