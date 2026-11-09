# frontend

The web page: a brief in, an exhibit and its concept graph out. Owner: Alex (the MS2 search page: Moksha).

Plain HTML and ES modules served by nginx, no build step: the course's `frontend-simple`. The files are split the
way the React version (`frontend-react`, Milestone 4) will be, so the port is mechanical: one DataService for every
request, one module per component, one state object. Every string from the API or the agents goes through
`textContent` or `esc()`, never raw `innerHTML`: catalog and model text is data, not markup.

| File | What it is | React equivalent |
| --- | --- | --- |
| `public/index.html` | The page: sidebar, brief form, exhibit grid, concept panel (graph + Lenses / Selected painting / Session tabs) | `app/page.jsx` + layout |
| `public/css/app.css` | Tokens (light and dark, one color per lens), layout, components | `global.css` + modules |
| `public/js/data-service.js` | Every request: `/agent/health`, `/agent/lenses`, `/agent/exhibits`, `/api/health`, `/api/artworks/{id}`, `/api/images/<n>.jpg` | `services/DataService.js` |
| `public/js/model.js` | `ExhibitResponse` → what the page draws: lenses as facets of the wheel, themes as dots, painting↔theme links as the painting's themes and as pairwise edges (grounded when both links are catalog/tags evidence, inferred otherwise), `scores`, `weights`. Pure functions. | a hook or a store selector |
| `public/js/graph.js` | The D3 concept graph: an ellipse of theme dots grouped into one band per lens, the paintings inside on a force layout (or a timeline), hover and lock, tooltips | `components/ConceptGraph.jsx` |
| `public/js/app.js` | State, actions (generate, lock, select, add, remove, swap, pair, weights) and the render functions for every region | components + a store |
| `public/search.html` | The MS2 search page (one `POST /api/search`, cards), reachable from "Explore" | — |
| `nginx.conf` | Serves `public/` on port 80 (published as :3000); forwards `/api/*` to the `api` container and `/agent/*` to the `agent` container (10 min timeout: an exhibit takes 30 s to a few minutes) | — |

## How it works

1. **Generate.** The brief, the lenses to run (from `GET /agent/lenses`; a lens marked *fake* answers from the
   fixture, see `AGENT_FAKE` below), the exhibit size, optional years and *Trace* go to `POST /agent/exhibits`.
   The response is kept in `localStorage`, so a reload shows the last exhibit instead of running the agents again.
2. **Review.** When the orchestrator's curator chose the exhibit (`curated_by: "curator"`), the grid is grouped by its
   **sections** (title, rating, idea) with each painting's **role** (anchor, support, bridge), the opening text is its
   **argument**, the Selected painting tab shows why the curator chose it and its **pairs**, and the graph draws
   **pairs** as solid lines in the proposing lens's color (hover for the type and why). Otherwise (the rule's choice)
   the grid is a flat list as before. The exhibit grid shows the orchestrator's order with each painting's score and the lenses that found
   it. The concept graph puts every theme on the rim (one colored band per lens) and every candidate inside:
   solid edges where two paintings share a theme on grounded evidence, dashed where the evidence is the image or
   the model's knowledge; solid rings are the exhibit, dashed rings the rest of the pool. Hover a theme dot to see
   its paintings, click to lock it, click a band to lock a whole lens. The **Lenses** tab shows each lens's weight,
   summary, reasoning, themes with their rationale and paintings, and the turn-by-turn trace when *Trace* was on.
   The **Selected painting** tab shows the catalog record (fetched on demand), the painting's themes with their
   strength, and every lens's explanation with the kind of evidence behind it (catalog record, LLM tags, web
   source, seen in the image, art-historical knowledge).
3. **Refine.** Remove a painting, add one from the pool, or *Find a replacement*: candidates ranked by the curator's
   bench for that section, shared themes, pairs with the rest of the exhibit, locked themes and the session's lens weights. The **Session** tab holds the lens weights (the
   orchestrator's curator sends them, equal otherwise; draggable), a preference pair, and the log. Nothing is saved
   yet: saved exhibits and preference pairs need user accounts (Milestone 4). *Export JSON* downloads the response
   plus the session's edits.

## Run it

```bash
make run                 # everything; the page is http://localhost:3000
AGENT_FAKE=1 make run    # the page with fake lenses: no ANTHROPIC_API_KEY needed, answers in milliseconds
docker compose up --build --no-deps frontend   # the page alone (it says what it can't reach)
```

The page loads without the API or the agents and says so in the sidebar; `/agent/exhibits` needs both.

No tests: one static page with no build step. `js/model.js` is pure and is the first thing to test when the React
version arrives.

**Changes for the curator (Moksha, Nov 2026):** `js/model.js` reads `sections`, `picks`, `bench`, `pairs`, `argument`, `curated_by` and the new evidence kind `generated` (counted as grounded, as in models.py); `js/app.js` groups the grid by section, shows roles, the pick's reason and pairs in the Selected painting tab, and adds the bench and pairs to the replacement ranking; `js/graph.js` draws pairs as their own solid edges (`path.pair`, styles in `css/app.css`). A response without these fields renders exactly as before. The graph shows **only the exhibit and its pairs by default** (a painting's shared-theme links appear on hover or when a theme is locked); *Exhibit only / All candidates* in the graph header shows the whole pool. A swapped-in painting takes the outgoing one's section and role. The opening text is clamped to three lines (click to read it all).
