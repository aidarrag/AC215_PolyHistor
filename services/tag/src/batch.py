"""Tagging through the Message Batches API: the same requests as a normal run, at half price. Owner: Alex.

One command does the next step each time it runs (make tag-batch SOURCE=... PROMPT=...):
  1. nothing submitted yet  -> send ONE request the normal way (a check that the prompt works before paying for
                               thousands), then submit every remaining request as one or more batches and save
                               their ids
  2. batches in progress    -> print their progress (add ARGS=--wait to keep checking every minute)
  3. batches ended          -> download the results, append the tags to the usual output file, print the cost
  4. run again after that   -> submits whatever is still untagged (errored or expired requests), or says done
Requests are identical to a normal run (request_params in main.py), so the output is interchangeable with it.
Anthropic processes most batches within an hour and always within 24 h; requests not done by then expire
and are not billed. Batch state lives next to the output: data/tags/<prompt>/<source>-....batch.json
"""

import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from polyhistor_schema.logging import log

from . import main as tagger

MAX_REQUESTS = 10_000  # per batch (the API allows 100,000)
MAX_BYTES = 40_000_000  # per batch upload (the API allows 256 MB); smaller uploads fail less often
PRICE_IN, PRICE_OUT = 0.05, 0.25  # Claude Haiku 5.5 batch prices, $ per million tokens (half the standard)


def state_path(out: Path) -> Path:
    return out.with_name(out.stem + ".batch.json")


def load_state(out: Path) -> dict:
    p = state_path(out)
    return json.loads(p.read_text()) if p.exists() else {"batches": []}


def save_state(out: Path, state: dict) -> None:
    state_path(out).write_text(json.dumps(state, indent=1))


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def append(out: Path, records: list[dict]) -> None:
    with out.open("a") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------- check and collect
def refresh(b: dict) -> None:
    info = tagger.client().messages.batches.retrieve(b["id"])
    b["status"] = info.processing_status
    b["counts"] = (
        info.request_counts.model_dump() if hasattr(info.request_counts, "model_dump") else dict(info.request_counts)
    )


def collect(b: dict, items: dict, prompt: dict, model: str, out: Path) -> None:
    """Download an ended batch's results and append its tags to the output file."""
    tagged, failed, tok_in, tok_out, errors = 0, 0, 0, 0, {}
    for res in tagger.client().messages.batches.results(b["id"]):
        ids = b["ids"].get(res.custom_id, [])
        kind = res.result.type
        if kind != "succeeded":
            failed += len(ids)
            errors[kind] = errors.get(kind, 0) + 1
            continue
        message = res.result.message
        tok_in += message.usage.input_tokens
        tok_out += message.usage.output_tokens
        try:
            result = tagger.parse_reply(message)
        except Exception as err:  # cut off or unreadable: retried by the next run
            failed += len(ids)
            errors[type(err).__name__] = errors.get(type(err).__name__, 0) + 1
            continue
        records = tagger.to_records([items[i] for i in ids if i in items], result, prompt, model)
        append(out, records)
        tagged += len(records)
        failed += len(ids) - len(records)
    usd = (tok_in * PRICE_IN + tok_out * PRICE_OUT) / 1e6
    b.update(
        collected=now(),
        tagged=tagged,
        failed=failed,
        errors=errors,
        input_tokens=tok_in,
        output_tokens=tok_out,
        usd=round(usd, 2),
    )
    log(
        "tag-batch",
        batch=b["id"],
        status="collected",
        tagged=tagged,
        failed_or_dropped=failed,
        errors=errors,
        input_tokens=tok_in,
        output_tokens=tok_out,
        usd=round(usd, 2),
        out=str(out),
    )


def check(state: dict, items: dict, prompt: dict, model: str, out: Path, wait: bool) -> None:
    while True:
        pending = [b for b in state["batches"] if not b.get("collected")]
        for b in pending:
            refresh(b)
            if b["status"] == "ended":
                collect(b, items, prompt, model, out)
            else:
                log("tag-batch", batch=b["id"], status=b["status"], counts=b["counts"], submitted=b["submitted"])
            save_state(out, state)
        still = [b for b in state["batches"] if not b.get("collected")]
        if not still or not wait:
            break
        time.sleep(60)
    if still:
        log("tag-batch", message="still processing: run the same command again later (results within 24 h)")
    else:
        total = sum(b.get("usd", 0) for b in state["batches"])
        log(
            "tag-batch",
            message="all batches collected; run the same command again to resubmit anything still untagged",
            usd_total=round(total, 2),
        )


# ---------------------------------------------------------------------------- submit
def submit(batches: list[list[dict]], prompt: dict, model: str, source: str, out: Path, state: dict) -> None:
    """Probe with one normal request, then send the rest as batches of at most MAX_REQUESTS / MAX_BYTES."""
    probe, rest = batches[0], batches[1:]
    records, usage = tagger.tag_batch(probe, prompt, model)
    append(out, records)
    log("tag-batch", message="probe request ok", tagged=len(records), **usage)
    if not rest:
        return
    stamp = datetime.now(UTC).strftime("%m%d%H%M")
    chunk, size, ids = [], 0, {}

    def send() -> None:
        nonlocal chunk, size, ids
        if not chunk:
            return
        created = tagger.client().messages.batches.create(requests=chunk)
        state["batches"].append(
            {
                "id": created.id,
                "submitted": now(),
                "requests": len(chunk),
                "ids": ids,
                "status": created.processing_status,
                "model": model,
                "prompt_version": prompt["version"],
                "prompt_sha256": state["prompt_sha256"],
            }
        )
        save_state(out, state)  # saved per batch, so ids survive a crash
        log("tag-batch", batch=created.id, status="submitted", requests=len(chunk), mb=round(size / 1e6, 1))
        chunk, size, ids = [], 0, {}

    for k, batch in enumerate(rest):
        params = tagger.request_params(prompt, batch, model)
        nbytes = len(json.dumps(params))
        if chunk and (len(chunk) >= MAX_REQUESTS or size + nbytes > MAX_BYTES):
            send()
        cid = f"{source}-{stamp}-{k:05d}"  # custom_id: letters, digits, - and _ only
        chunk.append({"custom_id": cid, "params": params})
        ids[cid] = [item["id"] for item in batch]
        size += nbytes
    send()
    log(
        "tag-batch",
        message="submitted; run the same command again to check (most batches finish within an hour)",
        batches=[b["id"] for b in state["batches"] if not b.get("collected")],
    )


def run_batches(
    prompt: dict, model: str, source: str, items: dict, batches: list[list[dict]], out: Path, wait: bool
) -> None:
    state = load_state(out)
    digest = hashlib.sha256((tagger.PROMPTS_DIR / f"{prompt['version']}.json").read_bytes()).hexdigest()[:12]
    if state.get("prompt_sha256") and state["prompt_sha256"] != digest:
        log(
            "tag-batch",
            level="warning",
            message="the prompt file changed since the earlier batches; new requests use the new text",
            before=state["prompt_sha256"],
            now=digest,
        )
    state["prompt_sha256"] = digest
    if any(not b.get("collected") for b in state["batches"]):
        check(state, items, prompt, model, out, wait)
        return
    if not batches:
        log("tag-batch", message="nothing left to tag", out=str(out))
        return
    paintings = sum(len(b) for b in batches)
    log(
        "tag-batch",
        source=source,
        prompt_version=prompt["version"],
        model=model,
        paintings=paintings,
        requests=len(batches),
        previous_batches=len(state["batches"]),
    )
    submit(batches, prompt, model, source, out, state)
    save_state(out, state)
    if wait:
        check(state, items, prompt, model, out, wait)
