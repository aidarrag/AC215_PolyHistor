"""MCP server: the tools are listed, call the API correctly, and return what the agent needs.
Run with `make test-mcp` (inside the mcp container). The API is faked (httpx MockTransport): no other container runs."""

import asyncio
import io
import json

import httpx
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from src import server

ARTWORK = {"artwork_id": "aic:1", "title": "Paris Street; Rainy Day", "artist": "Gustave Caillebotte",
           "date_display": "1877", "style": "Impressionism", "description": "A wet boulevard.",
           "image_local_path": "images/1.jpg", "source_url": "https://www.artic.edu/artworks/1"}
TAGS = {"artwork_id": "aic:1", "themes": ["urban modernity"], "subjects": ["umbrellas"], "basis": "image+metadata"}


def _jpeg(size=(1200, 800)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, "grey").save(out, format="JPEG")
    return out.getvalue()


def fake_api(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/search":
        body = json.loads(request.content)
        assert body["filters"] == {"date_from": 1850, "date_to": None}
        return httpx.Response(200, json=[{"artwork_id": "aic:1", "score": 0.031, "found_by": ["image", "text"],
                                          "matched_text": "x" * 1000, "artwork": ARTWORK}])
    if path == "/artworks":
        assert request.url.params["artist"] == "caillebotte"
        return httpx.Response(200, json=[{**ARTWORK, "tags": TAGS}])
    if path == "/artworks/aic:1":
        return httpx.Response(200, json=ARTWORK)
    if path == "/artworks/aic:1/tags":
        return httpx.Response(200, json=TAGS)
    if path == "/images/1.jpg":
        return httpx.Response(200, content=_jpeg())
    if path == "/artworks/neighbours":
        assert json.loads(request.content) == {"artwork_ids": ["aic:1", "aic:2"], "k": 1}
        return httpx.Response(200, json={"aic:1": [["aic:2", 0.9]], "aic:2": [["aic:1", 0.9]]})
    return httpx.Response(404, json={"detail": f"{path.rsplit('/', 1)[-1]} is not in the catalog"})


def call(tool: str, args: dict):
    async def go():
        server.set_api_client(httpx.AsyncClient(transport=httpx.MockTransport(fake_api), base_url="http://api"))
        async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
            return await session.call_tool(tool, args)
    return asyncio.run(go())


def test_tools_are_listed_with_descriptions():
    async def go():
        async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
            return (await session.list_tools()).tools
    tools = {t.name: t for t in asyncio.run(go())}
    assert set(tools) == {"search_paintings", "find_paintings", "get_painting", "similar_paintings",
                          "search_wikipedia", "get_records", "image_neighbours"}
    assert all(t.description and t.inputSchema["properties"] for t in tools.values())


def test_search_returns_compact_hits():
    result = call("search_paintings", {"query": "rainy boulevard", "date_from": 1850})
    hits = json.loads(result.content[0].text)
    assert hits[0]["artwork_id"] == "aic:1" and hits[0]["found_by"] == ["image", "text"]
    assert len(hits[0]["matched_text"]) == server.MATCHED_TEXT_CHARS
    assert "description" not in hits[0]          # the full record is get_painting's job


def test_find_includes_tags():
    found = json.loads(call("find_paintings", {"artist": "caillebotte"}).content[0].text)
    assert found[0]["tags"]["themes"] == ["urban modernity"]


def test_get_painting_returns_record_tags_and_a_small_image():
    result = call("get_painting", {"artwork_id": "aic:1"})
    record = json.loads(result.content[0].text)
    assert record["description"] == "A wet boulevard." and record["tags"]["subjects"] == ["umbrellas"]
    image = result.content[1]
    assert image.type == "image" and image.mimeType == "image/jpeg"
    import base64
    with Image.open(io.BytesIO(base64.b64decode(image.data))) as im:
        assert max(im.size) == server.IMAGE_MAX_SIDE


def test_an_id_without_its_collection_is_refused_with_a_fix():
    # AIC and WikiArt numbers overlap: guessing "aic:" could silently return a different painting
    result = call("get_painting", {"artwork_id": "1"})
    assert result.isError and 'e.g. "aic:20684" or "wikiart:12345"' in result.content[0].text


def test_get_painting_says_who_wrote_the_description():
    record = json.loads(call("get_painting", {"artwork_id": "aic:1"}).content[0].text)
    assert "description_source" in record


def test_orchestrator_tools_read_records_and_image_neighbours():
    records = json.loads(call("get_records", {"artwork_ids": ["aic:1", "aic:404", "5"]}).content[0].text)
    assert [r["artwork_id"] for r in records] == ["aic:1"]          # unknown and unprefixed ids are skipped
    assert json.loads(call("image_neighbours", {"artwork_ids": ["aic:1", "aic:2"], "k": 1}).content[0].text) == {
        "aic:1": [["aic:2", 0.9]], "aic:2": [["aic:1", 0.9]]}


def test_api_errors_reach_the_agent_as_tool_errors():
    result = call("get_painting", {"artwork_id": "aic:404"})
    assert result.isError and "aic:404 is not in the catalog" in result.content[0].text


# ---- search_wikipedia: Wikipedia is faked the same way (no network) ----------------------------------------------

WIKI_PAGES = [  # as the MediaWiki API returns them: unordered, "index" is the search rank
    {"title": "Georges-Eugène Haussmann", "index": 2, "description": "French official who renovated Paris",
     "fullurl": "https://en.wikipedia.org/wiki/Georges-Eug%C3%A8ne_Haussmann", "extract": "Short intro."},
    {"title": "Haussmann's renovation of Paris", "index": 1, "description": "1853–1870 French public works programme",
     "fullurl": "https://en.wikipedia.org/wiki/Haussmann%27s_renovation_of_Paris",
     "extract": "A long sentence about boulevards. " * 60},
]


def call_wikipedia(handler, args: dict, times: int = 1):
    """Calls search_wikipedia `times` times against a fake Wikipedia; returns the last result."""
    async def go():
        server.set_wiki_client(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
            for _ in range(times):
                result = await session.call_tool("search_wikipedia", args)
            return result
    return asyncio.run(go())


def fake_wikipedia(request: httpx.Request) -> httpx.Response:
    assert request.url.params["gsrsearch"] == "Haussmann"
    limit = int(request.url.params["gsrlimit"])
    return httpx.Response(200, json={"query": {"pages": WIKI_PAGES[:limit]}})


def test_wikipedia_returns_articles_best_first_with_short_summaries():
    articles = json.loads(call_wikipedia(fake_wikipedia, {"query": "Haussmann"}).content[0].text)
    assert [a["title"] for a in articles] == ["Haussmann's renovation of Paris", "Georges-Eugène Haussmann"]
    assert articles[0]["url"].startswith("https://en.wikipedia.org/wiki/")
    assert articles[0]["description"] == "1853–1870 French public works programme"
    assert len(articles[0]["summary"]) <= server.WIKI_SUMMARY_CHARS and articles[0]["summary"].endswith(".")
    assert articles[1]["summary"] == "Short intro."


def test_wikipedia_caps_results_and_caches_repeat_lookups():
    requests = []
    def counting(request):
        requests.append(request)
        return fake_wikipedia(request)
    call_wikipedia(counting, {"query": "Haussmann", "max_results": 50}, times=3)
    assert len(requests) == 1                                   # the repeats came from the cache
    assert requests[0].url.params["gsrlimit"] == str(server.WIKI_MAX_RESULTS)


def test_wikipedia_with_no_matches_returns_an_empty_list():
    result = call_wikipedia(lambda r: httpx.Response(200, json={"batchcomplete": True}), {"query": "Haussmann"})
    assert not result.isError and json.loads(result.content[0].text) == []


def test_wikipedia_being_down_reaches_the_agent_as_a_tool_error():
    def down(request):
        raise httpx.ConnectError("no route to host")
    result = call_wikipedia(down, {"query": "Haussmann"})
    assert result.isError and "Wikipedia unavailable" in result.content[0].text
