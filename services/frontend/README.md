# frontend

The curator's page: a brief in, an exhibit out. Owners: Alex (first version), Moksha (this simplified version, Nov 2026; the MS2 search page too).

Plain HTML and ES modules served by nginx, no build step: the course's `frontend-simple`. Every string from the API or the agents goes through `textContent` or `esc()`, never raw `innerHTML`: catalog and model text is data, not markup.

## What the curator sees

One structure everywhere: **ideas → angles → paintings**, with the **lens as a colour**.

- **Ideas** are the curator agent's sections (`ExhibitResponse.sections`): 3 to 5 ideas. Its core/supporting rating isn't shown (it set how many paintings each idea got); core ideas are listed first.
- **Angles** are the lenses' themes that an idea joins (`section.theme_ids`), shown as chips coloured by the lens that saw them (visual, artists, historical, literary). Themes no idea uses are listed faintly at the end, "Also found by the lenses".
- **Paintings** are the picks. Cards show only title, artist and date; the curator's role is in the painting panel, in plain words ("The key work in …", "Also: <the other idea>").

| Region | What it shows | From |
| --- | --- | --- |
| Top bar | The brief and *Generate*; *Options* holds the lenses, the number of paintings and the years. While it runs (2–3 minutes), each finished stage appears under the bar; a reload picks the run up again | `POST /agent/exhibits/jobs`, then `GET /agent/exhibits/jobs/{id}` every 2 s |
| Exhibit (left) | The brief, the curator's opening text (three lines; click for all), then each idea: title, rating, its text, its angle chips and its paintings | `argument`, `sections`, `picks` |
| Map (top right) | One ring, filtered rather than redrawn. The ring is the lenses' themes grouped by idea (the curator's sections, titled along their arc), each a dot coloured by its lens. In the exhibit view it is the curator's ideas alone; the themes no idea uses join it on a last arc, "Also found", when a lens, All lenses or an angle is chosen. Within a view the ring stays put, so a painting keeps its bearings; between views its arcs and dots glide. Paintings sit inside, pulled toward the themes they're linked to; **pairs** (two paintings that say something together) are lines in the proposing lens's colour. The buttons above the map choose what is inside: **Current exhibit** (default); **a lens**, everything that lens found, the other lenses' angles faint; **a second lens** adds what it found: a painting with lines in two colours was found by both, and the pairs between them show. The lens buttons are toggles, and **All lenses** is every toggle on: every painting the lenses found (large: in the exhibit). **An angle** (click a chip or a dot) shows its paintings alone; again closes it. Changing the filter adds and removes paintings in place: the ones that stay keep their spot, newcomers glide in from their angle on the ring, leavers fade. While there is little to draw (up to 25 lines), every painting's lines to its angles are drawn, and with ten or fewer angles lit they are named inside the ring; past that, lines show when a painting is hovered or selected, and a dot's tooltip names its angle. Hovering or selecting a painting lights its lines and pairs; **clicking a line** (a pair, or a painting's line to a theme: the nearest line within a few pixels, so close lines don't steal each other's clicks) marks the paintings it connects and fades everything else (click it again, the background or a painting to clear). The layout is settled before it is drawn, and paintings keep their places when you select one, so nothing moves under the pointer | `sections`, `graph.links`, `pairs` |
| Painting panel (bottom right) | Click a painting (card or map): **Swap** and **Remove** first; then why it's here (the curator's reason), **Found by** (each lens that found it, with its strongest theme for it) and **Also connects to** (its other themes), evidence on request, the paintings it pairs with, and the catalog description (marked when a model wrote it) | `picks`, `graph.links`, `pairs`, `GET /api/artworks/{id}` |

