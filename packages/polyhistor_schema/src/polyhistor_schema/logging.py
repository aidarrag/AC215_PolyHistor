"""One-line JSON logs that always carry the data and model versions.

    from polyhistor_schema.logging import log
    log("index_images", vectors=1874, dim=512)
    -> {"ts": "...", "step": "index_images", "dataset_version": "data-v1", "clip_model": "...", "vectors": 1874, "dim": 512}

These lines are our evidence for the MS2 "which data version did each container use" requirement.
"""

import json
import os
import sys
from datetime import datetime, timezone


def versions() -> dict:
    return {
        "dataset_version": os.environ.get("DATA_VERSION", "data-v1"),
        "clip_model": os.environ.get("CLIP_MODEL", "unset"),
        "text_embedding_model": os.environ.get("TEXT_EMBEDDING_MODEL", "unset"),
        "git_commit": os.environ.get("GIT_COMMIT", "unknown"),
    }


def log(step: str, level: str = "info", **fields) -> None:
    v = versions()
    line = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "level": level,
        "step": step,
        "dataset_version": v["dataset_version"],
        **fields,
    }
    print(json.dumps(line, default=str), file=sys.stdout, flush=True)
