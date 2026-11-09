# mcp

The tools the lens agents use, served over the [Model Context Protocol](https://modelcontextprotocol.io). Owner: Moksha.

Every tool is a thin wrapper around the API: the API holds the catalog, the tags, the models and the indexes, so this container is small and loads no model. Because MCP is a standard, the same tools work in the agent service and in any MCP client (Claude Desktop, Claude Code, the MCP Inspector), which is handy for trying them by hand.

| Tool | What it does | API call |
| --- | --- | --- |
| `search_paintings` | Search by meaning: `text` (catalog descriptions), `image` (what the painting looks like) or `combined` | `POST /search` |
| `find_paintings` | Exact lookups: artist, title, style, tag, years. For when the agent knows what it wants | `GET /artworks?...` |
| `get_painting` | One painting in full: catalog record, tags, and always the image itself (at most 512 px), so the agent looks before it chooses | `GET /artworks/{id}`, `/tags`, `/images/...` |
| `similar_paintings` | Paintings that look like a given one | `GET /artworks/{id}/similar` |
| `get_records` | **Orchestrator only** (hidden from the lenses): several paintings' records and tags, no images, for cross-linking | `GET /artworks/{id}`, `/tags` |
| `image_neighbours` | **Orchestrator only**: for each of a set of paintings, the most alike among them (CLIP), for the criteria and to check visual-echo pairs | `POST /artworks/neighbours` |
| `search_wikipedia` | Background research (Kyle): up to 5 articles (3 by default), best match first, each with its URL, one-line description and opening section (about 1,000 characters). Repeat lookups come from an in-memory cache | Wikipedia's MediaWiki API, not ours: one request searches and fetches the summaries |

Ids must carry their collection (`aic:20684`, `wikiart:12345`): a bare number is refused with a message saying so, because the two collections' numbers overlap. `get_painting` says who wrote the description (`description_source`: `catalog` or `generated`).

Results are compact JSON: the agent reads every token, so only what helps it decide is included (a search hit's matching passage is cut to 400 characters; `get_painting` has the full description). An API error reaches the agent as the tool's error message, so it can correct itself; so does Wikipedia being down.

**Wikipedia's search matches words, not meaning:** "Gustave Caillebotte" or "Impressionism" finds the right articles; a theme like "gaslight Paris nightlife" doesn't. The tool's description tells the agent to search for names and topics.

| | |
| --- | --- |
| Reads | the API (`API_URL`, `http://api:8000` in compose); `search_wikipedia` reads `en.wikipedia.org` (free, no key) |
| Serves | MCP over streamable HTTP at `/mcp`: `http://mcp:8000/mcp` inside compose, `http://localhost:8003/mcp` from your machine |
| Settings | `API_URL`, `MCP_HOST_PORT` |

**Adding a tool:** one more `@mcp.tool` function in `src/server.py`, with a docstring that tells the agent when to use it (the docstring *is* the tool's description), and a test in `tests/`.

## Run it

```bash
make api                                   # with the API and the agents; tools at http://localhost:8003/mcp
npx @modelcontextprotocol/inspector        # optional: try the tools by hand (connect to http://localhost:8003/mcp)
make test-mcp                              # tests, with a fake API (no other container needed)
```
