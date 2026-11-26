"""WikiArt rows in the catalog (WIKIART_SOURCE, services/preprocess): the CSV joined with desc-v1, mapped to Artwork,
images copied under a prefix that can't collide with the AIC files. Hermetic: a 3-row CSV, two descriptions and
three tiny files in a temporary DATA_DIR."""

import json

import pytest
from src import main as pre


@pytest.fixture
def wikiart(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("DATA_VERSION", "test-v2")
    monkeypatch.setenv("DESC_VERSION", "desc-test")
    raw = data / "raw" / "wikiart"
    (raw / "images").mkdir(parents=True)
    (raw / "imagesinfo.csv").write_text(
        "artist,date,genre,pixelsx,pixelsy,size_bytes,source,style,title,filename\n"
        "Barnett Newman,1955.0,abstract,1,1,1,wikiart,Color Field Painting,Uriel,102257.jpg\n"
        "Gustave Caillebotte,c.1877,cityscape,1,1,1,wikiart,Impressionism,Rue de Paris,20684.jpg\n"
        "Unknown,,,1,1,1,wikiart,,Untitled sketch,7.jpg\n"
    )
    for n in ("102257", "20684", "7"):
        (raw / "images" / f"{n}.jpg").write_bytes(b"\xff\xd8 jpeg-ish " + n.encode())
    desc = data / "descriptions" / "desc-test"
    desc.mkdir(parents=True)
    desc.joinpath("wikiart.jsonl").write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {
                    "artwork_id": "wikiart:102257",
                    "description": "A tall vertical field of colour.",
                    "description_source": "generated",
                    "model": "gemma",
                    "prompt_version": "desc-test",
                    "basis": "image+metadata",
                },
                {
                    "artwork_id": "wikiart:20684",
                    "description": "A wet Paris street.",
                    "description_source": "generated",
                    "model": "gemma",
                    "prompt_version": "desc-test",
                    "basis": "image+metadata",
                },
            ]
        )
        + "\n"
    )
    return data


def test_described_mode_keeps_only_paintings_with_a_description(wikiart, monkeypatch):
    monkeypatch.setenv("WIKIART_SOURCE", "described")
    arts = pre.wikiart_artworks("test-v2")
    assert [a.artwork_id for a in arts] == ["wikiart:102257", "wikiart:20684"]
    a = arts[1]
    assert a.source == "wikiart" and a.title == "Rue de Paris" and a.artist == "Gustave Caillebotte"
    assert a.date_display == "c.1877" and a.date_start == 1877 and a.date_end == 1877
    assert a.style == "Impressionism" and a.subjects == ["cityscape"]
    assert a.description == "A wet Paris street." and a.description_source == "generated"
    assert a.description_license.startswith("generated") and a.image_url is None
    assert a.image_local_path == "images/wikiart-20684.jpg"
    assert a.dataset_version == "test-v2" and a.source_url.startswith("https://")
    assert a.rights_status.startswith("public_domain_by_date")  # 1877
    assert arts[0].rights_status.startswith("unclear"), "1955: not public domain by date"


def test_all_mode_keeps_undescribed_paintings_with_description_none(wikiart, monkeypatch):
    monkeypatch.setenv("WIKIART_SOURCE", "all")
    arts = {a.artwork_id: a for a in pre.wikiart_artworks("test-v2")}
    assert set(arts) == {"wikiart:102257", "wikiart:20684", "wikiart:7"}
    sketch = arts["wikiart:7"]
    assert sketch.description is None and sketch.description_source is None
    assert sketch.date_start is None and sketch.style is None and sketch.subjects == []
    assert sketch.artist == "Unknown"


def test_none_mode_adds_nothing_and_is_the_default(wikiart, monkeypatch):
    monkeypatch.delenv("WIKIART_SOURCE", raising=False)
    assert pre.wikiart_artworks("test-v2") == []


def test_described_mode_without_the_descriptions_says_what_to_pull(wikiart, monkeypatch):
    monkeypatch.setenv("WIKIART_SOURCE", "described")
    monkeypatch.setenv("DESC_VERSION", "desc-missing")
    with pytest.raises(SystemExit, match="make pull-data"):
        pre.wikiart_artworks("test-v2")


def test_images_are_copied_under_the_wikiart_prefix(wikiart, monkeypatch):
    monkeypatch.setenv("WIKIART_SOURCE", "described")
    arts = pre.wikiart_artworks("test-v2")
    assert pre.copy_wikiart_images(arts) == 2
    images = wikiart / "processed" / "test-v2" / "images"
    assert sorted(p.name for p in images.iterdir()) == ["wikiart-102257.jpg", "wikiart-20684.jpg"]
    assert (images / "wikiart-20684.jpg").read_bytes().endswith(b"20684")
    assert pre.copy_wikiart_images(arts) == 2, "a rerun skips files that exist"


def test_year_parsing():
    assert pre.year_of("1955.0") == 1955 and pre.year_of("c.1880") == 1880 and pre.year_of("1884-86") == 1884
    assert pre.year_of("") is None and pre.year_of(None) is None and pre.year_of("unknown") is None
    assert pre.date_display("1955.0") == "1955" and pre.date_display("") is None


def test_aic_rows_get_description_source_catalog():
    art = pre.to_artwork({"id": 1, "title": "T", "description": "<p>Curator text</p>"}, "test-v2")
    assert art.description == "Curator text" and art.description_source == "catalog"
    assert pre.to_artwork({"id": 2, "title": "No text"}, "test-v2").description_source is None


def test_aic_images_are_reused_from_another_built_version(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("DATA_VERSION", "test-v2")
    old = data / "processed" / "test-v1" / "images"
    old.mkdir(parents=True)
    (old / "5.jpg").write_bytes(b"five")
    arts = [
        pre.to_artwork({"id": 5, "title": "Has one", "image_id": "x"}, "test-v2"),
        pre.to_artwork({"id": 6, "title": "Needs download", "image_id": "y"}, "test-v2"),
    ]
    assert pre.reuse_images(arts) == 1
    assert (data / "processed" / "test-v2" / "images" / "5.jpg").read_bytes() == b"five"
    assert not (data / "processed" / "test-v2" / "images" / "6.jpg").exists()
    assert pre.reuse_images(arts) == 0, "already there: nothing copied twice"
