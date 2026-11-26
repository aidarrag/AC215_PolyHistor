"""Preprocess: mapping AIC records to Artwork, and building a version end to end from a raw snapshot.
Run with `make test` (inside the preprocess container). No network: images are not downloaded."""

import json

import pandas as pd
import pytest
from src.main import clean_html, main, map_aic_record

AIC_RECORD = {
    "id": 20684,
    "title": "Paris Street; Rainy Day",
    "artist_title": "Gustave Caillebotte",
    "date_display": "1877",
    "date_start": 1877,
    "date_end": 1877,
    "medium_display": "Oil on canvas",
    "subject_titles": ["umbrellas", "rain"],
    "theme_titles": ["rain", "urban life"],
    "description": "<p>A <em>busy</em> intersection&nbsp;in Paris.</p>",
    "image_id": "abc-123",
}


def test_clean_html_strips_tags_and_entities():
    assert clean_html("<p>A <em>busy</em> intersection&nbsp;in Paris.</p>") == "A busy intersection in Paris."
    assert clean_html("") is None
    assert clean_html("<p> </p>") is None


def test_map_aic_record():
    a = map_aic_record(AIC_RECORD, "data-v1")
    assert a.artwork_id == "aic:20684"
    assert a.artist == "Gustave Caillebotte"
    assert a.subjects == ["rain", "umbrellas", "urban life"]  # subjects + themes, deduplicated and sorted
    assert a.description == "A busy intersection in Paris."
    assert "abc-123" in a.image_url and a.image_local_path == "images/20684.jpg"
    assert a.source_url == "https://www.artic.edu/artworks/20684"
    assert a.dataset_version == "data-v1"


def test_map_aic_record_without_image_or_title():
    a = map_aic_record({"id": 1}, "data-v1")
    assert a.title == "Untitled"
    assert a.image_url is None and a.image_local_path is None


@pytest.fixture
def raw_snapshot(tmp_path, monkeypatch):
    """A raw fixture snapshot with two records, in a temporary data folder."""
    data = tmp_path / "data"
    snap = data / "raw" / "fixture" / "2026-01-01"
    snap.mkdir(parents=True)
    a = map_aic_record(AIC_RECORD, "fixture").model_dump()
    b = map_aic_record({"id": 2, "title": "Second"}, "fixture").model_dump()
    (snap / "records.jsonl").write_text(json.dumps(a) + "\n" + json.dumps(b) + "\n")
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("DOWNLOAD_IMAGES", "0")
    monkeypatch.delenv("FORCE_REBUILD", raising=False)
    return data


def test_builds_catalog_and_manifest(raw_snapshot, monkeypatch):
    monkeypatch.setenv("INGEST_MODE", "fixture")
    monkeypatch.setenv("DATA_VERSION", "fixture")
    main()
    out = raw_snapshot / "processed" / "fixture"
    catalog = pd.read_parquet(out / "artworks.parquet")
    assert list(catalog["artwork_id"]) == ["aic:20684", "aic:2"]
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["records"] == 2 and manifest["source"] == "fixture" and manifest["raw_snapshot"] == "2026-01-01"
    assert len(manifest["catalog_sha256"]) == 64


def test_refuses_to_build_a_real_version_from_the_fixture(raw_snapshot, monkeypatch):
    monkeypatch.setenv("INGEST_MODE", "fixture")
    monkeypatch.setenv("DATA_VERSION", "data-v1")
    with pytest.raises(SystemExit, match="only builds DATA_VERSION=fixture"):
        main()


def test_the_fixtures_committed_images_are_used_before_any_download(raw_snapshot, monkeypatch, tmp_path):
    """make fixture and CI take the fixture's images from fixtures/images/ (AIC's server refuses cloud machines)."""
    fixtures = tmp_path / "fixtures"
    (fixtures / "images").mkdir(parents=True)
    (fixtures / "images" / "20684.jpg").write_bytes(b"jpeg")
    monkeypatch.setenv("FIXTURES_PATH", str(fixtures / "artworks_sample.jsonl"))
    monkeypatch.setenv("INGEST_MODE", "fixture")
    monkeypatch.setenv("DATA_VERSION", "fixture")
    monkeypatch.setenv("DOWNLOAD_IMAGES", "1")
    downloads = []
    monkeypatch.setattr("src.main.download_images", lambda artworks: downloads.append(artworks) or 0)
    main()
    assert (raw_snapshot / "processed" / "fixture" / "images" / "20684.jpg").read_bytes() == b"jpeg"
    assert downloads, "what the fixture lacks is still downloaded (the download skips files already there)"
