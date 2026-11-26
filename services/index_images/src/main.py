"""Index images: painting images -> CLIP vectors -> FAISS. Owner: Andrew.

Embeds every painting's image with the pinned OpenCLIP model (ViT-B-32, laion2b_s34b_b79k; see packages/polyhistor_clip)
and stores the vectors in a FAISS IndexFlatIP. Vectors are normalized to length 1, so inner product = cosine similarity.

A painting whose image is missing or won't open is skipped and its id recorded in index_meta.json ("skipped"), so
"count" can be below the number of paintings. More than MAX_SKIPPED_FRACTION skipped stops the step instead: that
means the images weren't downloaded (or only partly), not a few bad files.

Hand-off to Kyle (also written to index_meta.json): embed queries with polyhistor_clip.embed_text (text) or look up a
painting's own row (more like this); FAISS row i is id_map["i"]; score = inner product = cosine similarity.

Output: data/indexes/<DATA_VERSION>/images/
  faiss.index      IndexFlatIP, one 512-number vector per indexed painting
  id_map.json      {"0": "aic:20684", ...}: FAISS row -> artwork_id
  embeddings.npy   the same vectors as a float32 array, row-aligned with id_map.json (frozen features for later models)
  index_meta.json  model, metric, counts, skipped ids; written last, with status "built"

A rerun skips this step only if index_meta.json says "built" for the same dataset version, model and image set (a
fingerprint of every image file), and the three files hold that many rows. FORCE_REBUILD=1 redoes it.
"""

import hashlib
import json
import os
import time
from datetime import UTC, datetime

import faiss
import numpy as np
import pandas as pd
from PIL import Image
from polyhistor_clip import CLIP_MODEL, EMBEDDING_DIM, embed_images, load_model, model_info, use_one_openmp_on_macos
from polyhistor_schema import Artwork, paths
from polyhistor_schema.logging import duration, log

BATCH_SIZE = 32
MAX_SKIPPED_FRACTION = 0.05  # data-v1 is missing 23 of 1,874 images (1.2%): AIC refused those files

INDEX_FILE, ID_MAP_FILE, EMBEDDINGS_FILE, META_FILE = "faiss.index", "id_map.json", "embeddings.npy", "index_meta.json"


def check_clip_model_env() -> None:
    """CLIP_MODEL in .env must name the pinned model (it goes into every log line); a different one is a mistake."""
    wanted = os.environ.get("CLIP_MODEL", "")
    if wanted not in ("", "unset", "TBD", CLIP_MODEL):
        raise SystemExit(f"CLIP_MODEL={wanted!r}, but this step is pinned to {CLIP_MODEL!r} (packages/polyhistor_clip)")


def image_fingerprint(artworks: list[Artwork]) -> str:
    """sha256 over every painting's id and image bytes: changes if an image is added, removed or replaced."""
    h = hashlib.sha256()
    for a in sorted(artworks, key=lambda a: a.artwork_id):
        h.update(a.artwork_id.encode() + b"\0")
        path = paths.processed_dir() / a.image_local_path if a.image_local_path else None
        h.update(hashlib.sha256(path.read_bytes()).digest() if path and path.is_file() else b"missing")
    return h.hexdigest()


def embed_all(artworks: list[Artwork]) -> tuple[np.ndarray, list[str], list[dict]]:
    """(vectors, artwork_ids row-aligned with them, skipped paintings with the reason)."""
    vectors, ids, skipped = [], [], []
    for start in range(0, len(artworks), BATCH_SIZE):
        images, batch_ids = [], []
        for a in artworks[start : start + BATCH_SIZE]:
            if not a.image_local_path:
                skipped.append({"artwork_id": a.artwork_id, "reason": "no image_local_path"})
                continue
            try:
                with Image.open(paths.processed_dir() / a.image_local_path) as im:
                    images.append(im.convert("RGB"))  # convert() reads the whole file, so a broken one fails here
                batch_ids.append(a.artwork_id)
            except Exception as err:
                skipped.append({"artwork_id": a.artwork_id, "reason": f"{type(err).__name__}: {err}"[:200]})
        if images:
            vectors.append(embed_images(images))
            ids.extend(batch_ids)
    return (np.concatenate(vectors) if vectors else np.empty((0, EMBEDDING_DIM), np.float32)), ids, skipped


def check_vectors(vectors: np.ndarray, ids: list[str], total: int, skipped: list[dict]) -> None:
    """Fail loudly instead of writing a bad index."""
    if len(ids) == 0:
        raise SystemExit(
            f"No images could be read under {paths.images_dir()}: were they downloaded? "
            "(make pull-data for a versioned dataset; make fixture downloads the fixture's)"
        )
    if len(skipped) > MAX_SKIPPED_FRACTION * total:
        raise SystemExit(
            f"{len(skipped)} of {total} images missing or unreadable (over {MAX_SKIPPED_FRACTION:.0%}), "
            f"e.g. {skipped[:3]}: is the images folder complete?"
        )
    if vectors.shape != (len(ids), EMBEDDING_DIM) or len(set(ids)) != len(ids):
        raise SystemExit(
            f"{vectors.shape[0]} vectors of {vectors.shape[1]} dims for {len(ids)} ids "
            f"({len(set(ids))} distinct); expected one {EMBEDDING_DIM}-dim vector per painting"
        )
    norms = np.linalg.norm(vectors, axis=1)
    if not np.all(np.isfinite(vectors)) or not np.allclose(norms, 1.0, atol=1e-3):
        raise SystemExit(f"Vectors are not all finite and of length 1 (norms {norms.min():.4f}..{norms.max():.4f})")


