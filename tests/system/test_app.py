"""The user's flows, end to end, through the page's server (nginx): page -> API, and page -> agents -> exhibit.

Kind: system. Every part is real (nginx, the API on the fixture's indexes, the agent service, the orchestrator and
the rule) except the lenses, which answer from their fixture (AGENT_FAKE=1), so the run needs no key and costs nothing.
"""

import time

BRIEF = "The modern city, 1860-1930"


def run_job(app, path: str, body: dict, limit: float = 120) -> dict:
    """Start a background job the way the page does, then poll it until it finishes. Returns its final view."""
    job_id = app.post(path, json=body).raise_for_status().json()["id"]
    deadline = time.time() + limit
    while time.time() < deadline:
        job = app.get(f"/agent/exhibits/jobs/{job_id}").raise_for_status().json()
        if job["status"] != "running":
            return job
        time.sleep(1)
    raise AssertionError(f"job {job_id} still running after {limit} s: {job['progress']}")


def test_the_page_is_served(app):
    page = app.get("/")
    assert page.status_code == 200
    assert "<title>PolyHistor</title>" in page.text


def test_the_page_reaches_the_api(app):
    health = app.get("/api/health").raise_for_status().json()
    assert health["status"] == "ok" and health["catalog_size"] > 0


def test_a_search_from_the_page_returns_paintings(app):
    results = app.post("/api/search", json={"query": "a city street", "top_k": 5}).raise_for_status().json()
    assert 1 <= len(results) <= 5
    assert all(r["artwork"]["title"] for r in results)


def test_a_brief_becomes_an_exhibit(app):
    """The main flow: a brief in, a job with progress, an exhibit of catalog paintings out."""
    job = run_job(app, "/agent/exhibits/jobs", {"brief": BRIEF, "exhibit_size": 5})
    assert job["status"] == "done", job.get("error")
    assert job["progress"], "the page shows each stage as it finishes"
    exhibit = job["result"]
    assert exhibit["brief"] == BRIEF
    assert len(exhibit["exhibit"]) == 5
    assert set(exhibit["exhibit"]) <= set(exhibit["graph"]["artwork_ids"]), "picked from the candidates"
    assert exhibit["graph"]["themes"] and exhibit["graph"]["links"]
    assert exhibit["curated_by"] == "rule", "no key: the curator is skipped and the rule chooses"
    assert not exhibit["failed_lenses"]
    for artwork_id in exhibit["exhibit"]:  # every painting shown can be opened, as the page does on a click
        record = app.get(f"/api/artworks/{artwork_id}").raise_for_status().json()
        assert record["artwork_id"] == artwork_id


def test_the_graph_the_page_draws_is_consistent_and_its_thumbnails_are_served(app):
    """What js/model.js relies on: every link names a theme and a painting in the pool, every exhibit painting has at
    least one link (so it sits on the graph, not beside it), and each painting's thumbnail comes back through nginx."""
    exhibit = run_job(app, "/agent/exhibits/jobs", {"brief": BRIEF, "exhibit_size": 4})["result"]
    graph = exhibit["graph"]
    themes = {t["theme_id"] for t in graph["themes"]}
    pool = set(graph["artwork_ids"])
    assert all(link["theme_id"] in themes and link["artwork_id"] in pool for link in graph["links"])
    linked = {link["artwork_id"] for link in graph["links"]}
    assert set(exhibit["exhibit"]) <= linked, "a painting in the exhibit always has a theme to hang from"
    assert all(link["evidence"] for link in graph["links"]), "every link carries evidence (grounded / web / inferred)"
    for artwork_id in exhibit["exhibit"]:
        source, n = artwork_id.split(":", 1)
        image = app.get(f"/api/images/{'' if source == 'aic' else source + '-'}{n}.jpg")  # the page's imageUrl rule
        assert image.status_code == 200 and image.headers["content-type"].startswith("image/")


def test_an_unknown_job_is_a_clear_error(app):
    response = app.get("/agent/exhibits/jobs/no-such-job")
    assert response.status_code == 404
    assert "generate again" in response.json()["detail"]


def test_refining_without_a_key_is_refused_with_a_reason(app):
    """Refine runs the curator (a real model): with no key the page gets a 503 and a message, not a hang."""
    exhibit = run_job(app, "/agent/exhibits/jobs", {"brief": BRIEF, "exhibit_size": 3})["result"]
    response = app.post("/agent/exhibits/refine/jobs", json={"exhibit": exhibit, "feedback": "more night scenes"})
    assert response.status_code == 503
    assert response.json()["detail"]


def test_a_bad_request_is_refused(app):
    assert app.post("/agent/exhibits/jobs", json={"brief": ""}).status_code == 422
    assert app.post("/agent/exhibits/jobs", json={"brief": BRIEF, "lenses": ["no-such-lens"]}).status_code == 422
