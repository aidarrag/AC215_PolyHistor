"""The agents' tools: plain Python functions that call the API (API_URL, http://api:8000 in compose). Owner: Moksha
(search_wikipedia: Kyle).

    async with Tools.connect() as tools:
        tools.definitions()                         # what Claude sees: each tool's name, description and parameters
        await tools.call("find_paintings", {...})   # -> content blocks for a tool_result, and whether it failed

How Claude knows its tools: every request carries a `tools` list (src/lens.py), built here from each function's name,
docstring (the description Claude reads: say what the tool does and when to use it) and signature (its parameters).
Claude answers with tool_use {name, input}; call() runs the function and returns its result as Claude content blocks
(text, or an image Claude can look at). An error (an unknown painting, the API or Wikipedia down) goes back to Claude
as the tool's error message, so it can correct itself.

Adding a tool: one more `@tool` async function below, returning a JSON string (or a list of content blocks). Tools only
the orchestrator uses are listed in src/lens.py ORCHESTRATOR_TOOLS, so the lenses don't see them.

The tools used to live in a separate MCP server (services/mcp). They moved here: the MCP layer added a container and a
network hop and gave nothing the agent used (docs/decisions.md).

Tools
  search_paintings   fuzzy search by meaning: catalog text (bge), the image itself (CLIP), or both
  find_paintings     exact lookups: artist, title, style, tag, years (when the agent knows what it wants)
  get_painting       one painting in full: catalog record, LLM tags, and always the image (so the agent looks)
  similar_paintings  paintings that look like a given one (CLIP image vectors)
  search_wikipedia   background research on Wikipedia: artists, movements, events, places (Kyle; the one tool that
                     doesn't call our API)
  get_cards          several paintings as the curator sees them: record and a small image  } for the orchestrator
  image_neighbours   which of a set of paintings look most alike (CLIP)                    } only
"""

import asyncio
import base64
import inspect
import io
import json
import logging
import os
from contextlib import asynccontextmanager

import httpx
from PIL import Image as PILImage
from polyhistor_schema.logging import log
from pydantic import create_model

API_URL = os.environ.get("API_URL", "http://api:8000")
MATCHED_TEXT_CHARS = 400  # a search hit's matching passage, cut to this length
IMAGE_MAX_SIDE = 512  # images sent to the agent: enough to see the painting, few tokens
CARD_IMAGE_SIDE = 320  # the curator's thumbnails: ~100 tokens each (width x height / 750), so 60 cost ~6k tokens
CARD_DESCRIPTION_CHARS = 600

WIKIPEDIA_URL = "https://en.wikipedia.org/w/api.php"
# Wikimedia asks every client to name itself and give a way to reach its owners (a URL or an email address)
WIKIPEDIA_USER_AGENT = "PolyHistor/0.1 (AC215 course project; https://github.com/aidarrag/ac215_project)"
WIKI_SUMMARY_CHARS = 1000  # each article's opening section, cut to about this length
WIKI_MAX_RESULTS = 5
WIKI_CACHE_SIZE = 256  # recent lookups kept in memory: lenses running at once often look up the same topics

logging.getLogger("httpx").setLevel(logging.WARNING)  # our own TOOL lines say what happened

TOOLS: dict = {}


def tool(fn):
    """Register a tool: its name, docstring and signature become what Claude sees."""
    TOOLS[fn.__name__] = fn
    return fn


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
    """Ids carry their collection ("aic:20684", "wikiart:12345"), and the numbers of the two collections overlap, so a
    bare number can't be resolved safely: the agent gets an error that tells it how to fix the call."""
    if ":" not in artwork_id:
        raise ValueError(
            f'"{artwork_id}" has no collection prefix: use the artwork_id exactly as a tool returned it, '
            'e.g. "aic:20684" or "wikiart:12345"'
        )
    return artwork_id


def _hit(result: dict) -> dict:
    """A search result as the agent sees it."""
    a = result["artwork"]
    hit = {
        "artwork_id": a["artwork_id"],
        "title": a["title"],
        "artist": a.get("artist"),
        "date": a.get("date_display"),
        "score": result["score"],
        "found_by": result["found_by"],
    }
    if result.get("matched_text"):
        hit["matched_text"] = result["matched_text"][:MATCHED_TEXT_CHARS]
    return hit


