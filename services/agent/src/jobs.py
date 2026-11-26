"""Exhibit jobs: a run in the background, polled by the page. Owner: Moksha.

An exhibit takes two to three minutes. Instead of holding one HTTP request open that long, the page starts a job
(POST /exhibits/jobs -> its id), then asks for it every couple of seconds (GET /exhibits/jobs/{id}): its status, the
progress so far (one line per finished stage, from orchestrator.build_exhibit), and the exhibit when it's done. The page
keeps the id, so a refresh picks the job up again.

Jobs live in this process's memory: right for one agent container. With several (or restarts that must not lose a
run), they would move to a shared store (Redis, Firestore) or a task queue; the endpoints stay the same.
"""

import asyncio
import time
import uuid
from dataclasses import dataclass, field

from polyhistor_schema import ExhibitResponse
from polyhistor_schema.logging import log

KEEP = 50  # finished jobs kept in memory (the oldest are dropped)


@dataclass
class Job:
    id: str
    brief: str
    started: float = field(default_factory=time.time)
    status: str = "running"  # running | done | failed
    progress: list[dict] = field(default_factory=list)  # {"seconds", "message"}, in order
    result: ExhibitResponse | None = None
    error: str | None = None

    def view(self) -> dict:
        return {
            "id": self.id,
            "brief": self.brief,
            "status": self.status,
            "progress": self.progress,
            "seconds": round(time.time() - self.started),
            "error": self.error,
            "result": self.result.model_dump() if self.result else None,
        }


JOBS: dict[str, Job] = {}
_tasks: set[asyncio.Task] = set()  # held so running jobs aren't garbage-collected


def start(brief: str, run) -> Job:
    """Start run(progress) in the background: a full exhibit (orchestrator.build_exhibit) or a refinement (refine)."""
    job = Job(id=uuid.uuid4().hex[:12], brief=brief)
    JOBS[job.id] = job
    for old in list(JOBS)[:-KEEP]:
        if JOBS[old].status != "running":
            del JOBS[old]

    def progress(message: str) -> None:
        job.progress.append({"seconds": round(time.time() - job.started), "message": message})

    async def go() -> None:
        try:
            job.result = await run(progress)
            job.status = "done"
        except Exception as err:  # every lens failed, an unknown lens, the API down...
            job.status, job.error = "failed", f"{type(err).__name__}: {err}"
            log("agent", "FAILED", f"job {job.id}: {job.error}", level="warning")

    task = asyncio.create_task(go())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return job