def write_index(out, vectors: np.ndarray, ids: list[str]) -> None:
    index = faiss.IndexFlatIP(EMBEDDING_DIM)
    index.add(vectors)
    faiss.write_index(index, str(out / INDEX_FILE))
    (out / ID_MAP_FILE).write_text(json.dumps({str(i): artwork_id for i, artwork_id in enumerate(ids)}, indent=0))
    np.save(out / EMBEDDINGS_FILE, vectors)


def already_built(fingerprint: str) -> bool:
    """index_meta.json says "built" for this dataset version, model and image set, and every file holds that many rows."""
    out = paths.index_dir("images")
    meta_path = out / META_FILE
    if not meta_path.exists():
        return False
    meta = json.loads(meta_path.read_text())
    if meta.get("status") != "built":
        return False
    expected = {**model_info(), "dataset_version": paths.data_version(), "image_fingerprint": fingerprint}
    changed = [
        k
        for k in ("dataset_version", "clip_model", "pretrained", "weights_revision", "image_fingerprint")
        if meta.get(k) != expected[k]
    ]
    if changed:
        log("index_images", "REBUILD", f"the existing index was built with a different {', '.join(changed)}")
        return False
    try:
        rows = (
            faiss.read_index(str(out / INDEX_FILE)).ntotal,
            len(json.loads((out / ID_MAP_FILE).read_text())),
            np.load(out / EMBEDDINGS_FILE, mmap_mode="r").shape[0],
        )
    except Exception as err:
        log("index_images", "REBUILD", f"the existing index files can't be read: {err}"[:300], level="warning")
        return False
    if any(n != meta.get("count") for n in rows):
        log(
            "index_images",
            "REBUILD",
            f"the index files hold {rows} rows, index_meta.json expects {meta.get('count')}",
            level="warning",
        )
        return False
    return True


def main() -> None:
    use_one_openmp_on_macos()  # before CLIP or FAISS runs anything (macOS only)
    check_clip_model_env()
    df = pd.read_parquet(paths.catalog_path())
    artworks = [Artwork.from_row(row) for row in df.to_dict(orient="records")]
    out = paths.index_dir("images")
    log(
        "index_images",
        "START",
        f"{len(artworks):,} paintings from {paths.show(paths.catalog_path())}, "
        f"CLIP {CLIP_MODEL}, writes {paths.show(out)}",
    )
    fingerprint = image_fingerprint(artworks)
    if not paths.force_rebuild() and already_built(fingerprint):
        count = json.loads((out / META_FILE).read_text())["count"]
        log(
            "index_images",
            "SKIPPED",
            f"index already built for this data version, CLIP model and image files "
            f"({count:,} vectors in {paths.show(out / INDEX_FILE)})",
        )
        return

    out.mkdir(parents=True, exist_ok=True)
    (out / META_FILE).unlink(missing_ok=True)  # the "done" marker goes first, so a crash midway leaves no stale one

    load_model()
    log("index_images", "EMBEDDING", f"{len(artworks):,} images with CLIP on CPU, {BATCH_SIZE} at a time")
    started = time.time()
    vectors, ids, skipped = embed_all(artworks)
    embed_seconds = round(time.time() - started, 1)
    check_vectors(vectors, ids, len(artworks), skipped)
    if skipped:
        log(
            "index_images",
            "NO IMAGE",
            f"{len(skipped)} paintings have no usable image and are left out: "
            + ", ".join(s["artwork_id"] for s in skipped),
            level="warning",
            skipped=skipped,
        )

    write_index(out, vectors, ids)
    meta = {
        "status": "built",
        **model_info(),
        "count": len(ids),
        "artworks": len(artworks),
        "skipped": len(skipped),
        "skipped_ids": [s["artwork_id"] for s in skipped],
        "normalized": True,
        "index_type": "IndexFlatIP",
        "metric": "inner product on L2-normalized vectors",
        "score": "cosine similarity (the inner product FAISS returns; higher is better)",
        "query_embedding": "polyhistor_clip.embed_text(query) for text; a painting's own row for more like this",
        "files": {"index": INDEX_FILE, "id_map": ID_MAP_FILE, "embeddings": EMBEDDINGS_FILE},
        "image_fingerprint": fingerprint,
        "embed_seconds": embed_seconds,
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset_version": paths.data_version(),
    }
    (out / META_FILE).write_text(json.dumps(meta, indent=2))
    log(
        "index_images",
        "BUILT",
        f"{len(ids):,} vectors ({EMBEDDING_DIM} numbers each) in {duration(embed_seconds)} -> "
        f"{paths.show(out)}: {INDEX_FILE}, {ID_MAP_FILE}, {EMBEDDINGS_FILE}\n"
        f"details: {paths.show(out / META_FILE)} (model, metric, skipped ids)",
        vectors=len(ids),
        skipped=len(skipped),
    )


if __name__ == "__main__":
    main()
