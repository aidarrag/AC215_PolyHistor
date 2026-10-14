"""Where every file lives. Use these helpers instead of hard-coding paths.

Inside containers DATA_DIR is /data (a volume mounted from ./data). Run locally without
Docker and it falls back to ./data at the repo root.

    data/
      raw/aic/<snapshot-date>/records.jsonl          Alex: untouched API pulls
      processed/<DATA_VERSION>/artworks.parquet      Alex: the catalog
      processed/<DATA_VERSION>/images/<id>.jpg       Alex: downloaded images
      processed/<DATA_VERSION>/manifest.json         Alex: counts, checksums, commit
      indexes/<DATA_VERSION>/images/                 Andrew: faiss.index, id_map.json, index_meta.json
      indexes/<DATA_VERSION>/text/                   Benedict: index_meta.json (vectors live in the ChromaDB server)
"""

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]


def data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR", REPO_ROOT / "data"))


def data_version() -> str:
    return os.environ.get("DATA_VERSION", "data-v1")


def force_rebuild() -> bool:
    """FORCE_REBUILD=1 makes pipeline steps redo work whose output already exists for this DATA_VERSION."""
    return os.environ.get("FORCE_REBUILD", "0") == "1"


def raw_dir(source: str = "aic") -> Path:
    return data_dir() / "raw" / source


def processed_dir() -> Path:
    return data_dir() / "processed" / data_version()


def catalog_path() -> Path:
    return processed_dir() / "artworks.parquet"


def images_dir() -> Path:
    return processed_dir() / "images"


def manifest_path() -> Path:
    return processed_dir() / "manifest.json"


def index_dir(kind: str) -> Path:
    """kind is "images" or "text"."""
    return data_dir() / "indexes" / data_version() / kind


def fixtures_path() -> Path:
    return Path(os.environ.get("FIXTURES_PATH", REPO_ROOT / "fixtures" / "artworks_sample.jsonl"))
