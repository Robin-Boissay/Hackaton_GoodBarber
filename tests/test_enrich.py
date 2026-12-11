"""Enrichissement : fusion dans le blueprint et choix des visuels, sans réseau ni navigateur."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src.enrich.browser import ACCEPT, REFUSE
from src.enrich.media import is_graphic, score
from src.enrich.merge import apply_enrichment, title_of
from src.enrich.social import parse_ig_caption
from src.models.collected import CollectedBundle, ExtractedPage
from src.models.enriched import ColorSample, DesignSample, EnrichmentResult, ImageCandidate, SocialPost, SocialProfile
from src.models.input import InputQuery
from src.pipeline import run_data_pipeline
from src.utils.colors import distance


def distance_ok(a: str, b: str) -> bool:
    return distance(a, b) > 0.3


@pytest.mark.asyncio
async def test_measured_design_and_social_posts_are_merged(tmp_path: Path, monkeypatch) -> None:
    import src.enrich.merge as merge
    monkeypatch.setattr(merge, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(merge, "PUBLIC_BASE_URL", "https://demo.example")
    bundle = CollectedBundle(query_label="A Muvrella", primary_website="https://a.example",
                             pages=[ExtractedPage(url="https://a.example", title="A Muvrella",
                                                  paragraphs=["Randonnées en Corse."])],
                             css_colors=["#EF7E01", "#EF7F01", "#283E4B"])
    bp, bundle, _ = await run_data_pipeline(InputQuery(name="A Muvrella"), offline_bundle=bundle)
    Image.new("RGB", (640, 640), "#3a6ea5").save(tmp_path / "p.jpg")
    result = EnrichmentResult(
        website="https://a.example", out_dir=str(tmp_path),
        design=DesignSample(url="https://a.example", body_bg="#2b2828", text_color="#ffffff",
                            heading_font="Trebuchet MS", button_radius_px=0,
                            colors=[ColorSample(hex="#f07f01", role="button", weight=9),
                                    ColorSample(hex="#e9a100", role="heading", weight=2)]),
        images=[ImageCandidate(url="https://scontent.cdninstagram.com/p.jpg", source="instagram",
                               width=640, height=640, local_path="p.jpg", score=6.6)],
        social=[SocialProfile(network="instagram", url="https://instagram.com/a", followers="1K",
                              bio="Guide de montagne",
                              posts=[SocialPost(network="instagram", url="https://instagram.com/p/1",
                                                text="𝐁𝐚𝐯𝐞𝐥𝐥𝐚 | sortie\nRendez-vous au col",
                                                date=datetime(2026, 12, 7),
                                                image="https://scontent.cdninstagram.com/p.jpg")])])
    changes = apply_enrichment(bp, bundle, result)
    vi = bp.visual_identity
    assert vi.primary_color == "#F07F01" and vi.provenance.origin == "collected"
    assert distance_ok(vi.secondary_color, vi.primary_color)
    assert vi.background_color == "#2B2828" and vi.font_suggestion == "Trebuchet MS"
    news = next(s for s in bp.sections if s.section_type == "articles")
    assert news.items[0].title == "Bavella · sortie"
    # URL Instagram expirante → adresse de la copie locale, servie par l'API (et non l'image encodée)
    assert news.items[0].image_url == "https://demo.example/files/p.jpg"
    assert bundle.images[0] == "https://demo.example/files/p.jpg" and bp.enrichment == "done"
    assert any("publications" in c for c in changes)


def test_heading_colour_alone_does_not_replace_brand_colour(tmp_path: Path) -> None:
    from src.enrich.merge import apply_enrichment as merge
    from src.models.blueprint import AppBlueprint
    bp = AppBlueprint.model_validate({
        "app_name": "X", "entity_type": "entreprise", "tagline": "", "activity_summary": "",
        "target_audiences": [], "tone": "", "sections": [], "metrics": {},
        "visual_identity": {"primary_color": "#EF7E01", "secondary_color": "#EF7F01", "background_color": "#FFFFFF",
                            "text_color": "#111111", "provenance": {"origin": "generated"}}})
    res = EnrichmentResult(out_dir=str(tmp_path), design=DesignSample(
        url="https://x", colors=[ColorSample(hex="#e9a100", role="heading", weight=2)]))
    merge(bp, CollectedBundle(query_label="X", css_colors=["#283E4B"]), res)
    assert bp.visual_identity.primary_color == "#EF7E01"
    assert bp.visual_identity.secondary_color == "#283E4B"  # accent distinct de la couleur principale


def test_visual_selection_rules() -> None:
    campus = ImageCandidate(url="https://a/campus.jpg", source="site", width=300, height=400, top=400)
    insta = ImageCandidate(url="https://b/x.jpg", source="instagram", width=640, height=640)
    logo = ImageCandidate(url="https://a/logo.png", source="site", width=800, height=400)
    assert score(campus) > score(insta) > 0 > score(logo)
    white_logo = Image.new("RGB", (400, 300), "white")
    ImageDraw.Draw(white_logo).ellipse((150, 100, 250, 200), fill="#34e0a1")
    photo = Image.effect_mandelbrot((400, 300), (-2, -1.2, 1, 1.2), 80).convert("RGB")
    assert is_graphic(white_logo) and not is_graphic(photo)


def test_cookie_buttons_and_captions() -> None:
    assert REFUSE.match("Continuer sans accepter →") and ACCEPT.match("OK pour moi")
    for trap in ("Accepter les cookies YouTube", "Refuser et paramétrer", "Je choisis"):
        assert not REFUSE.match(trap) and not ACCEPT.match(trap)
    text, date, likes = parse_ig_caption('1.2K likes, 3 comments - x on March 1, 2026: "Festa | 8 di dicembre"')
    assert likes == 1200 and date == datetime(2026, 3, 1) and title_of(text) == "Festa · 8 di dicembre"


def test_valid_fast_accent_is_kept(tmp_path: Path) -> None:
    from src.models.blueprint import AppBlueprint
    bp = AppBlueprint.model_validate({
        "app_name": "X", "entity_type": "entreprise", "tagline": "", "activity_summary": "",
        "target_audiences": [], "tone": "", "sections": [], "metrics": {},
        "visual_identity": {"primary_color": "#EF7E01", "secondary_color": "#70703E", "background_color": "#FFFFFF",
                            "text_color": "#111111", "provenance": {"origin": "collected", "source_urls": ["https://x"]}}})
    for design in (None, DesignSample(url="https://x", colors=[ColorSample(hex="#e9a100", role="heading", weight=2)])):
        res = EnrichmentResult(out_dir=str(tmp_path), design=design, logo_colors=["#995813", "#283e4b"])
        apply_enrichment(bp, CollectedBundle(query_label="X"), res)
        assert bp.visual_identity.secondary_color == "#70703E"  # olive conservé, pas remplacé par le logo


def test_accent_from_real_logo_when_fast_pass_only_had_a_favicon(tmp_path: Path) -> None:
    from src.models.blueprint import AppBlueprint
    bp = AppBlueprint.model_validate({
        "app_name": "X", "entity_type": "entreprise", "tagline": "", "activity_summary": "",
        "target_audiences": [], "tone": "", "sections": [], "metrics": {},
        "visual_identity": {"primary_color": "#EF7E01", "secondary_color": "#283E4B", "background_color": "#FFFFFF",
                            "text_color": "#111111", "logo_url": "https://x/img/favicon.png",
                            "provenance": {"origin": "collected", "source_urls": ["https://x"]}}})
    res = EnrichmentResult(out_dir=str(tmp_path), logo_candidates=["https://x/emotion/crop/header.jpg"],
                           logo_colors=["#f07f01", "#70703e", "#e58812"],
                           design=DesignSample(url="https://x", colors=[ColorSample(hex="#e9a100", role="heading", weight=2)]))
    apply_enrichment(bp, CollectedBundle(query_label="X"), res)
    assert bp.visual_identity.secondary_color == "#70703E"  # olive du bandeau-logo
    assert bp.visual_identity.logo_url.endswith("header.jpg")


def test_former_brand_colour_becomes_accent(tmp_path: Path) -> None:
    from src.models.blueprint import AppBlueprint
    bp = AppBlueprint.model_validate({
        "app_name": "U", "entity_type": "collectivite", "tagline": "", "activity_summary": "",
        "target_audiences": [], "tone": "", "sections": [], "metrics": {},
        "visual_identity": {"primary_color": "#4E61A0", "secondary_color": "#99A7D6", "background_color": "#FFFFFF",
                            "text_color": "#111111", "logo_url": "https://u/logo_univ.png",
                            "provenance": {"origin": "collected", "source_urls": ["https://u"]}}})
    res = EnrichmentResult(out_dir=str(tmp_path), design=DesignSample(
        url="https://u", colors=[ColorSample(hex="#ff5722", role="button", weight=18.6)]))
    apply_enrichment(bp, CollectedBundle(query_label="U"), res)
    assert (bp.visual_identity.primary_color, bp.visual_identity.secondary_color) == ("#FF5722", "#4E61A0")


def test_goodbarber_like_site(tmp_path: Path) -> None:
    """goodbarber.com : boutons saumon peints en ::before, titres bleu-gris, liens bleus, lien par défaut #0000EE."""
    from src.enrich.visual import summarize
    from src.models.blueprint import AppBlueprint
    raw = {"header_bg": "rgb(255, 255, 255)", "heading_color": "rgb(28, 42, 57)", "body_bg": "rgb(255, 255, 255)",
           "text_color": "rgb(63, 73, 96)", "heading_font": "Jakarta", "body_font": "Jakarta", "accents": [],
           "buttons": [{"bg": "rgb(254, 108, 117)", "color": "#fff", "border": "", "borderw": 0, "radius": "999px"}] * 2,
           "links": ["rgb(0, 0, 238)"] * 24 + ["rgb(0, 103, 146)"] * 8}
    d = summarize(raw, "https://www.goodbarber.com")
    assert "#0000ee" not in [c.hex for c in d.colors]  # couleur par défaut du navigateur
    bp = AppBlueprint.model_validate({
        "app_name": "GoodBarber", "entity_type": "entreprise", "tagline": "", "activity_summary": "",
        "target_audiences": [], "tone": "", "sections": [], "metrics": {},
        "visual_identity": {"primary_color": "#FFB421", "secondary_color": "#8C83F0", "background_color": "#FFFFFF",
                            "text_color": "#111111", "provenance": {"origin": "collected", "source_urls": ["https://x"]}}})
    apply_enrichment(bp, CollectedBundle(query_label="GoodBarber"), EnrichmentResult(out_dir=str(tmp_path), design=d))
    assert (bp.visual_identity.primary_color, bp.visual_identity.secondary_color) == ("#FE6C75", "#1C2A39")


