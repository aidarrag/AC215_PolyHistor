# Data Viewer for Tag Comparison

## How To Use
To open it, go to the repo and run:

```
mv Makefile.new Makefile
make viewer
```

Then go to http://localhost:8765/services/preprocess/viewer/ in your browser

To stop, press Ctrl-C


## Comparing Tag Styles

This is for comparing LLM generated tag versions (different prompts vs constrained lists to draw tags from for certain things, etc.)

First:
```
make tag-eval PROMPT=tags-v2d
make viewer
```

Then:

Open http://localhost:8765/services/preprocess/viewer/versions.html, compare the v2c and v2d columns, and pick the better version.



## Layout
*Left:* the list of paintings, with search, filters and a “Tag index” view. The index counts how often each tag is used; clicking a tag lists every painting that has it.

*Middle:* the selected painting with its image, details, description and tags. You can click any tag.

*Right:* “Similar by tags”, ranked by percentage overlap (shared tags ÷ all distinct tags of the two paintings). You can compare on all tags or on one field (subjects, themes, context or mood). Clicking a match opens a side-by-side comparison with the shared tags highlighted and an overlap score for each field.

*Data:* make viewer first rebuilds data/viewer/data-v1.json from your local catalog, images and tag files. That file sits under data/, so git ignores it. You will need to need `make pull-data` first.

The page includes only the WikiArt paintings that have tags, so the file stays small. If you pull a full WikiArt tagging run it will be roughly 40 MB, which is slower to load, but should still be fine for a local tool.

## EDA

