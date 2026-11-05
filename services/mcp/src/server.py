"""MCP server: the tools the lens agents use, over the Model Context Protocol. Owner: Moksha.

Every tool is a thin wrapper around the API (API_URL, http://api:8000 in compose): the API holds the catalog, the tags,
the models and the indexes, so this container stays small and never loads a model. Any MCP client can use these tools:
the agent service, or Claude Desktop / Claude Code for trying them by hand (http://localhost:8003/mcp).

Tools
  search_paintings   fuzzy search by meaning: catalog text (bge), the image itself (CLIP), or both
  find_paintings     exact lookups: artist, title, style, tag, years (when the agent knows what it wants)
  get_painting       one painting in full: catalog record, LLM tags, and the image itself (so the agent can look)
  similar_paintings  paintings that look like a given one (CLIP image vectors)

Results are compact JSON: the agent reads every token, so only what helps it decide is included.

Run:  docker compose up mcp     (streamable HTTP on port 8000 inside the network; MCP endpoint /mcp)
Kyle: a web-search tool goes here too (one more @mcp.tool), or the agent enables Anthropic's own web search
      (AGENT_WEB_SEARCH=1, services/agent/src/llm.py). Pick one.
"""

import io
import json
import logging
import os

import httpx
from mcp.server.fastmcp import FastMCP, Image
from PIL import Image as PILImage

from polyhistor_schema.logging import log

API_URL = os.environ.get("API_URL", "http://api:8000")
MATCHED_TEXT_CHARS = 400   # a search hit's matching passage, cut to this length
IMAGE_MAX_SIDE = 512       # images sent to the agent: enough to see the painting, few tokens

mcp = FastMCP(
    "polyhistor",
    instructions="Tools for finding paintings in the PolyHistor collection (Art Institute of Chicago, public domain) "
                 "and reading them in full. Every painting has an artwork_id such as \"aic:20684\".",
    host="0.0.0.0", port=8000, stateless_http=True, json_response=True,
    log_level="WARNING",   # our own TOOL lines say what happened; the libraries' per-request lines are noise
)
logging.getLogger("httpx").setLevel(logging.WARNING)

_client: httpx.AsyncClient | None = None


def api() -> httpx.AsyncClient:
    """One HTTP client for every tool call (tests replace it with set_api_client)."""
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=API_URL, timeout=60)
    return _client


def set_api_client(client: httpx.AsyncClient) -> None:
    global _client
    _client = client


async def _get(path: str, **params) -> dict | list:
    response = await api().get(path, params={k: v for k, v in params.items() if v is not None})
    _raise_for_status(response)
    return response.json()


def _raise_for_status(response: httpx.Response) -> None:
    """The API's own error message goes back to the agent as the tool's error, so it can correct itself."""
    if response.is_error:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise ValueError(f"API {response.status_code}: {detail}")


def _id(artwork_id: str) -> str:
    """Agents sometimes drop the source prefix ("20684" for "aic:20684"); accept that rather than fail the call."""
    return artwork_id if ":" in artwork_id else f"aic:{artwork_id}"


def _hit(result: dict) -> dict:
    """A search result as the agent sees it."""
    a = result["artwork"]
    hit = {"artwork_id": a["artwork_id"], "title": a["title"], "artist": a.get("artist"),
           "date": a.get("date_display"), "score": result["score"], "found_by": result["found_by"]}
    if result.get("matched_text"):
        hit["matched_text"] = result["matched_text"][:MATCHED_TEXT_CHARS]
    return hit


def _tags(tags: dict | None) -> dict | None:
    if not tags:
        return None
    keep = ("themes", "subjects", "context", "place", "period", "mood", "object_type", "basis")
    return {k: tags[k] for k in keep if tags.get(k)}


