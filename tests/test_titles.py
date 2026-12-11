"""Titres collectés -> titres d'app lisibles (deployer/titles.py, utilisé par ai_app_builder.py)."""

from __future__ import annotations

from src.deployer.titles import tidy_contents, tidy_title


def test_brand_suffix_and_prefix_are_removed() -> None:
    assert tidy_title("Boutique ferries Corse - Corsica Ferries", "Corsica Ferries") == "Boutique ferries Corse"
    assert tidy_title("Corsica Ferries - Réservez votre ferry", "Corsica Ferries") == "Réservez votre ferry"
    assert tidy_title("Tarifs randonnées Corse - randonnée Corse A Muvrella", "A Muvrella Randonnées") == "Tarifs randonnées Corse"
    assert tidy_title("Nous trouver — Corsica Ferries", "Corsica Ferries") == "Nous trouver"


def test_shouted_titles_keep_proper_nouns_from_summary() -> None:
    assert tidy_title("ESCAPADE D'AUTOMNE À NICE", "Corsica Ferries",
                      "Embarquez pour une journée à Nice au départ de Bastia.") == "Escapade d'automne à Nice"
    assert tidy_title("COMPAREZ, EMBARQUEZ :", "X") == "Comparez, embarquez"
    assert tidy_title("Paolitech : 1ère école", "X") == "Paolitech\u00a0: 1ère école"  # casse normale : inchangée


def test_orphan_emoji_selector_removed_but_real_emoji_kept() -> None:
    assert tidy_title("Une belle table... ️", "X") == "Une belle table..."
    assert tidy_title("TOP DÉPART ☀️", "X").endswith("☀️")


def test_generic_title_uses_summary_and_long_titles_are_cut() -> None:
    assert tidy_title("Page du site", "X", "Nos randonnées guidées en montagne corse. Réservez vite.") == \
        "Nos randonnées guidées en montagne corse."
    assert tidy_title("Accueil", "X", "06 12 34 56 78") == ""
    long = tidy_title("mot " * 40, "X")
    assert len(long) <= 91 and long.endswith("…")


def test_tidy_contents_drops_utility_pages_and_duplicates_keeps_photos() -> None:
    contents = {
        "articles": [{"title": "Mentions légales - Corsica Ferries"}, {"title": "Boutique - Corsica Ferries"},
                     {"title": "Boutique"}, {"title": "Politique de confidentialité"}, {"title": "Escale à Bastia"}],
        "photos": [{"title": "", "image": "a.jpg"}, {"title": "Pont", "image": "b.jpg"}, {"title": "Pont", "image": "c.jpg"}],
    }
    out, notes = tidy_contents(contents, "Corsica Ferries")
    assert [a["title"] for a in out["articles"]] == ["Boutique", "Escale à Bastia"]
    assert len(out["photos"]) == 3  # une photo sans titre ou en double reste une photo
    assert any("écarté" in n for n in notes)


def test_utility_pages_vs_ordinary_articles() -> None:
    from src.deployer.titles import is_utility_page

    for t in ("Mentions légales - Corsica Ferries", "Politique de confidentialité", "Panier", "Connexion",
              "Cookies - U Caffè", "CGV", "Erreur 404"):
        assert is_utility_page(t), t
    for t in ("Nos cookies maison", "Connexion wifi à bord", "Le panier du marché", "Mon compte rendu de rando"):
        assert not is_utility_page(t), t


def test_french_punctuation_never_starts_a_line() -> None:
    assert tidy_title("Bienvenue à bord !", "X") == "Bienvenue à bord !"
    assert tidy_title("Billets : tarifs Flex", "X") == "Billets : tarifs Flex"