def _tags(tags: dict | None) -> dict | None:
    if not tags:
        return None
    keep = ("themes", "subjects", "context", "place", "period", "mood", "object_type", "basis")
    return {k: tags[k] for k in keep if tags.get(k)}


@tool
async def search_paintings(
    query: str, mode: str = "combined", top_k: int = 15, date_from: int | None = None, date_to: int | None = None
) -> str:
    """Search the collection by meaning. Use it for themes and ideas ("crowds on a boulevard at night").

    mode: "text" compares the query with each painting's catalog description (good for subjects, stories, context);
    "image" compares it with what the painting looks like (good for visual qualities: light, colour, composition,
    what is depicted); "combined" (default) runs both and ranks paintings both agree on first.
    date_from / date_to filter on the year the painting was started. Returns the best matches, best first, with the
    passage of the description that matched (text and combined modes).
    """
    body = {"query": query, "mode": mode, "top_k": top_k, "filters": {"date_from": date_from, "date_to": date_to}}
    response = await api().post("/search", json=body)
    _raise_for_status(response)
    hits = [_hit(r) for r in response.json()]
    log("tools", "TOOL", f'search_paintings "{query}" · {mode} · top {top_k} -> {len(hits)} paintings')
    return json.dumps(hits, ensure_ascii=False)


@tool
async def find_paintings(
    artist: str | None = None,
    title: str | None = None,
    style: str | None = None,
    tag: str | None = None,
    date_from: int | None = None,
    date_to: int | None = None,
    limit: int = 20,
) -> str:
    """Look paintings up exactly, when you know what you want: a specific artist, a title you know, a style, or a tag.

    Every filter you give must match (case-insensitive; part of a word is enough: artist="caillebotte").
    tag matches the painting's tags (themes, subjects, context, place, period, mood), e.g. tag="umbrella" or
    tag="industrial". Use this to check whether paintings you already know of are in the collection.
    """
    found = await _get(
        "/artworks", artist=artist, title=title, style=style, tag=tag, date_from=date_from, date_to=date_to, limit=limit
    )
    out = [
        {
            "artwork_id": a["artwork_id"],
            "title": a["title"],
            "artist": a.get("artist"),
            "date": a.get("date_display"),
            "style": a.get("style"),
            "tags": _tags(a.get("tags")),
        }
        for a in found
    ]
    given = {"artist": artist, "title": title, "style": style, "tag": tag, "date_from": date_from, "date_to": date_to}
    log(
        "tools",
        "TOOL",
        "find_paintings "
        + " ".join(f"{k}={v}" for k, v in given.items() if v is not None)
        + f" -> {len(out)} paintings",
    )
    return json.dumps(out, ensure_ascii=False)


@tool
async def get_painting(artwork_id: str) -> list:
    """Read one painting in full before deciding whether it belongs: its catalog record (title, artist, date,
    medium, place, style, the full description), its tags, and the image itself, so you can see what it actually
    shows. Always look at the image. description_source says who wrote the description: "catalog" (a museum curator)
    or "generated" (a model, from the image and metadata: cite it as `generated` evidence, not `catalog`)."""
    artwork_id = _id(artwork_id)
    a = await _get(f"/artworks/{artwork_id}")
    try:
        tags = await _get(f"/artworks/{artwork_id}/tags")
    except ValueError:  # no tags for this painting
        tags = None
    record = {
        k: a.get(k)
        for k in (
            "artwork_id",
            "title",
            "artist",
            "date_display",
            "medium",
            "place_of_origin",
            "style",
            "subjects",
            "description",
            "description_source",
            "source_url",
            "rights_status",
        )
    }
    record["tags"] = _tags(tags)
    content: list = [json.dumps(record, ensure_ascii=False)]
    if a.get("image_local_path"):
        response = await api().get(f"/{a['image_local_path']}")
        if response.is_success:
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": base64.b64encode(_shrink(response.content)).decode(),
                    },
                }
            )
        else:
            content.append("(no image available for this painting)")
    log("tools", "TOOL", f"get_painting {artwork_id}{' with image' if len(content) > 1 else ''}")
    return content


