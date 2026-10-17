# Tagging prompt evaluation

Eval set: `services/tag/eval/eval_set.json` (40 paintings). Baseline: `tags-v1 (production)`, the tags already on disk.
Updated 2026-10-16 14:43 UTC by `make tag-eval`. One row per variant, averaged over its runs.

| variant | runs | type acc | period acc | mood hit | moods | top mood | serene/contempl. | mean overlap | pairs ≥60% | Untitled pair | material subj. | subj. stable | enum stable | tok in | tok out | $/1k |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| tags-v1 (production) | 1 | – | – | 50% | 29 | contemplative 21% | 45% | 2% | 1 | 100% | 9% | – | – | – | – | – |
| tags-v1 | 2 | – | – | 12% | 30 | contemplative 19% | 39% | 2% | 0 | – | 9% | 55% | 50% | 537 | 91 | $0.099 |
| tags-v2a | 2 | 100% | 95% | 100% | 16 | contemplative 16% | 28% | 2% | 2 | 100% | 0% | 61% | 90% | 1186 | 108 | $0.173 |
| tags-v2b | 2 | 100% | 97% | 100% | 14 | contemplative 22% | 30% | 1% | 2 | 100% | 0% | 65% | 93% | 1259 | 103 | $0.177 |
| tags-v2c | 2 | 99% | 97% | 100% | 14 | contemplative 22% | 30% | 1% | 1 | 100% | 0% | 55% | 93% | 1259 | 102 | $0.177 |
| tags-v2d | 4 | 99% | 99% | 100% | 14 | contemplative 25% | 31% | 1% | 1 | 100% | 0% | 55% | 91% | 1338 | 103 | $0.185 |

**Columns**

- **type acc**: object_type matches 'expect' (calligraphy, prints, covers...)
- **period acc**: period matches 'expect'
- **mood hit**: mood overlaps 'expect' on the 4 cases that have one
- **moods**: distinct mood words used across the 40
- **top mood**: most frequent mood word and its share
- **serene/contempl.**: paintings whose mood includes serene or contemplative (v1: the cluster)
- **mean overlap**: mean tag overlap between any two different paintings: lower = more distinctive
- **pairs ≥60%**: pairs of different paintings sharing ≥60% of their tags
- **Untitled pair**: overlap of the two kiri nichol 'Untitled' works: same artist, style, date and no image, so identical tags are expected until images are sent
- **material subj.**: subjects that are materials/format (ink, paper, seal...): should be 0
- **subj. stable**: same painting, two runs: subject overlap
- **enum stable**: same painting, two runs: identical type/period/mood
- **tok in**: input tokens per painting
- **tok out**: output tokens per painting
- **$/1k**: $ per 1,000 paintings at $0.1/$0.5 per MTok (Batch API: half)

Per-painting tags for each variant: the other files in this folder.
