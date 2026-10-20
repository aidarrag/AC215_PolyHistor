# frontend

The web page: type a brief, see the matching paintings as cards. Owner: Moksha.

- `public/index.html`: the whole page (plain HTML and JavaScript, no build step). Cards are built with `textContent`, never `innerHTML`, so catalog text can't inject markup.
- `nginx.conf`: serves the page on port 80 (published as :3000) and forwards `/api/*` to the `api` container, so the page needs no API address and works the same on a laptop or a VM.

## Run it

Needs the API running for searches; the page itself loads without it and says "API not reachable" until it's up.

```bash
docker compose up --build --no-deps frontend   # the page alone, on http://localhost:3000
make api                                       # or: ChromaDB, the API and the page together
```

No tests: it is one static page with no build step.
