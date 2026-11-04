"""PolyHistor agent service: a brief in, a concept graph and an exhibit out. Owner: Moksha.

Endpoints
  POST /exhibits   ExhibitRequest -> ExhibitResponse (runs every lens in parallel: expect 30 s to a few minutes)
  GET  /lenses     the lenses available (one per prompt file in src/prompts/)
  GET  /health     model, lenses, where the tools are

The lenses call the MCP server's tools (MCP_URL), which call the API. Through the web page's address it is
http://localhost:3000/agent/... (nginx); directly, http://localhost:8002/docs.
"""

from fastapi import FastAPI, HTTPException

from polyhistor_schema import ExhibitRequest, ExhibitResponse
from polyhistor_schema.logging import log
from src import llm
from src.lens import available_lenses
from src.orchestrator import build_exhibit
from src.tools import MCP_URL

app = FastAPI(title="PolyHistor agents", version="0.1.0")
log("agent", "READY", f"lenses: {', '.join(available_lenses())} · model {llm.MODEL} · tools at {MCP_URL}"
    + ("" if llm.WEB_SEARCH else " · web search off"))


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "model": llm.MODEL, "lenses": available_lenses(), "mcp_url": MCP_URL,
            "web_search": llm.WEB_SEARCH}


@app.get("/lenses")
def lenses() -> list[str]:
    return available_lenses()


@app.post("/exhibits", response_model=ExhibitResponse)
async def exhibits(req: ExhibitRequest) -> ExhibitResponse:
    log("agent", "REQUEST", f"POST /exhibits \"{req.brief}\" · lenses {', '.join(req.lenses or available_lenses())} "
        f"· exhibit of {req.exhibit_size}")
    try:
        llm.client()
    except RuntimeError as err:          # no API key
        raise HTTPException(status_code=503, detail=str(err))
    try:
        return await build_exhibit(req)
    except ValueError as err:            # unknown lens
        raise HTTPException(status_code=422, detail=str(err))
    except RuntimeError as err:          # every lens failed
        raise HTTPException(status_code=502, detail=str(err))
