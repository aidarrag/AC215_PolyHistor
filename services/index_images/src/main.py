"""Index images: painting images -> CLIP vectors -> FAISS. Owner: Andrew.

Placeholder for now: counts the images it would embed and writes index_meta.json, so the pipeline
runs end to end. Andrew replaces build_index() with the real thing.

Output: data/indexes/<DATA_VERSION>/images/{faiss.index, id_map.json, index_meta.json}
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


def main() -> None:
    df = pd.read_parquet(paths.catalog_path())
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
