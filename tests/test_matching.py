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
