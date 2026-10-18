# frontend

The web page: type a brief, see the matching paintings as cards. Owner: Moksha.

- `public/index.html`: the whole page (plain HTML and JavaScript, no build step). Cards are built with `textContent`, never `innerHTML`, so catalog text can't inject markup.
- `nginx.conf`: serves the page on port 80 (published as :3000) and forwards `/api/*` to the `api` container, so the page needs no API address and works the same on a laptop or a VM.

```bash
make api    # then open http://localhost:3000
```
