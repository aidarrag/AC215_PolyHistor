# agent

The lens sub-agents and the orchestrator: a brief in, a concept graph and an exhibit out. Owner: Moksha (each lens prompt and the orchestrator have their own owners).

## How it works

```
POST /exhibits {"brief": "The modern city, 1860-1930"}
  └─ orchestrator: every lens at once
       ├─ visual       ┐  each lens is Claude in a loop: think of themes → call tools (search, exact lookups,
       ├─ artist       │  read paintings and look at their images) → judge → call submit_result
       ├─ historical   │  tools come from the mcp service; answers are checked against the shared format
       └─ literary     ┘
  └─ merge all themes and links into one concept graph → pick the exhibit (PLACEHOLDER) → ExhibitResponse
```

- **The instructions are prompt files.** Each lens gets [`src/prompts/common.md`](src/prompts/common.md) (rules every lens follows: how to work, the evidence kinds, the output) followed by its own file: [`visual.md`](src/prompts/visual.md), [`artist.md`](src/prompts/artist.md), [`historical.md`](src/prompts/historical.md), [`literary.md`](src/prompts/literary.md). **A new lens is a new `.md` file**: no code changes.
- **The loop** ([`src/lens.py`](src/lens.py)) uses the Anthropic Python SDK directly: Claude asks for tools, we run them (several at once if it asks for several) and send back the results, until it calls `submit_result`. A submission that doesn't match the format goes back to Claude with the errors. Links to a painting no tool ever returned (an invented `artwork_id`) are dropped. After 12 turns it must submit. Each turn resends the whole conversation, so the unchanged start of it (tools, instructions, earlier turns) is **prompt-cached**: in a test run 77% of the input came from the cache, at about a tenth of the price.
- **The tools** ([`src/tools.py`](src/tools.py)) come from the [mcp service](../mcp/README.md); images reach Claude as images, so it can look at the paintings.
- **The output** is the shared format in [`polyhistor_schema`](../../packages/polyhistor_schema/src/polyhistor_schema/models.py): `LensResult` per lens (themes, and `PaintingLink`s with an explanation and evidence of a kind: catalog, tags, web, image, knowledge), merged into a `ConceptGraph`, returned as an `ExhibitResponse`.
- **The orchestrator** ([`src/orchestrator.py`](src/orchestrator.py)) runs the lenses in parallel (a failed lens is reported, not fatal) and merges them. **How it picks the exhibit is an open decision**: today it's a placeholder score (link strengths plus a bonus for paintings several lenses found).

| | |
| --- | --- |
| Reads | the mcp service (`MCP_URL`), Claude (`ANTHROPIC_API_KEY`) |
| Serves | port 8000: `localhost:8002`, or `localhost:3000/agent/...` through nginx |
| Settings | `ANTHROPIC_API_KEY`, `AGENT_MODEL` (default `claude-sonnet-5-5`), `AGENT_WEB_SEARCH` (Anthropic's web search, off by default), `AGENT_FAKE` (fake lenses, below), `MCP_URL` |
| Errors | 422 unknown lens · 503 no API key · 502 every lens failed |

| Endpoint | |
| --- | --- |
| `POST /exhibits` | `{"brief", "lenses": [...] (all by default), "exhibit_size": 10, "filters": {"date_from", "date_to"}}` → `ExhibitResponse` |
| `GET /lenses` | the lenses available |
| `GET /health` | model, lenses, fake lenses, tools address |

## Run it

Needs `ANTHROPIC_API_KEY` in `.env`. Each brief costs real API credits (roughly a few cents to $0.50 with Sonnet).

```bash
make exhibit BRIEF="The modern city, 1860-1930"                 # every lens; saves examples/exhibits/<date>-<brief>.json
make exhibit BRIEF="Rain in the city" LENSES=visual SIZE=5      # one lens: cheaper while working on its prompt
make api                                                        # or the whole app: http://localhost:8002/docs
make test-agent                                                 # tests, with a fake Claude and fake tools: no cost
AGENT_FAKE=1 make api                                           # every lens fake: the whole app with no key, no cost
```

**Fake lenses** ([`src/fake.py`](src/fake.py), owner: Alex): `AGENT_FAKE=1` makes every lens answer from
[`fixtures/lenses_fake.json`](fixtures/lenses_fake.json), one hand-written `LensResult` per lens over the 50-painting
AIC fixture, so the page, the orchestrator and the tests run with no API key and no tools. `AGENT_FAKE=visual,historical`
fakes only those lenses: a lens owner works on their prompt with the rest of the exhibit as placeholder, and the
page shows which lenses are fake. The orchestrator's `merge` and scoring run unchanged on fake and real results;
`/exhibits` needs the key only when a requested lens is real. The fixture was written for the brief "The modern
city, 1860-1930" and says so in its summary when asked anything else.

**Working on a lens:** edit its prompt file, run `make exhibit LENSES=<lens>`, then open the result in the **agent viewer**: open [`viewer/index.html`](viewer/index.html) in a browser and choose the file from `examples/exhibits/`. For each lens it shows the reasoning, each theme with why it answers the brief and its paintings (with images while the API runs), the evidence for every link, and every turn: what Claude said it was looking for, each tool call, and what came back. Nothing leaves your machine.