def test_pastel_button_gives_way_to_readable_brand_colour(tmp_path: Path) -> None:
    """La Trattoria (wie.sh) : un bouton rose pâle et un bouton bordeaux, même poids → bordeaux."""
    from src.enrich.visual import summarize
    from src.models.blueprint import AppBlueprint
    raw = {"header_bg": "rgb(255, 255, 255)", "heading_color": "rgb(44, 31, 26)", "body_bg": "rgb(249, 249, 249)",
           "text_color": "rgb(67, 63, 83)", "heading_font": "Cormorant Garamond", "body_font": "Poppins",
           "accents": [], "links": [],
           "buttons": [{"bg": "rgb(248, 216, 201)", "color": "#7a1c1c", "border": "", "borderw": 0, "radius": "8px"},
                       {"bg": "rgb(122, 28, 28)", "color": "#fff", "border": "", "borderw": 0, "radius": "8px"}]}
    d = summarize(raw, "https://wie.sh/la-trattoria/")
    bp = AppBlueprint.model_validate({
        "app_name": "La trattoria", "entity_type": "entreprise", "tagline": "", "activity_summary": "",
        "target_audiences": [], "tone": "", "sections": [], "metrics": {},
        "visual_identity": {"primary_color": "#F8D8C9", "secondary_color": "#7A1C1C", "background_color": "#FFFFFF",
                            "text_color": "#111111", "provenance": {"origin": "collected", "source_urls": ["https://x"]}}})
    apply_enrichment(bp, CollectedBundle(query_label="La trattoria"), EnrichmentResult(out_dir=str(tmp_path), design=d))
    assert bp.visual_identity.primary_color == "#7A1C1C"
    assert bp.visual_identity.secondary_color != "#7A1C1C"


