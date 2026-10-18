"""Ingest: the AIC query it builds, fixture mode, and the guard that keeps the fixture out of real versions.
Run with `make test` (inside the ingest container). No network: AIC is never called."""

import json

import pytest

from src.main import main, pass_query

FIXTURE_LINES = [{"artwork_id": f"aic:{i}", "title": f"Painting {i}"} for i in range(3)]


@pytest.fixture
def env(tmp_path, monkeypatch):
    """An empty data folder and a 3-record fixture, so the test never touches /data."""
    fixture = tmp_path / "fixture.jsonl"
    fixture.write_text("\n".join(json.dumps(r) for r in FIXTURE_LINES) + "\n")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FIXTURES_PATH", str(fixture))
    monkeypatch.setenv("SNAPSHOT_DATE", "2026-01-01")
    monkeypatch.delenv("FORCE_REBUILD", raising=False)
    return tmp_path / "data"


def test_pass_query_splits_paintings_by_description():
    described, undescribed = pass_query("described"), pass_query("undescribed")
    assert {"exists": {"field": "description"}} in described["bool"]["filter"]
    assert described["bool"].get("must_not") is None
    assert undescribed["bool"]["must_not"] == [{"exists": {"field": "description"}}]


def test_pass_query_continues_after_last_saved_id():
    """Keyset pagination: every request asks for ids after the last one saved, never for page 2."""
    query = pass_query("described", after_id=20684)
    assert {"range": {"id": {"gt": 20684}}} in query["bool"]["filter"]


def test_fixture_mode_writes_to_its_own_raw_folder(env, monkeypatch):
    monkeypatch.setenv("INGEST_MODE", "fixture")
    monkeypatch.setenv("DATA_VERSION", "fixture")
    main()
    out = env / "raw" / "fixture" / "2026-01-01" / "records.jsonl"
    assert len(out.read_text().splitlines()) == 3
    assert not (env / "raw" / "aic").exists()  # the DVC-tracked folder stays untouched


def test_fixture_mode_refuses_a_real_version(env, monkeypatch):
    monkeypatch.setenv("INGEST_MODE", "fixture")
    monkeypatch.setenv("DATA_VERSION", "data-v1")
    with pytest.raises(SystemExit, match="only builds DATA_VERSION=fixture"):
        main()


def test_skips_a_version_that_is_already_built(env, monkeypatch):
    monkeypatch.setenv("INGEST_MODE", "fixture")
    monkeypatch.setenv("DATA_VERSION", "fixture")
    manifest = env / "processed" / "fixture" / "manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}")
    main()
    assert not (env / "raw").exists()  # nothing was written
