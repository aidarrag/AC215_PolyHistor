# Tag viewer

A local, read-only website for looking at the catalog, the LLM tags and the EDA report. It runs in its own
container (the `explore` service), so it needs only Docker.

```
make pull-data
make viewer
```

Open http://localhost:8765/services/preprocess/viewer/ and press Ctrl-C in the terminal to stop.
`make viewer` first rebuilds `data/viewer/` from the catalog, images and tag files on your machine, then serves it.

## Pages

- **Paintings** (`index.html`): the list with search and filters, the selected painting with its image, details
  and tags, and "Similar by tags" ranked by tag overlap (shared tags ÷ all distinct tags of the two paintings).
  Click a match for a side-by-side comparison. "Tag index" counts every value of a field (mood, period, object
  type...); click one to list its paintings.
- **Tag versions** (`versions.html`): one painting's tags from every tag set on disk side by side (tags-v1, the
  full runs, each eval run). Tick versions to add or remove columns; a tag found in only one column is
  highlighted, and eval-set paintings show ✓/✗ against the expected answers.
- **EDA** (`eda.html`): the report from `make eda`.

## Options

- `make viewer TAGS=tags-v1` shows the first tag run on the Paintings page (default: the newest full run, tags-v2c).
  `TAGS=eval/tags-v2c/run-1` shows one eval run.
- Port 8765 busy? Set `VIEWER_PORT` in `.env`.
- WikiArt images appear when `data/raw/wikiart/images/` holds them (`make pull-data`); otherwise a placeholder.

## Files

`build_data.py` writes `data/viewer/<DATA_VERSION>.json`, `versions-<DATA_VERSION>.json` and `latest.json`.
The pages are plain HTML with React 18 and htm vendored in `vendor/` (no build step, works offline); `viewer.css`
is shared.
