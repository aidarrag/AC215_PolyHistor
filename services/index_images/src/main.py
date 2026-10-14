"""Index images: painting images -> CLIP vectors -> FAISS. Owner: Andrew.

Placeholder for now: counts the images it would embed and writes index_meta.json, so the pipeline
runs end to end. Andrew replaces build_index() with the real thing.

Output: data/indexes/<DATA_VERSION>/images/{faiss.index, id_map.json, index_meta.json}
Set "status" in index_meta.json to something other than "placeholder" once the real index is built: that is
what makes reruns skip this step.
"""

import json
import os

import pandas as pd

from polyhistor_schema import Artwork, paths
from polyhistor_schema.logging import log

CLIP_MODEL = os.environ.get("CLIP_MODEL", "unset")


def build_index(artworks: list[Artwork], out_dir) -> str:
    """TODO Andrew:
      1. Load the pinned OpenCLIP model (CLIP_MODEL).
      2. For each artwork with an image: load processed_dir()/image_local_path, preprocess, embed,
         normalize to length 1.
      3. faiss.IndexFlatIP over all vectors; write faiss.index and id_map.json ({"0": "aic:20684", ...}).
    """
    return "placeholder"


def already_built() -> bool:
    """A real index exists for this DATA_VERSION (placeholder runs are cheap, so they always rerun)."""
    meta = paths.index_dir("images") / "index_meta.json"
    return meta.exists() and json.loads(meta.read_text()).get("status") != "placeholder"


def main() -> None:
    if already_built() and not paths.force_rebuild():
        log("index_images", status="skipped", reason=f"{paths.data_version()} already indexed; FORCE_REBUILD=1 to redo")
        return
    df =pd.read_parquet(paths.catalog_path())
    artworks = [Artwork.from_row(row) for row in df.to_dict(orient="records")]
    with_image = [a for a in artworks if a.image_local_path and (paths.processed_dir() / a.image_local_path).exists()]

    out = paths.index_dir("images")
    out.mkdir(parents=True, exist_ok=True)
    status = build_index(with_image, out)
    meta = {"status": status, "clip_model": CLIP_MODEL, "artworks": len(artworks),
            "images_found": len(with_image), "dataset_version": paths.data_version()}
    (out / "index_meta.json").write_text(json.dumps(meta, indent=2))
    log("index_images", **{k: v for k, v in meta.items() if k != "dataset_version"})


if __name__ == "__main__":
    main()
