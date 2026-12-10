"""Garde-fous contre les homonymes : cas réels rencontrés pendant les tests."""

from __future__ import annotations

from src.utils.matching import decode_cfemail, mentions_entity, same_entity, sirens_in_text


def test_real_false_positives_are_rejected() -> None:
    assert not same_entity("A Muvrella Randonnées", "Lac du Ceppu")
    assert not same_entity("A Muvrella Randonnées", "La Randonnée 53970 Montigné-le-Brillant")
    assert not same_entity("Corsica Ferries", "La Feerie 37150 La Croix-en-Touraine")
    assert not same_entity("A Muvrella Randonnées", "A MUVRELLA")  # club homonyme à Asco


def test_true_matches_are_kept() -> None:
    assert same_entity("Corsica Ferries", "Corsica Ferries - Sardinia Ferries")
    assert same_entity("Université de Corse", "Université de Corse-Pascal-Paoli")
    assert same_entity("Ville de Corte", "Commune de Corte")


def test_news_must_mention_the_entity() -> None:
    assert mentions_entity("Corsica Ferries", "Corsica Ferries lance deux nouvelles liaisons depuis Sète")
    assert not mentions_entity("A Muvrella Randonnées", "Le GR20 en Corse, un sentier de randonnée mythique")


def test_legal_ids_and_protected_email() -> None:
    text = "Réalisation CorsicaWeb SIRET : 422 018 424 00012 — N° SIRET : 53458295200014"
    assert sirens_in_text(text) == ["422018424", "534582952"]
    assert decode_cfemail("294a46475d484a5d6948445c5f5b4c454548074a4644") == "contact@amuvrella.com"


def test_brand_identity_rules() -> None:
    from src.collectors.web_extractor import extract_fonts_from_css
    from src.planner.branding import rank_logo_candidates
    from src.utils.colors import brand_pair
    logos, icons = rank_logo_candidates([
        "https://x/android-chrome-512x512.png", "https://x/img/logo/corsica-logo_fr.png",
        "https://x/partenaires/logo-tripadvisor.png"])
    assert logos[0].endswith("corsica-logo_fr.png") and icons == ["https://x/android-chrome-512x512.png"]
    assert brand_pair(["#EF7E01", "#EF7F01", "#283E4B"]) == ("#EF7E01", "#283E4B")  # accent distinct
    css = ".i{font-family:iconfont}h1{font-family:'Montserrat',sans-serif}p{font-family:Montserrat}"
    assert extract_fonts_from_css(css)[0] == "Montserrat"


def test_svg_logo_colours():
    from src.utils.colors import svg_colors
    svg = ('<svg xmlns="http://www.w3.org/2000/svg"><path fill="#FF5E11" d=""/><path fill="#FF5E11" d=""/>'
           '<path style="fill:#001a70" d=""/><path fill="#fff" d=""/><path fill="#000000" d=""/></svg>')
    assert svg_colors(svg) == ["#FF5E11", "#001A70"]
    assert svg_colors(b"\x89PNG...") == []