def test_theme_palette_stays_proposed_when_nothing_was_measured(tmp_path: Path) -> None:
    """Sans site ni logo réel : les couleurs du thème (et du monogramme qui les reprend) ne deviennent pas « extraites »."""
    from src.models.blueprint import AppBlueprint
    bp = AppBlueprint.model_validate({
        "app_name": "X", "entity_type": "entreprise", "tagline": "", "activity_summary": "",
        "target_audiences": [], "tone": "", "sections": [], "metrics": {},
        "visual_identity": {"primary_color": "#2563EB", "secondary_color": "#0D9488", "background_color": "#F8FAFC",
                            "text_color": "#0F172A", "palette_strategy": "theme", "palette_theme": "Services",
                            "logo_url": "https://ui-avatars.com/api/?name=X&background=2563EB",
                            "provenance": {"origin": "generated", "source_urls": []}}})
    res = EnrichmentResult(out_dir=str(tmp_path), logo_colors=["#2563eb", "#ffffff"])  # couleurs du monogramme
    changes = apply_enrichment(bp, CollectedBundle(query_label="X"), res)
    assert bp.visual_identity.palette_strategy == "theme"
    assert bp.visual_identity.palette_theme == "Services"
    assert any("proposition" in c for c in changes)


def test_logo_colour_seen_on_page_beats_subscribe_and_poll_buttons(tmp_path: Path) -> None:
    """Corse Matin : logo rouge repris en haut de page ; bouton jaune « S'abonner » et sondage bleu tout en bas."""
    from src.enrich.visual import summarize
    from src.models.blueprint import AppBlueprint
    red = "rgb(226, 0, 26)"
    raw = {"header_bg": "rgb(255, 255, 255)", "heading_color": "rgb(35, 35, 36)", "body_bg": "rgb(255, 255, 255)",
           "text_color": "rgb(62, 61, 64)", "accents": [], "links": [], "fold": [red] * 11,
           "buttons": [{"bg": "rgb(255, 205, 29)", "color": "#232324", "border": "", "borderw": 0, "radius": "360px",
                        "top": 70}] * 3
                      + [{"bg": "rgb(31, 106, 224)", "color": "#fff", "border": "", "borderw": 0, "radius": "8px",
                          "top": 1802}] * 3}
    d = summarize(raw, "https://www.corsematin.com/")
    assert [c.hex for c in d.colors][-1] == "#1f6ae0"  # le sondage du bas pèse le moins
    bp = AppBlueprint.model_validate({
        "app_name": "Corse Matin", "entity_type": "entreprise", "tagline": "", "activity_summary": "",
        "target_audiences": [], "tone": "", "sections": [], "metrics": {},
        "visual_identity": {"primary_color": "#E2011A", "secondary_color": "#FFCD1D", "background_color": "#FFFFFF",
                            "text_color": "#111111", "provenance": {"origin": "collected", "source_urls": ["https://x"]}}})
    apply_enrichment(bp, CollectedBundle(query_label="Corse Matin"),
                     EnrichmentResult(out_dir=str(tmp_path), design=d, logo_colors=["#e2011b", "#e5001b"]))
    assert bp.visual_identity.primary_color == "#E2001A"
    assert bp.visual_identity.secondary_color == "#FFCD1D"
