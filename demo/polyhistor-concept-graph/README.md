# PolyHistor — concept graph mockup

Open `index.html` in a browser (needs a network connection for D3 from cdnjs).
It runs from `file://`; if your browser refuses, run `python3 -m http.server`
in this folder and open http://localhost:8000.

Paintings show as color swatches until thumbnails exist. To add them:

1. Move `images/COPY_COMMAND.sh` next to your `images/` folder (the Painter by
   Numbers set) and run `sh COPY_COMMAND.sh` there.
2. It creates `polyhistor_drop/images/` with the 40 files needed, resized to
   800px if `sips` or ImageMagick is available.
3. Move that `images/` folder into this project folder, replacing the one here.

Files: `index.html` (page and 45-topic taxonomy), `examples/modern_city.js`
(the 40-work exhibit: theme weights, passages, agent proposals),
`images/COPY_COMMAND.sh`.
