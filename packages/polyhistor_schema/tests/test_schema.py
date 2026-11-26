"""Shared contracts: the Artwork model, file paths, and the fixture/real-version guard.
Run with `make test` (inside the api container)."""

import numpy as np
import pytest
from polyhistor_schema import Artwork, SearchRequest, paths


def test_artwork_from_a_pandas_row():
    """Parquet rows come back with NaN for missing values and numpy arrays for lists."""
    row = {
        "artwork_id": "aic:1",
        "title": "One",
        "artist": float("nan"),
        "subjects": np.array(["rain", "street"]),
        "source_url": "https://www.artic.edu/artworks/1",
        "dataset_version": "data-v1",
    }
    a = Artwork.from_row(row)
    assert a.artist is None and a.subjects == ["rain", "street"]


def test_search_request_defaults():
    req = SearchRequest(query="rain")
    assert (req.mode, req.top_k, req.filters.date_from, req.filters.date_to) == ("combined", 10, None, None)


def test_paths_follow_data_dir_and_version(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATA_VERSION", "data-v9")
    assert paths.catalog_path() == tmp_path / "processed" / "data-v9" / "artworks.parquet"
    assert paths.index_dir("text") == tmp_path / "indexes" / "data-v9" / "text"


@pytest.mark.parametrize(
    "mode, version, allowed, raw",
    [
        ("fixture", "fixture", True, "fixture"),
        ("aic", "data-v2", True, "aic"),
        ("fixture", "data-v1", False, "fixture"),  # the fixture never becomes a real version
        ("aic", "fixture", False, "aic"),  # real data never goes into the fixture version
    ],
)
def test_fixture_and_real_versions_never_mix(monkeypatch, mode, version, allowed, raw):
    monkeypatch.setenv("INGEST_MODE", mode)
    monkeypatch.setenv("DATA_VERSION", version)
    assert paths.raw_source() == raw
    if allowed:
        paths.check_ingest_mode()
    else:
        with pytest.raises(SystemExit):
            paths.check_ingest_mode()


def test_log_prints_one_readable_line_with_the_data_version(monkeypatch, capsys):
    from polyhistor_schema.logging import log

    monkeypatch.setenv("DATA_VERSION", "data-v1")
    monkeypatch.delenv("LOG_FORMAT", raising=False)
    log("index_images", "BUILT", "1,850 vectors\ndetails: index_meta.json", vectors=1850)
    first, second = capsys.readouterr().out.splitlines()
    assert first.split()[1:5] == ["index-images", "data-v1", "BUILT", "1,850"]
    assert second.strip() == "details: index_meta.json" and second.startswith(" " * 20)  # continuation lines align


def test_log_as_json_keeps_every_field(monkeypatch, capsys):
    import json

    from polyhistor_schema.logging import log

    monkeypatch.setenv("LOG_FORMAT", "json")
    monkeypatch.setenv("DATA_VERSION", "data-v1")
    log("api", "SEARCH", "rain", returned=10)
    line = json.loads(capsys.readouterr().out)
    assert (line["step"], line["dataset_version"], line["event"], line["returned"]) == ("api", "data-v1", "SEARCH", 10)
