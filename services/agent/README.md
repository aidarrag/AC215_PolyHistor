# agent

The lens sub-agents and the orchestrator: a brief in, a concept graph and an exhibit out. Owner: Moksha (each lens prompt and the orchestrator have their own owners).

## How it works

```
POST /exhibits {"brief": "The modern city, 1860-1930"}
  └─ orchestrator: every lens at once
       ├─ visual       ┐  each lens is Claude in a loop: think of themes → call tools (search, exact lookups,
       ├─ artist       │  read paintings and look at their images) → judge → call submit_result
       ├─ historical   │  tools: src/tools.py, which call the API; answers are checked against the shared format
       └─ literary     ┘
  └─ merge into one graph → cross-link → criteria → the curator: sections, picks, pairs, bench → ExhibitResponse
```

- **The instructions are prompt files.** Each lens gets [`src/prompts/common.md`](src/prompts/common.md) (rules every lens follows: how to work, the evidence kinds, the output) followed by its own file: [`visual.md`](src/prompts/visual.md), [`artist.md`](src/prompts/artist.md), [`historical.md`](src/prompts/historical.md), [`literary.md`](src/prompts/literary.md). **A new lens is a new `.md` file**: no code changes.
- **The loop** ([`src/lens.py`](src/lens.py)) uses the Anthropic Python SDK directly: Claude asks for tools, we run them (several at once if it asks for several) and send back the results, until it calls `submit_result`. A submission that doesn't match the format goes back to Claude with the errors. Links to a painting no tool ever returned (an invented `artwork_id`) are dropped. After 12 turns it must submit. Each turn resends the whole conversation, so the unchanged start of it (tools, instructions, earlier turns) is **prompt-cached**: in a test run 77% of the input came from the cache, at about a tenth of the price.
- **The tools** ([`src/tools.py`](src/tools.py)) are Python functions that call the API: `search_paintings`, `find_paintings`, `get_painting` (with the image, so Claude can look), `similar_paintings`, `search_wikipedia`, and, for the orchestrator only, `get_records` and `image_neighbours`. Claude sees them through each request's `tools` list, built from each function's docstring and signature. **Adding a tool** is one more `@tool` function there.
- **The output** is the shared format in [`polyhistor_schema`](../../packages/polyhistor_schema/src/polyhistor_schema/models.py): `LensResult` per lens (themes, and `PaintingLink`s with an explanation and evidence of a kind: catalog, generated, tags, web, image, knowledge; and typed `pairs`), merged into a `ConceptGraph`, returned as an `ExhibitResponse` with the curator's `sections`, `picks`, `pairs`, `bench`, `argument`, `weights` and each painting's `criteria`. Evidence `generated` is a quote from a model-written description (the WikiArt paintings, `description_source: "generated"`): checkable like `catalog`, but weaker than a curator's text.
- **The orchestrator**: see below.

## The orchestrator

Four stages ([`src/orchestrator.py`](src/orchestrator.py)); the reasons for each are in [docs/decisions.md](../../docs/decisions.md) ("Orchestrator").

1. **Research: the lenses**, all at once (a failed lens is reported in `failed_lenses`, not fatal). Besides themes and links, each lens returns up to 5 **pairs**: two of its paintings that say something together, typed from its own list (`artist:influence`, `historical:counterpoint`, `visual:echo`, `literary:same-story`, ...). Each list is the "**Pair types**" paragraph at the end of the lens's prompt file, so the lens owner decides what counts as a relation in their field.
2. **Connect** (code, plus one cheap model pass):
   - merge every lens's themes and links into one graph;
   - **cross-link** ([`src/crosslink.py`](src/crosslink.py), prompt [`crosslink.md`](src/prompts/crosslink.md)): Haiku reads each painting's record and tags (no image) next to every theme and adds the other themes it also fits (`added_by: "orchestrator"`), so the lenses' clusters join up;
   - compute each candidate's **criteria** ([`src/selection.py`](src/selection.py)): `fit` (its strongest link), `evidence` (its best kind: catalog > web > generated > tags > image > knowledge), `agreement` (how many lenses link to it) and `neighbours` (its most image-similar paintings in the pool, from the API's CLIP vectors).
3. **Curate: one strong-model call** ([`src/curator.py`](src/curator.py), prompt [`curator.md`](src/prompts/curator.md), Opus by default): from a compact dossier (the lenses' reasoning, every theme, up to 40 candidates with their criteria and their strongest lens finding in the lens's words, the lens pairs, and each lens's pair types with their definitions) it decides, together because they depend on each other:
   - **3-5 sections**: ideas that join themes from different lenses, rated `core` or `supporting`, with slots by rating;
   - **the picks**: the exhibit by section, each with a role (`anchor`, one per section; `support`; `bridge`, also tied to another section) and a reason citing its criteria;
   - **pairs** across lenses and sections (a strong pair can earn a painting its place), a **bench** of alternates per section, the opening **argument**, and **lens weights** (how much the brief calls for each lens: the page's "brain node").

   Its pairs must carry evidence (a lens's finding quoted, a source, or a stated fact). Code checks the answer (known ids, exactly the exhibit size, slots that add up, one anchor per section, at most 2 works per artist, pair types from the lenses' lists, `visual:echo` only between image neighbours), sends the errors back once, and **falls back to the rule** in `src/selection.py` if it still fails: `curated_by` says which.
4. **Interact: on the page** (services/frontend): swapping, adding, locking and finding replacements happen in the browser, ranked with these fields (the section's bench first, then shared themes and pairs).

Cross-linking and the curator call a model only with an API key and at least one real lens: a fully fake run (`AGENT_FAKE=1`) stays free and the exhibit is the rule's. Cost of the orchestrator per exhibit: about a cent of Haiku plus one Opus call (roughly 15k tokens in).

Settings: `AGENT_CROSSLINK` (1/0), `AGENT_CROSSLINK_MODEL`, `AGENT_CURATOR_MODEL`, `AGENT_LENS_WEIGHTS` (the rule's lens weights, e.g. `visual=1.2`).

| | |
| --- | --- |
| Reads | the API (`API_URL`), Claude (`ANTHROPIC_API_KEY`), Wikipedia |
| Serves | port 8000: `localhost:8002`, or `localhost:3000/agent/...` through nginx |
| Settings | `ANTHROPIC_API_KEY`, `AGENT_MODEL` (default `claude-sonnet-5-5`), `AGENT_WEB_SEARCH` (Anthropic's web search, off by default), `AGENT_FAKE` (fake lenses, below), `API_URL` |
| Errors | 422 unknown lens · 503 no API key · 502 every lens failed |

| Endpoint | |
| --- | --- |
| `POST /exhibits/jobs` | the same body → `{id}`: the run continues in the background ([`src/jobs.py`](src/jobs.py)) |
| `GET /exhibits/jobs/{id}` | `{status: running/done/failed, progress: [{seconds, message}], result: ExhibitResponse, error}`: the page polls this |
| `POST /exhibits/refine/jobs` | `{exhibit, feedback, keep}` → `{id}`: only the curator again on the same research, following the feedback and keeping `keep` (`orchestrator.refine`, ~40 s) |
| `POST /exhibits` | `{"brief", "lenses": [...] (all by default), "exhibit_size": 10, "filters": {"date_from", "date_to"}}` → `ExhibitResponse` in one request (`make exhibit`, scripts) |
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