@tool
async def similar_paintings(artwork_id: str, top_k: int = 10) -> str:
    """Paintings that look like this one (compared by their images). Use it to grow a strong find into others
    with a similar look or composition."""
    artwork_id = _id(artwork_id)
    response = await api().get(f"/artworks/{artwork_id}/similar", params={"top_k": top_k})
    _raise_for_status(response)
    hits = [_hit(r) for r in response.json()]
    log("tools", "TOOL", f"similar_paintings {artwork_id} -> {len(hits)} paintings")
    return json.dumps(hits, ensure_ascii=False)


# ---------------------------------------------------------------------------- orchestrator-only tools
@tool
async def image_neighbours(artwork_ids: list[str], k: int = 3) -> str:
    """For each of these paintings, the k others *among them* whose images look most alike (CLIP cosine similarity):
    {"aic:1": [["aic:2", 0.91], ...], ...}. Paintings without an image vector are left out."""
    response = await api().post("/artworks/neighbours", json={"artwork_ids": artwork_ids, "k": k})
    _raise_for_status(response)
    neighbours = response.json()
    log("tools", "TOOL", f"image_neighbours {len(artwork_ids)} paintings, k={k} -> {len(neighbours)} with neighbours")
    return json.dumps(neighbours, ensure_ascii=False)


@tool
async def get_cards(artwork_ids: list[str]) -> list:
    """Several paintings as the curator sees them, in order: for each, its record (title, artist, date, style, medium,
    the description cut to a few sentences and who wrote it) as text, then a small image."""
    ids = [a for a in dict.fromkeys(artwork_ids) if ":" in a][:100]

    async def one(artwork_id: str) -> list:
        try:
            a = await _get(f"/artworks/{artwork_id}")
        except ValueError:
            return []
        description = _cut(a.get("description") or "", CARD_DESCRIPTION_CHARS)
        card = {
            "artwork_id": a["artwork_id"],
            "title": a["title"],
            "artist": a.get("artist"),
            "date": a.get("date_display"),
            "style": a.get("style"),
            "medium": a.get("medium"),
            "description": description or None,
            "description_by": "a museum curator"
            if a.get("description_source") == "catalog"
            else "a model"
            if a.get("description_source") == "generated"
            else None,
        }
        content: list = [json.dumps({k: v for k, v in card.items() if v}, ensure_ascii=False)]
        if a.get("image_local_path"):
            response = await api().get(f"/{a['image_local_path']}")
            if response.is_success:
                content.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/jpeg",
                            "data": base64.b64encode(_shrink(response.content, CARD_IMAGE_SIDE)).decode(),
                        },
                    }
                )
        return content

    cards = await asyncio.gather(*(one(a) for a in ids))
    log(
        "tools",
        "TOOL",
        f"get_cards {len(ids)} paintings -> {sum(1 for c in cards if c)} cards, "
        f"{sum(len(c) - 1 for c in cards if c)} images",
    )
    return [x for c in cards for x in c]


_wiki_client: httpx.AsyncClient | None = None
_wiki_cache: dict[tuple[str, int], list[dict]] = {}


def wikipedia() -> httpx.AsyncClient:
    """A separate client for Wikipedia (another site, so another base URL; tests replace it with set_wiki_client)."""
    global _wiki_client
    if _wiki_client is None:
        _wiki_client = httpx.AsyncClient(timeout=10, headers={"User-Agent": WIKIPEDIA_USER_AGENT})
    return _wiki_client


def set_wiki_client(client: httpx.AsyncClient) -> None:
    global _wiki_client
    _wiki_client = client
    _wiki_cache.clear()


@tool
async def search_wikipedia(query: str, max_results: int = 3) -> str:
    """Look up background on Wikipedia: artists, art movements, historical events, places, literary works, famous
    paintings. Use it to learn names, dates and terms you can then search the collection with (find_paintings,
    search_paintings), and as evidence: cite an article's url as `web` evidence.

    Use short, specific queries (a name or a topic, e.g. "Haussmann's renovation of Paris"), not the whole brief:
    Wikipedia's search matches words, not meaning. Returns up to max_results articles (at most 5), best match first,
    each with a one-line description and the opening of the article. This searches Wikipedia, not our collection:
    it never returns paintings you can link.
    """
    max_results = min(max(max_results, 1), WIKI_MAX_RESULTS)
    key = (query.strip().lower(), max_results)
    if key not in _wiki_cache:
        _wiki_cache[key] = await _wikipedia_articles(query, max_results)
        if len(_wiki_cache) > WIKI_CACHE_SIZE:
            _wiki_cache.pop(next(iter(_wiki_cache)))  # forget the oldest lookup
    articles = _wiki_cache[key]
    log(
        "tools",
        "TOOL",
        f'search_wikipedia "{query}" -> {len(articles)} articles'
        + (f": {', '.join(a['title'] for a in articles)}" if articles else ""),
    )
    return json.dumps(articles, ensure_ascii=False)


