"""Log lines every container writes, stamped with the data version.

    from polyhistor_schema.logging import log
    log("index_images", "BUILT", "1,850 vectors in 6m 39s", vectors=1850)

LOG_FORMAT=text (the default) prints one readable line, aligned in columns:

    18:18:14  index-images  data-v1   BUILT     1,850 vectors in 6m 39s

LOG_FORMAT=json prints the same event as one JSON object with every field (for a log system such as Cloud
Logging): {"ts": "...", "level": "info", "step": "index_images", "dataset_version": "data-v1", "event": "BUILT",
"message": "...", "vectors": 1850}

The data version on every line is how the logs show which version each container used (an MS2 requirement).
versions() adds the models and git commit; GET /health returns it.
"""

import json
import os
import sys
from datetime import UTC, datetime

STEP_WIDTH, VERSION_WIDTH, EVENT_WIDTH = 13, 9, 9


def versions() -> dict:
    return {
        "dataset_version": os.environ.get("DATA_VERSION", "data-v1"),
        "clip_model": os.environ.get("CLIP_MODEL", "unset"),
        "text_embedding_model": os.environ.get("TEXT_EMBEDDING_MODEL", "unset"),
        "git_commit": os.environ.get("GIT_COMMIT", "unknown"),
    }


def duration(seconds: float) -> str:
    """0.0042 -> "4 ms", 6.2 -> "6.2 s", 399 -> "6m 39s"."""
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    return f"{seconds:.1f} s" if seconds < 60 else f"{int(seconds // 60)}m {int(seconds % 60):02d}s"


def log(step: str, event: str = "", message: str = "", level: str = "info", **fields) -> None:
    now = datetime.now(UTC)
    version = versions()["dataset_version"]
    if os.environ.get("LOG_FORMAT", "text") == "json":
        line = {
            "ts": now.isoformat(timespec="seconds"),
            "level": level,
            "step": step,
            "dataset_version": version,
            **({"event": event} if event else {}),
            **({"message": message} if message else {}),
            **fields,
        }
        print(json.dumps(line, default=str), flush=True)
        return

    # status may be a word ("done") or a number (an HTTP status): either names the line's event
    event = event or str(fields.pop("status", "")).upper() or ("WARNING" if level == "warning" else "")
    if not message:  # a call without a message: show its fields compactly
        message = " · ".join(f"{k}={v}" for k, v in fields.items())
    prefix = (
        f"{now:%H:%M:%S}  {step.replace('_', '-'):<{STEP_WIDTH}} {version:<{VERSION_WIDTH}} {event:<{EVENT_WIDTH}} "
    )
    first, *rest = str(message).split("\n")
    print(prefix + first + "".join("\n" + " " * len(prefix) + r for r in rest), file=sys.stdout, flush=True)
