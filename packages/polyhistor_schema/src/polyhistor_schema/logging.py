"""One-line JSON logs stamped with the data version.

    from polyhistor_schema.logging import log
    log("index_images", vectors=1850, dim=512)
    -> {"ts": "...", "level": "info", "step": "index_images", "dataset_version": "data-v1", "vectors": 1850, "dim": 512}

Every container logs this way, so its logs show which data version it used (an MS2 requirement). versions() adds
the models and git commit; GET /health returns it.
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
