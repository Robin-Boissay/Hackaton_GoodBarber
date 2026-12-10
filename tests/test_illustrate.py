"""Contenus sans photo dans une rubrique visuelle : une photo du client plutôt qu'une case grise."""

from __future__ import annotations

from src.deployer.illustrate import illustrate, item_image

LOGO = "https://ex.fr/logo.png"


def _art(title: str, img: str | None = None) -> dict:
    return {"title": title, "blocks": ([{"kind": "photo", "image": img}] if img else []) + [{"kind": "text", "text": "x"}]}


def test_bare_articles_get_unused_gallery_photos_first_never_the_logo() -> None:
    contents = {"articles": [_art("a", "https://ex.fr/1.jpg"), _art("b"), _art("c", LOGO)],
                "photos": [{"image": "https://ex.fr/1.jpg"}, {"image": LOGO}, {"image": "https://ex.fr/2.jpg"}]}
    out, notes = illustrate(contents, LOGO)
    imgs = [item_image(a, LOGO) for a in out["articles"]]
    assert imgs == ["https://ex.fr/1.jpg", "https://ex.fr/2.jpg", "https://ex.fr/1.jpg"]
    assert all(sum(b["kind"] == "photo" for b in a["blocks"]) == 1 for a in out["articles"])  # logo remplacé
    assert out["articles"][1]["blocks"][0]["is_thumbnail"] is True
    assert notes and contents["articles"][1]["blocks"][0]["kind"] == "text"  # l'entrée n'est pas modifiée


def test_sections_without_any_image_stay_text_only() -> None:
    contents = {"articles": [_art("a"), _art("b")], "photos": [{"image": "https://ex.fr/2.jpg"}]}
    out, notes = illustrate(contents, LOGO)
    assert out["articles"] == contents["articles"] and not notes
