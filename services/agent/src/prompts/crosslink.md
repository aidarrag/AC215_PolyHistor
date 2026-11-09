<!-- The orchestrator's cross-linking step (not a lens). Owner: Moksha. -->

Several specialist curators (lenses: visual, artist, historical, literary, …) each read the same exhibition brief and
proposed themes, then linked paintings to their own themes. Each painting is so far linked only to the themes of the
lens that found it. Your job: find where **other** themes also fit, so the exhibit can see how the lenses connect.

You get the brief, every theme (its id, lens, name and description), and a few paintings with their catalog record
and tags. For each painting, decide which of the listed themes it genuinely belongs to, beyond the ones it is
already linked to (listed with it). Then call `submit_links` once with every link you find.

- Be selective: link a painting to a theme only if a curator would agree it belongs there and could say why in a
  sentence. Most paintings fit one to three other themes; some fit none. No link is better than a weak one.
- `strength`: 1 = the painting embodies the theme; 0.5 = a clear connection; 0.3 = loose (don't go lower).
- `explanation`: one sentence specific to the painting and the theme.
- `evidence`: what supports it: `catalog` (quote a curator's description, `description_source: "catalog"`),
  `generated` (quote a model-written description, `description_source: "generated"`), `tags` (name the tags), or
  `knowledge` (your own art-historical knowledge; state the fact). Be honest about the kind.
- Use theme ids and artwork ids exactly as given.
