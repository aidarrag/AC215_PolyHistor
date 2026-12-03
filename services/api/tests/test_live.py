"""The deployed API, on its real URL: the lecture's point that a completed build is not proof the app works.

These are system tests (they need a running service and real data), so they are skipped unless API_URL is set:

    API_URL=https://polyhistor-api-....run.app make test-api-live          # the Cloud Run service
    API_URL=http://localhost:8000 make test-api-live                        # the compose API

The usual `make test-api` never runs them (same pattern as the course's skipif(not is_api_running()))."""

import os

import httpx
import pytest

API_URL = os.environ.get("API_URL", "").rstrip("/")
# system: make test excludes these (-m "not system"); make test-api-live selects them (-m system)
pytestmark = [
    pytest.mark.system,
    pytest.mark.skipif(not API_URL, reason="API_URL not set: these tests need a running API"),
]


@pytest.fixture(scope="module")
def api():
    # The first request may be a cold start (models into memory, text index restored): give it two minutes
    with httpx.Client(base_url=API_URL, timeout=120) as client:
        yield client


def test_health_names_the_data_version(api):
    body = api.get("/health").raise_for_status().json()
    assert body["status"] == "ok"
    assert body["catalog_size"] > 0
    assert body["versions"]["dataset_version"]


def test_search_returns_paintings_with_records(api):
    body = api.post("/search", json={"query": "crowds on a boulevard at night", "mode": "combined", "top_k": 5})
    results = body.raise_for_status().json()
    assert 1 <= len(results) <= 5
    for r in results:
        assert r["artwork_id"] and r["artwork"]["title"] and r["found_by"]
    assert results == sorted(results, key=lambda r: -r["score"]), "best first"


def test_text_and_image_modes_both_answer(api):
    for mode in ("text", "image"):
        results = (
            api.post("/search", json={"query": "a woman reading by a window", "mode": mode, "top_k": 3})
            .raise_for_status()
            .json()
        )
        assert results, f"{mode} search returned nothing"
        assert all(mode in r["found_by"] for r in results)


def test_a_record_and_its_image_are_served(api):
    first = api.post("/search", json={"query": "landscape", "mode": "text", "top_k": 1}).raise_for_status().json()[0]
    record = api.get(f"/artworks/{first['artwork_id']}").raise_for_status().json()
    assert record["artwork_id"] == first["artwork_id"]
    if record.get("image_local_path"):
        image = api.get(f"/{record['image_local_path']}")
        assert image.status_code == 200 and image.headers["content-type"].startswith("image/")


def test_date_filter_is_respected(api):
    results = (
        api.post(
            "/search",
            json={"query": "portrait", "mode": "text", "top_k": 5, "filters": {"date_from": 1850, "date_to": 1900}},
        )
        .raise_for_status()
        .json()
    )
    for r in results:
        start = r["artwork"].get("date_start")
        assert start is None or 1850 <= start <= 1900


# ---- search quality: the right painting, not just a well-formed answer ----------------------------------------------
# The tests above check the shape of a search result. These check its meaning: on the 50-painting fixture, a query
# that describes one painting in other words must find it in the top 5. Text and image search are checked separately,
# so a broken text index can't hide behind a working image index (combined search merges both). The queries avoid
# the titles' own words. They only hold on the fixture, so they are skipped on any other dataset (e.g. Cloud Run).
GOLDEN = [
    ("text", "people with umbrellas walking down a wet city street", "aic:20684"),  # Caillebotte, Paris Street
    ("text", "a steam train pulling into a railway station", "aic:16571"),  # Monet, Gare Saint-Lazare
    ("text", "the pond in the painter's garden at Giverny", "aic:16568"),  # Monet, Water Lilies
    ("image", "a rainy street with umbrellas", "aic:20684"),
    ("image", "flowers floating on a pond", "aic:16568"),
    ("image", "a small bedroom with a bed, two chairs and a window", "aic:28560"),  # van Gogh, The Bedroom
    ("image", "an abstract grid of black lines and coloured squares", "aic:109819"),  # Mondrian
]


@pytest.mark.parametrize("mode, query, expected", GOLDEN, ids=[f"{m}: {q}" for m, q, _ in GOLDEN])
def test_search_finds_the_painting_a_query_describes(api, mode, query, expected):
    if api.get("/health").raise_for_status().json()["versions"]["dataset_version"] != "fixture":
        pytest.skip("the expected paintings are the fixture's")
    results = api.post("/search", json={"query": query, "mode": mode, "top_k": 5}).raise_for_status().json()
    found = [r["artwork_id"] for r in results]
    assert expected in found, f"{mode} search for {query!r} missed {expected}; top 5: {found}"