**Going deeper (on click, never on the landing view):**
- **An angle** (any coloured chip, including "Also found"): what the theme is, why it answers the brief, which idea it belongs to, and **every painting linked to it**, with *Add* for the ones not in the exhibit. The map shows them all and fades the rest.
- **A lens** (above the map): its summary, how it read the brief and what the collection lacked, its angles, and every painting it found itself (outlined: in the exhibit). The map filters to that lens. **Two or more lenses**: the paintings they all found, the pairs between their paintings, and each one's summary.
- **A painting** adds **Looks like** (its image neighbours among the paintings found: `POST /api/artworks/neighbours`, once per exhibit) and **More by** the same artist. Opened from an angle or a lens, it has a *Back* link.

**Refining:** under the opening text, tell the curator what to change ("drop the war idea, more Dutch painters") and *Refine*: only the curator runs again (under a minute) on the same research. Paintings you swapped in, added, or marked *Keep* (in the painting panel) stay in.

**Swapping:** select a painting, *Swap*, then *Use* on one of the five suggestions (the curator's alternates for that idea first, then paintings linked to the idea's angles, then ones that pair with the rest of the exhibit), or *Browse all candidates* for any painting the lenses found (they appear faded on the map). The new painting takes the old one's place and role in its idea. A candidate opened from the map can be *added*: it joins the idea it fits best. *Export* downloads the exhibit as JSON.

When the curator didn't choose (no API key, fake lenses, or its checks failed: `curated_by: "rule"`), the page shows one unnamed group of paintings with the angles they link to; everything else works the same.

**Not on this page** (they are for the team, not the curator): each lens's themes, reasoning and turn-by-turn trace, scores and tool calls are in the agent viewer (`services/agent/viewer`, `make exhibit-viewer`). The first version's lens-weight sliders, preference "quick check", re-rank and theme wheel were removed for now: they return when they save something (user accounts, Milestone 4).

## Files

| File | What it is |
| --- | --- |
| `public/index.html` | The page: top bar, exhibit, map, painting panel |
| `public/css/app.css` | Tokens (light and dark, one colour per lens), layout, components |
| `public/js/data-service.js` | Every request: `/agent/health`, `/agent/exhibits`, `/api/artworks/{id}`, `/api/images/...` |
| `public/js/model.js` | `ExhibitResponse` → what the page draws: lenses and colours, themes, links, pairs, sections and picks (`buildModel`), and the ideas view (`ideasOf`, `unusedThemes`, `bestIdea`). Pure functions |
| `public/js/map.js` | The map (D3): one fixed ring of every theme, grouped by idea; what's inside follows the filter (the exhibit, every painting found, the chosen lenses' paintings, one angle's), changed in place with transitions |
| `public/js/app.js` | State, actions (generate, select, swap, remove, add, export) and rendering |
| `public/search.html` | The search page: one `POST /api/search`, a ranked list of paintings; linked as "Search the collection" |
| `nginx.conf.template` | Serves `public/` on port 80 (published as :3000); forwards `/api/*` and `/agent/*` to `API_UPSTREAM` / `AGENT_UPSTREAM` (the `api` and `agent` containers by default; a deployed API with `API_UPSTREAM=https://…run.app`), rendered at container start (10 min timeout on `/agent/`: an exhibit takes a few minutes) |

## Run it

```bash
make api                 # ChromaDB, the API, the tools, the agents and this page: http://localhost:3000
AGENT_FAKE=1 make api    # with fake lenses: no ANTHROPIC_API_KEY needed, answers in milliseconds (no curator, so no ideas)
```

**The page and the agents here, the API on Cloud Run** (no local API, ChromaDB or indexes needed; the lenses' tools search the deployed catalog):

```bash
export CLOUD_API=$(gcloud run services describe polyhistor-api --region us-central1 --format='value(status.url)')
API_UPSTREAM=$CLOUD_API API_URL=$CLOUD_API docker compose up --build --no-deps agent frontend
```

`API_UPSTREAM` is what nginx forwards `/api/*` to (thumbnails, records); `API_URL` is what the agents' tools call.

The last exhibit is kept in the browser (`localStorage`), so a reload doesn't run the agents again. No tests: one static page with no build step; `js/model.js` is pure and is the first thing to test when the React version arrives.