@mcp.tool(structured_output=False)
async def search_paintings(query: str, mode: str = "combined", top_k: int = 15,
                           date_from: int | None = None, date_to: int | None = None) -> str:
    """Search the collection by meaning. Use it for themes and ideas ("crowds on a boulevard at night").

    mode: "text" compares the query with each painting's catalog description (good for subjects, stories, context);
    "image" compares it with what the painting looks like (good for visual qualities: light, colour, composition,
    what is depicted); "combined" (default) runs both and ranks paintings both agree on first.
    date_from / date_to filter on the year the painting was started. Returns the best matches, best first, with the
    passage of the description that matched (text and combined modes).
    """
    body = {"query": query, "mode": mode, "top_k": top_k,
            "filters": {"date_from": date_from, "date_to": date_to}}
    response = await api().post("/search", json=body)
    _raise_for_status(response)
    hits = [_hit(r) for r in response.json()]
    log("mcp", "TOOL", f'search_paintings "{query}" · {mode} · top {top_k} -> {len(hits)} paintings')
    return json.dumps(hits, ensure_ascii=False)


@mcp.tool(structured_output=False)
async def find_paintings(artist: str | None = None, title: str | None = None, style: str | None = None,
                         tag: str | None = None, date_from: int | None = None, date_to: int | None = None,
                         limit: int = 20) -> str:
    """Look paintings up exactly, when you know what you want: a specific artist, a title you know, a style, or a tag.

    Every filter you give must match (case-insensitive; part of a word is enough: artist="caillebotte").
    tag matches the painting's tags (themes, subjects, context, place, period, mood), e.g. tag="umbrella" or
    tag="industrial". Use this to check whether paintings you already know of are in the collection.
    """
    found = await _get("/artworks", artist=artist, title=title, style=style, tag=tag,
                       date_from=date_from, date_to=date_to, limit=limit)
    out = [{"artwork_id": a["artwork_id"], "title": a["title"], "artist": a.get("artist"),
            "date": a.get("date_display"), "style": a.get("style"), "tags": _tags(a.get("tags"))} for a in found]
    given = {"artist": artist, "title": title, "style": style, "tag": tag, "date_from": date_from, "date_to": date_to}
    log("mcp", "TOOL", "find_paintings " + " ".join(f"{k}={v}" for k, v in given.items() if v is not None)
        + f" -> {len(out)} paintings")
    return json.dumps(out, ensure_ascii=False)


@mcp.tool(structured_output=False)
async def get_painting(artwork_id: str, include_image: bool = True) -> list:
    """Read one painting in full before deciding whether it belongs: its catalog record (title, artist, date,
    medium, place, style, the full catalog description), its tags, and, unless include_image is false, the image
    itself so you can see what it actually shows."""
    artwork_id = _id(artwork_id)
    a = await _get(f"/artworks/{artwork_id}")
    try:
        tags = await _get(f"/artworks/{artwork_id}/tags")
    except ValueError:  # no tags for this painting
        tags = None
    record = {k: a.get(k) for k in ("artwork_id", "title", "artist", "date_display", "medium", "place_of_origin",
                                    "style", "subjects", "description", "source_url", "rights_status")}
    record["tags"] = _tags(tags)
    content: list = [json.dumps(record, ensure_ascii=False)]
    if include_image and a.get("image_local_path"):
        response = await api().get(f"/{a['image_local_path']}")
        if response.is_success:
            content.append(Image(data=_shrink(response.content), format="jpeg"))
        else:
            content.append("(no image available for this painting)")
    log("mcp", "TOOL", f"get_painting {artwork_id}{' with image' if len(content) > 1 else ''}")
    return content


@mcp.tool(structured_output=False)
async def similar_paintings(artwork_id: str, top_k: int = 10) -> str:
    """Paintings that look like this one (compared by their images). Use it to grow a strong find into others
    with a similar look or composition."""
    artwork_id = _id(artwork_id)
    response = await api().get(f"/artworks/{artwork_id}/similar", params={"top_k": top_k})
    _raise_for_status(response)
    hits = [_hit(r) for r in response.json()]
    log("mcp", "TOOL", f"similar_paintings {artwork_id} -> {len(hits)} paintings")
    return json.dumps(hits, ensure_ascii=False)


def _shrink(data: bytes) -> bytes:
    """The image as a JPEG at most IMAGE_MAX_SIDE pixels on its longest side."""
    with PILImage.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        im.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE))
        out = io.BytesIO()
        im.save(out, format="JPEG", quality=85)
        return out.getvalue()


if __name__ == "__main__":
    log("mcp", "READY", f"MCP server on port 8000 (/mcp), tools call the API at {API_URL}")
    mcp.run(transport="streamable-http")
