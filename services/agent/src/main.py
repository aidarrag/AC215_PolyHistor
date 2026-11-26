"""PolyHistor agent service: a brief in, a concept graph and an exhibit out. Owner: Moksha.

Endpoints
  POST /exhibits/jobs        ExhibitRequest -> {id}: the run starts in the background (src/jobs.py)
  GET  /exhibits/jobs/{id}   its status, progress so far, and the ExhibitResponse when done (the page polls this)
  POST /exhibits/refine/jobs RefineRequest -> {id}: only the curator again, with the user's feedback (~40 s)
  POST /exhibits             ExhibitRequest -> ExhibitResponse in one request (make exhibit, scripts, tests)
  GET  /lenses     the lenses available (one per prompt file in src/prompts/)
  GET  /health     model, lenses, where the tools are

The lenses' tools (src/tools.py) call the API (API_URL). Through the web page's address it is
http://localhost:3000/agent/... (nginx); directly, http://localhost:8002/docs.
"""

from fastapi import FastAPI, HTTPException
from polyhistor_schema import ExhibitRequest, ExhibitResponse, RefineRequest
from polyhistor_schema.logging import log

from src import jobs, llm
from src.fake import fake_lenses
from src.lens import available_lenses
from src.orchestrator import build_exhibit, refine
from src.tools import API_URL

app = FastAPI(title="PolyHistor agents", version="0.1.0")
FAKE = fake_lenses(available_lenses())  # AGENT_FAKE: lenses that answer from the fixture, no model, no tools
log(
    "agent",
    "READY",
    f"lenses: {', '.join(available_lenses())} · model {llm.MODEL} · tools call the API at {API_URL}"
    + ("" if llm.WEB_SEARCH else " · web search off")
    + (f" · FAKE lenses: {', '.join(sorted(FAKE))} (AGENT_FAKE)" if FAKE else ""),
)


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "model": llm.MODEL,
        "lenses": available_lenses(),
        "fake_lenses": sorted(FAKE),
        "api_url": API_URL,
        "web_search": llm.WEB_SEARCH,
    }


@app.get("/lenses")
def lenses() -> list[str]:
    return available_lenses()


def check_request(req: ExhibitRequest, route: str) -> None:
    """Refuse at once what would only fail later: unknown lenses, or real lenses without an API key."""
    log(
        "agent",
        "REQUEST",
        f'{route} "{req.brief}" · lenses {", ".join(req.lenses or available_lenses())} · exhibit of {req.exhibit_size}',
    )
    unknown = sorted(set(req.lenses or []) - set(available_lenses()))
    if unknown:
        raise HTTPException(
            status_code=422, detail=f"unknown lens {', '.join(unknown)}; available: {', '.join(available_lenses())}"
        )
    if not set(req.lenses or available_lenses()) <= FAKE:  # a real lens runs: the key is needed
        try:
            llm.client()
        except RuntimeError as err:  # no API key
            raise HTTPException(status_code=503, detail=str(err)) from err


@app.post("/exhibits/jobs")
async def start_job(req: ExhibitRequest) -> dict:
    check_request(req, "POST /exhibits/jobs")
    return {"id": jobs.start(req.brief, lambda progress: build_exhibit(req, progress=progress)).id}


@app.post("/exhibits/refine/jobs")
async def start_refine(req: RefineRequest) -> dict:
    log(
        "agent",
        "REQUEST",
        f'POST /exhibits/refine/jobs "{req.exhibit.brief}" · "{req.feedback}" · {len(req.keep)} kept',
    )
    try:
        llm.client()
    except RuntimeError as err:  # no API key: the curator needs one
        raise HTTPException(status_code=503, detail=str(err)) from err
    return {"id": jobs.start(req.exhibit.brief, lambda progress: refine(req, progress=progress)).id}


@app.get("/exhibits/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    if job_id not in jobs.JOBS:
        raise HTTPException(status_code=404, detail="no such job (the agent may have restarted): generate again")
    return jobs.JOBS[job_id].view()


@app.post("/exhibits", response_model=ExhibitResponse)
async def exhibits(req: ExhibitRequest) -> ExhibitResponse:
    check_request(req, "POST /exhibits")
    try:
        return await build_exhibit(req)
    except ValueError as err:  # unknown lens
        raise HTTPException(status_code=422, detail=str(err)) from err
    except RuntimeError as err:  # every lens failed
        raise HTTPException(status_code=502, detail=str(err)) from err