async def _wikipedia_articles(query: str, max_results: int) -> list[dict]:
    """One request does both the search and each found article's opening section, description and URL."""
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "redirects": 1,
        "generator": "search",
        "gsrsearch": query,
        "gsrlimit": max_results,
        "prop": "extracts|description|info",
        "exintro": 1,
        "explaintext": 1,
        "inprop": "url",
    }
    try:
        response = await wikipedia().get(WIKIPEDIA_URL, params=params)
    except httpx.HTTPError as err:
        raise ValueError(f"Wikipedia unavailable ({type(err).__name__}); carry on with the other tools") from err
    if response.is_error:
        raise ValueError(f"Wikipedia {response.status_code}; carry on with the other tools")
    pages = response.json().get("query", {}).get("pages", [])  # no "query" at all when nothing matched
    pages.sort(key=lambda p: p.get("index", 0))  # pages come back unordered; index is the rank
    return [
        {
            "title": p["title"],
            "url": p.get("fullurl"),
            "description": p.get("description"),
            "summary": _cut(p.get("extract") or "", WIKI_SUMMARY_CHARS),
        }
        for p in pages
    ]


def _cut(text: str, limit: int) -> str:
    """The text cut to at most `limit` characters, at the end of a sentence if one is near, else of a word."""
    text = text.strip()
    if len(text) <= limit:
        return text
    head = text[:limit]
    sentence_end = head.rfind(". ")
    if sentence_end > limit // 2:
        return head[: sentence_end + 1]
    return head[: head.rfind(" ")].rstrip(",;:") + " …"


def _shrink(data: bytes, side: int = IMAGE_MAX_SIDE) -> bytes:
    """The image as a JPEG at most `side` pixels on its longest side."""
    with PILImage.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        im.thumbnail((side, side))
        out = io.BytesIO()
        im.save(out, format="JPEG", quality=85)
        return out.getvalue()


# ---------------------------------------------------------------------------- what Claude sees, and running a call
def definition(fn) -> dict:
    """A tool as Claude's `tools` list needs it: name, description (the docstring), input schema (the signature)."""
    params = inspect.signature(fn).parameters
    fields = {n: (p.annotation, ... if p.default is inspect.Parameter.empty else p.default) for n, p in params.items()}
    schema = create_model(fn.__name__, **fields).model_json_schema()
    schema.pop("title", None)
    for prop in schema.get("properties", {}).values():
        prop.pop("title", None)
    return {"name": fn.__name__, "description": inspect.getdoc(fn), "input_schema": schema}


def _content(result) -> list[dict]:
    """A tool's return value as Claude content blocks: a string is text, a list may mix text and images."""
    items = result if isinstance(result, list) else [result]
    return [x if isinstance(x, dict) else {"type": "text", "text": str(x)} for x in items]


class Tools:
    """The tool set one lens (or the orchestrator) uses: definitions() for Claude, call() to run what it asks for."""

    @classmethod
    @asynccontextmanager
    async def connect(cls):
        yield cls()  # nothing to open: the tools are local functions sharing one HTTP client

    def definitions(self) -> list[dict]:
        return [definition(fn) for fn in TOOLS.values()]

    async def call(self, name: str, arguments: dict) -> tuple[list[dict], bool]:
        if name not in TOOLS:
            return [{"type": "text", "text": f"There is no tool called {name}."}], True
        try:
            return _content(await TOOLS[name](**arguments)), False
        except (ValueError, TypeError, httpx.HTTPError) as err:
            return [{"type": "text", "text": f"{name} failed: {err}"}], True
