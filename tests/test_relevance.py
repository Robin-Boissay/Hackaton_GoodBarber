"""Pertinence des apps générées (tâche B) : règles déterministes, sans réseau."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "deployer"))

from illustrate import illustrate, item_image  # noqa: E402
from relevance import curate, is_navigation_page  # noqa: E402

from src.collectors.web_extractor import first_photo, parse_rss_xml  # noqa: E402

SITE = "https://www.corsica-ferries.fr"


def _a(title: str, src: str, img: str | None = None, prov: str = "collected") -> dict:
    return {"title": title, "source_url": src, "provenance": prov,
            "blocks": ([{"kind": "photo", "image": img}] if img else []) + [{"kind": "text", "text": "x"}]}


def test_navigation_pages_are_not_news() -> None:
    for url in (SITE + "/", SITE + "/fr/", SITE + "/checkin.html", SITE + "/ferries/boutique.html",
                "https://www.universita.corsica/fr/contacts/"):
        assert is_navigation_page({"source_url": url}, "https://" + url.split("/")[2]), url
    assert is_navigation_page({"source_url": "https://www.universita.corsica/fr/universita/"},
                              "https://www.universita.corsica/fr/", "Università di Corsica")
    for url in (SITE + "/promo/tarifs.html", "https://www.instagram.com/corsicaferries_officiel/p/X/",
                "https://ex.fr/2020/01/18/mouflons-de-corse/"):
        assert not is_navigation_page({"source_url": url}, SITE if "corsica" in url else "https://ex.fr"), url
    assert not is_navigation_page({"source_url": SITE + "/", "provenance": "ai_generated"}, SITE)


def test_curate_removes_nav_pages_repeats_hollow_places_and_gallery_duplicates() -> None:
    contents = {
        "articles": [_a("Bienvenue", SITE, "https://x/slider.jpg", "ai_generated"),
                     _a("Réservez votre ferry", SITE + "/", "https://x/slider.jpg"),
                     _a("Escapade à Nice", "https://www.instagram.com/p/1/", "https://x/nice.jpg"),
                     _a("Soirée à bord", "https://www.instagram.com/p/2/", "https://x/nice.jpg")],
        "places": [{"title": "Nous trouver", "address": "Bastia"}],
        "photos": [{"image": "https://x/nice.jpg"}, {"image": "https://i.ytimg.com/vi/a/hqdefault.jpg"},
                   {"image": "https://x/p1.jpg"}, {"image": "https://x/p2.jpg"}, {"image": "https://x/p3.jpg"},
                   {"image": "https://x/p4.jpg"}],
    }
    out, notes = curate(contents, SITE, "Corsica Ferries")
    assert [a["title"] for a in out["articles"]] == ["Bienvenue", "Escapade à Nice", "Soirée à bord"]
    assert item_image(out["articles"][2]) is None  # même photo que « Escapade » : retirée
    assert out["places"] == []
    assert item_image(out["articles"][0]) == "https://x/p1.jpg"  # bienvenue IA : 1re photo libre de la galerie
    assert [p["image"] for p in out["photos"]] == ["https://x/p2.jpg", "https://x/p3.jpg", "https://x/p4.jpg"]
    assert len(notes) == 5


def test_curate_never_empties_a_section_or_a_small_gallery() -> None:
    contents = {"articles": [_a("Contact", SITE + "/contact")],
                "places": [{"title": "Forêt de l'Ospédale"}],
                "photos": [{"image": "https://i.ytimg.com/vi/a/hqdefault.jpg"}, {"image": "https://x/p1.jpg"}]}
    out, _ = curate(contents, SITE)
    assert len(out["articles"]) == 1 and len(out["places"]) == 1
    assert [p["image"] for p in out["photos"]] == ["https://x/p1.jpg"]  # jamais de vignette vidéo dans la galerie


def test_illustrate_only_with_a_related_photo() -> None:
    contents = {"articles": [_a("Mouflons de Bavella", "https://ex.fr/1", "https://ex.fr/a.jpg"),
                             _a("Raquettes à neige au Coscione", "https://ex.fr/2"),
                             _a("Tarifs", "https://ex.fr/3")],
                "photos": [{"title": "Lonely Planet", "image": "https://ex.fr/badge.png"},
                           {"title": "", "image": "https://ex.fr/coscione-neige.jpg"},
                           {"title": "Vidéo", "image": "https://i.ytimg.com/vi/x/hqdefault.jpg"}]}
    out, notes = illustrate(contents, "https://ex.fr/logo.png", "A Muvrella Randonnées")
    imgs = [item_image(a) for a in out["articles"]]
    assert imgs == ["https://ex.fr/a.jpg", "https://ex.fr/coscione-neige.jpg", None]  # pas le badge au hasard
    assert any("sans photo" in n for n in notes)


def test_rss_items_take_their_own_photo() -> None:
    xml = """<rss xmlns:media="http://search.yahoo.com/mrss/"><channel>
      <item><title>Mouflons</title><link>https://ex.fr/m</link><description><![CDATA[
        <img src="https://ex.fr/logo.png" width="300" height="300"/>
        <img src="https://ex.fr/bandeau.jpg" width="2000" height="300"/>
        <img src="https://ex.fr/mouflon.jpg" data-orig-width="2048" data-orig-height="1368"/>]]></description></item>
      <item><title>Média</title><media:content url="https://ex.fr/media.jpg"/></item>
      <item><title>Sans image</title><description>texte</description></item>
    </channel></rss>"""
    assert [i.image_url for i in parse_rss_xml("https://ex.fr/rss", xml)] == [
        "https://ex.fr/mouflon.jpg", "https://ex.fr/media.jpg", None]
    assert first_photo('<img src="/a.jpg" width="120" height="90">', "https://ex.fr/") is None


def test_jimdo_images_get_their_hd_variant() -> None:
    from image_qa import hd_variant

    u = "https://image.jimcdn.com/app/cms/image/transf/dimension=1920x400:format=jpg/path/s1/image/i2/version/3/image.jpg"
    assert "/transf/dimension=1200x10000:format=jpg/" in hd_variant(u)


def test_gallery_titles_inherited_from_menu_pages_are_blanked() -> None:
    photos = [{"title": "Contact randonnée Corse", "image": f"https://x/{i}.jpg"} for i in range(3)]
    photos.append({"title": "Mouflons de Bavella", "image": "https://x/m.jpg"})
    out, notes = curate({"articles": [], "photos": photos}, "https://ex.fr")
    assert [p["title"] for p in out["photos"]] == ["", "", "", "Mouflons de Bavella"]
    assert any("titre" in n for n in notes)


def test_generic_place_dropped_next_to_real_places() -> None:
    out, _ = curate({"places": [{"title": "Nous trouver"}, {"title": "Bavella"}]}, "https://ex.fr")
    assert [p["title"] for p in out["places"]] == ["Bavella"]


def test_ai_welcome_takes_the_first_gallery_photo() -> None:
    poster = "https://www.universita.corsica/wp-content/uploads/visuel-web_RDV-Orientation-01.jpg"
    photo = "https://www.universita.corsica/wp-content/uploads/corte-vue-aerienne.jpg"
    contents = {"articles": [_a("Bienvenue", "https://ex.fr", poster, "ai_generated"), _a("Salon", "https://ex.fr/s", poster)],
                "photos": [{"image": "https://i.ytimg.com/vi/a/hqdefault.jpg"}, {"image": photo},
                           {"image": "https://ex.fr/2.jpg"}, {"image": "https://ex.fr/3.jpg"}]}
    out, notes = curate(contents, "https://ex.fr")
    assert item_image(out["articles"][0]) == photo
    assert item_image(out["articles"][1]) == poster  # contenu collecté : son image d'origine reste
    assert any("bienvenue" in n for n in notes)


def test_ai_welcome_badge_present_in_gallery_is_still_replaced() -> None:
    badge = "https://ex.fr/transf/dimension=4096x4096:format=png/image.png"
    contents = {"articles": [_a("Bienvenue", "https://ex.fr", badge, "ai_generated")],
                "photos": [{"image": badge}, {"image": "https://ex.fr/guide.jpg"}, {"image": "https://ex.fr/3.jpg"}]}
    out, _ = curate(contents, "https://ex.fr")
    assert item_image(out["articles"][0]) == "https://ex.fr/guide.jpg"
