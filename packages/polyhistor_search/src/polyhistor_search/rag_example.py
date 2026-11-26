"""One end-to-end retrieval example: a curator's brief -> retrieved context, saved as JSON (MS2 evidence).

    make rag-example                                         # examples/rag_example_01.json, in the api container
    make rag-example BRIEF="..." OUT=examples/rag_example_02.json RAG_ARGS="--top-k 8"

The JSON records the whole flow, step by step:
  1. the brief and the filters
  2. text retrieval: the brief, with bge's query instruction in front, against the ChromaDB chunks (search_text:
     each painting's best chunk, score = 1 - cosine distance)
  3. image retrieval: the brief embedded with CLIP against the FAISS image vectors (search_images: cosine similarity)
  4. the two lists merged with reciprocal rank fusion (search_combined)
  5. the retrieved context: one numbered source per painting (its catalog record plus the chunk that matched, or its
     catalog description when only the image matched), assembled into the text block a later milestone hands to an LLM
Plus the data version, models and index settings it ran against, and how long each step took.
"""

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from polyhistor_clip import use_one_openmp_on_macos


def main() -> None:
    use_one_openmp_on_macos()  # macOS only, before CLIP and FAISS load; returns at once in Docker

    import pyarrow.parquet as pq
    from polyhistor_schema import Artwork, SearchFilters, paths
    from polyhistor_schema.logging import log, versions

    from polyhistor_search import search_combined, search_images, search_text

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--brief", required=True)
    parser.add_argument("--out", default="examples/rag_example_01.json")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--date-from", type=int)
    parser.add_argument("--date-to", type=int)
    args = parser.parse_args()

    filters = SearchFilters(date_from=args.date_from, date_to=args.date_to)
    text_meta = json.loads((paths.index_dir("text") / "index_meta.json").read_text())
    image_meta = json.loads((paths.index_dir("images") / "index_meta.json").read_text())
    catalog = {row["artwork_id"]: Artwork.from_row(row) for row in pq.read_table(paths.catalog_path()).to_pylist()}

    def timed(fn, *a, **kw):
        started = time.time()
        result = fn(*a, **kw)
        return result, round(time.time() - started, 2)

    text_hits, text_s = timed(search_text, args.brief, filters=filters, top_k=args.top_k)
    image_hits, image_s = timed(search_images, text=args.brief, filters=filters, top_k=args.top_k)
    combined, combined_s = timed(search_combined, args.brief, filters=filters, top_k=args.top_k)

    def painting(artwork_id: str) -> dict:
        a = catalog[artwork_id]
        return {
            "title": a.title,
            "artist": a.artist,
            "date": a.date_display,
            "medium": a.medium,
            "source_url": a.source_url,
            "image": a.image_local_path,
        }

    sources = []
    for n, c in enumerate(combined, start=1):
        a = catalog[c.artwork_id]
        evidence = c.matched_text or "\n".join(x for x in [a.title, a.description] if x)
        sources.append(
            {
                "source": n,
                "artwork_id": c.artwork_id,
                **painting(c.artwork_id),
                "found_by": c.found_by,
                "rrf_score": c.score,
                "evidence": evidence,
                "evidence_is": "matched catalog chunk" if c.matched_text else "catalog description (image match only)",
            }
        )
    context = "\n\n".join(
        f"[{s['source']}] {s['evidence']}\n(Source: {s['source_url']}, AIC catalog, CC-BY 4.0)" for s in sources
    )

    example = {
        "description": "One end-to-end retrieval flow from a curator's brief to the retrieved context.",
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "versions": versions(),
        "input": {"brief": args.brief, "filters": filters.model_dump(), "top_k": args.top_k},
        "step_1_text_retrieval": {
            "how": "brief embedded with the text model (query instruction in front), nearest chunks in ChromaDB, "
            "each painting's best chunk kept; score = 1 - cosine distance",
            "embedded_query": text_meta["query_instruction"] + args.brief,
            "index": {
                k: text_meta.get(k)
                for k in (
                    "collection",
                    "embedding_model",
                    "embedding_revision",
                    "chunks",
                    "chunk_max_tokens",
                    "distance",
                )
            },
            "seconds": text_s,
            "results": [
                {
                    "rank": i,
                    "artwork_id": c.artwork_id,
                    "score": c.score,
                    "title": catalog[c.artwork_id].title,
                    "matched_chunk": c.matched_text,
                }
                for i, c in enumerate(text_hits, start=1)
            ],
        },
        "step_2_image_retrieval": {
            "how": "brief embedded with CLIP, nearest painting images in FAISS; score = cosine similarity",
            "index": {
                k: image_meta.get(k) for k in ("clip_model", "pretrained", "weights_revision", "count", "metric")
            },
            "seconds": image_s,
            "results": [
                {"rank": i, "artwork_id": c.artwork_id, "score": c.score, "title": catalog[c.artwork_id].title}
                for i, c in enumerate(image_hits, start=1)
            ],
        },
        "step_3_merge": {
            "how": "reciprocal rank fusion of both lists (score = sum of 1 / (60 + rank)); found_by lists both "
            "tools when both found the painting",
            "seconds": combined_s,
        },
        "output": {"retrieved_sources": sources, "retrieved_context": context},
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(example, indent=2, ensure_ascii=False) + "\n")
    log(
        "rag_example",
        "DONE",
        f'"{args.brief}": {len(text_hits)} text and {len(image_hits)} image results merged into '
        f"{len(sources)} sources -> examples/{out.name}\n"
        + "\n".join(
            f"{s['source']}. {s['title']} ({s['artist'] or 'unknown'}, {s['date']})  found by {' + '.join(s['found_by'])}"
            for s in sources
        ),
    )


if __name__ == "__main__":
    main()
