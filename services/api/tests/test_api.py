"""API: endpoints, request validation, and what happens without built indexes.
Run with `make test` (inside the api container). Uses a 3-painting catalog in a temporary folder, never /data."""

import json
import os

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from polyhistor_schema import Artwork


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """Start the API on a tiny catalog with no indexes (DATA_VERSION=test in a temporary DATA_DIR)."""
    data = tmp_path_factory.mktemp("data")
    os.environ.update(DATA_DIR=str(data), DATA_VERSION="test", CHROMA_HOST="localhost", CHROMA_PORT="1")
    with open(os.environ.get("FIXTURES_PATH", "/repo/fixtures/artworks_sample.jsonl")) as f:
        rows = [Artwork(**{**json.loads(line), "dataset_version": "test"}).model_dump() for line in list(f)[:3]]
    catalog = data / "processed" / "test" / "artworks.parquet"
    catalog.parent.mkdir(parents=True)
    pd.DataFrame(rows).to_parquet(catalog, index=False)
    (catalog.parent / "images").mkdir()
    (catalog.parent / "images" / "1.jpg").write_bytes(b"\xff\xd8 not really a jpeg")
    # Tags for the first painting only, plus one for a painting that isn't in the catalog (ignored)
    tags = data / "tags" / "tags-v2c" / "aic-test.jsonl"
    tags.parent.mkdir(parents=True)
    tags.write_text(
        "\n".join(
            json.dumps(t)
            for t in [
                {
                    "artwork_id": rows[0]["artwork_id"],
                    "themes": ["urban modernity"],
                    "subjects": ["umbrellas"],
                    "basis": "image+metadata",
                    "prompt_version": "tags-v2c",
                },
                {"artwork_id": "aic:not-in-catalog", "themes": ["urban modernity"]},
            ]
        )
    )

    from src.main import app  # imported only now: the API loads the catalog at import time

    return TestClient(app), rows


def test_health_reports_catalog_and_versions(client):
    c, rows = client
    body = c.get("/health").json()
    assert body["status"] == "ok" and body["catalog_size"] == len(rows)
    assert body["versions"]["dataset_version"] == "test"


def test_get_artwork(client):
    c, rows = client
    assert c.get(f"/artworks/{rows[0]['artwork_id']}").json()["title"] == rows[0]["title"]
    assert c.get("/artworks/aic:does-not-exist").status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"query": ""},  # empty brief
        {"query": "rain", "top_k": 500},  # top_k is 1 to 50
        {"query": "rain", "mode": "video"},  # mode is text, image or combined
        {"top_k": 5},  # query is required
    ],
)
def test_search_rejects_bad_requests(client, body):
    assert client[0].post("/search", json=body).status_code == 422


def test_search_without_built_indexes_answers_503(client):
    response = client[0].post("/search", json={"query": "rainy Paris street"})
    assert response.status_code == 503
    assert "No image index built" in response.json()["detail"]


def test_tags_are_loaded_for_catalog_paintings_only(client):
    c, rows = client
    assert c.get(f"/artworks/{rows[0]['artwork_id']}/tags").json()["themes"] == ["urban modernity"]
    assert c.get(f"/artworks/{rows[1]['artwork_id']}/tags").status_code == 404
    assert c.get("/artworks/aic:not-in-catalog/tags").status_code == 404


def test_find_artworks_by_field_and_tag(client):
    c, rows = client
    by_artist = c.get("/artworks", params={"artist": rows[0]["artist"][:4].lower()}).json()
    assert rows[0]["artwork_id"] in [a["artwork_id"] for a in by_artist]
    by_tag = c.get("/artworks", params={"tag": "MODERNITY"}).json()
    assert [a["artwork_id"] for a in by_tag] == [rows[0]["artwork_id"]]
    assert by_tag[0]["tags"]["subjects"] == ["umbrellas"]
    assert c.get("/artworks", params={"tag": "no such tag anywhere"}).json() == []
    assert c.get("/artworks").status_code == 422  # at least one filter


def test_similar_without_built_index_answers_503(client):
    c, rows = client
    assert c.get(f"/artworks/{rows[0]['artwork_id']}/similar").status_code == 503
    assert c.get("/artworks/aic:does-not-exist/similar").status_code == 404


def test_neighbours_without_built_index_answers_503(client):
    c, rows = client
    response = c.post("/artworks/neighbours", json={"artwork_ids": [r["artwork_id"] for r in rows], "k": 2})
    assert response.status_code == 503
    assert c.post("/artworks/neighbours", json={"artwork_ids": [], "k": 99}).status_code == 422


def test_serves_dataset_images(client):
    c, _ = client
    assert c.get("/images/1.jpg").status_code == 200
    assert c.get("/images/missing.jpg").status_code == 404
