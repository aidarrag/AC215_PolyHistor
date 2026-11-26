"""Where every file lives. Use these helpers instead of hard-coding paths.

Inside containers DATA_DIR is /data (a volume mounted from ./data). Run locally without
Docker and it falls back to ./data at the repo root.

DATA_VERSION=fixture is the committed 50-painting sample, built only by INGEST_MODE=fixture (make fixture);
every other version is real data, built only from AIC. The two never share a folder (check_ingest_mode).

    data/
      raw/aic/<snapshot-date>/records.jsonl          Alex: untouched API pulls (versioned by DVC)
      raw/fixture/<snapshot-date>/records.jsonl      the committed fixture, copied by ingest (never versioned)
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


def show(path: Path) -> str:
    """A path as people see it in the repo (data/processed/data-v1/...), whatever DATA_DIR is in the container."""
    try:
        return str(Path("data") / Path(path).relative_to(data_dir()))
    except ValueError:
        return str(path)


def raw_dir(source: str = "aic") -> Path:
    return data_dir() / "raw" / source


def ingest_mode() -> str:
    """INGEST_MODE: "fixture" (the committed 50-painting sample) or "aic" (a real pull from the AIC API)."""
    return os.environ.get("INGEST_MODE", "fixture")


def raw_source() -> str:
    """The raw/ subfolder ingest writes and preprocess reads: "fixture" for the fixture, "aic" for real pulls (the folder
    DVC versions), so a fixture run never lands among the real snapshots."""
    return "fixture" if ingest_mode() == "fixture" else "aic"


def check_ingest_mode() -> None:
    """Keep the fixture and real data apart: the fixture builds only DATA_VERSION=fixture, and that version is built
    only from the fixture. Ingest and preprocess call this before writing anything."""
    version = data_version()
    if ingest_mode() == "fixture" and version != "fixture":
        raise SystemExit(
            f"INGEST_MODE=fixture only builds DATA_VERSION=fixture, not {version}. Get {version} with "
            f"`make pull-data`, run the fixture with `make fixture`, or build {version} from AIC "
            "with INGEST_MODE=aic"
        )
    if ingest_mode() != "fixture" and version == "fixture":
        raise SystemExit(
            "DATA_VERSION=fixture is reserved for the committed fixture (INGEST_MODE=fixture); "
            "give a real pull its own version, e.g. DATA_VERSION=data-v2"
        )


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


def tags_dir() -> Path:
    """The LLM tags in use: data/tags/<TAGS_VERSION>/ (one <source>-<version>.jsonl per source; services/tag)."""
    return data_dir() / "tags" / os.environ.get("TAGS_VERSION", "tags-v2c")


def fixtures_path() -> Path:
    return Path(os.environ.get("FIXTURES_PATH", REPO_ROOT / "fixtures" / "artworks_sample.jsonl"))
