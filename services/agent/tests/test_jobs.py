"""Exhibit jobs (src/jobs.py): a run in the background that reports its progress, polled through the endpoints."""

import asyncio

from fastapi.testclient import TestClient

from polyhistor_schema import ConceptGraph, ExhibitRequest, ExhibitResponse
from src import jobs

REQ = ExhibitRequest(brief="The modern city")


async def fake_run(progress, req=REQ):
    progress("4 lenses are reading the collection")
    await asyncio.sleep(0.01)
    progress("The visual lens is done: 4 angles, 15 paintings")
    return ExhibitResponse(brief=req.brief, exhibit=["aic:1"], graph=ConceptGraph(themes=[], artwork_ids=["aic:1"], links=[]))


async def failing_run(progress):
    progress("4 lenses are reading the collection")
    raise RuntimeError("every lens failed")


def run_to_end(run):
    async def go():
        job = jobs.start(REQ.brief, run)
        assert job.status == "running"
        while job.status == "running":
            await asyncio.sleep(0.005)
        return job
    return asyncio.run(go())


def test_a_job_reports_its_progress_then_its_exhibit():
    job = run_to_end(fake_run)
    view = job.view()
    assert view["status"] == "done" and view["result"]["exhibit"] == ["aic:1"]
    assert [p["message"] for p in view["progress"]] == ["4 lenses are reading the collection",
                                                        "The visual lens is done: 4 angles, 15 paintings"]


def test_a_failed_job_says_why():
    view = run_to_end(failing_run).view()
    assert view["status"] == "failed" and "every lens failed" in view["error"] and view["result"] is None


def test_endpoints_refuse_unknown_lenses_and_unknown_jobs():
    from src.main import app
    c = TestClient(app)
    assert c.post("/exhibits/jobs", json={"brief": "x", "lenses": ["astrology"]}).status_code == 422
    assert c.get("/exhibits/jobs/nope").status_code == 404
