"""The batch mode (src/batch.py) without Claude: a fake client whose Message Batches API records what was submitted
and answers retrieve and results from a script. Checks each step of `make tag-batch`: the probe request, splitting
into batches, the saved state, checking progress, collecting results (successes, errors, a cut-off reply), the cost,
and the runs after that. Kind: integration (the batch module with main.py's helpers, a temporary output folder)."""

import json
from types import SimpleNamespace

import pytest
from src import batch
from src import main as tagger

PROMPT = "tags-v2c"


def painting(i: str) -> dict:
    return {
        "id": i,
        "object_type": "painting",
        "subjects": ["street", "rain"],
        "themes": ["modern city"],
        "mood": "melancholic",
        "period": "impressionism",
        "place": "France",
        "context": ["haussmann's paris"],
    }


def message(ids: list[str], stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="text", text=json.dumps({"paintings": [painting(i) for i in ids]}))],
        usage=SimpleNamespace(input_tokens=1000 * len(ids), output_tokens=400 * len(ids)),
    )


class FakeBatches:
    """messages.batches: create records the requests; retrieve and results answer from `status` and `outcomes`."""

    def __init__(self):
        self.created: list[list[dict]] = []
        self.status: dict[str, list[str]] = {}  # batch id -> statuses returned in turn (the last one repeats)
        self.outcomes: dict[str, dict] = {}  # custom_id -> "ok" | "cut" | an error type
        self.counts_as_dict = False

    def create(self, requests):
        self.created.append(requests)
        bid = f"msgbatch_{len(self.created)}"
        self.status.setdefault(bid, ["in_progress"])
        return SimpleNamespace(id=bid, processing_status="in_progress")

    def retrieve(self, bid):
        seq = self.status[bid]
        status = seq.pop(0) if len(seq) > 1 else seq[0]
        counts = {"processing": 0 if status == "ended" else 2, "succeeded": 2 if status == "ended" else 0}
        return SimpleNamespace(
            processing_status=status,
            request_counts=counts if self.counts_as_dict else SimpleNamespace(model_dump=lambda: counts),
        )

    def results(self, bid):
        number = int(bid.split("_")[1])
        for req in self.created[number - 1]:
            outcome = self.outcomes.get(req["custom_id"], "ok")
            ids = [json.loads(b["text"])["id"] for b in req["params"]["messages"][0]["content"] if b["type"] == "text"]
            if outcome in ("ok", "cut"):
                result = SimpleNamespace(
                    type="succeeded", message=message(ids, "max_tokens" if outcome == "cut" else "end_turn")
                )
            else:
                result = SimpleNamespace(type=outcome)
            yield SimpleNamespace(custom_id=req["custom_id"], result=result)


class FakeClient:
    def __init__(self):
        self.batches = FakeBatches()
        self.probes: list[dict] = []
        self.messages = SimpleNamespace(create=self.create, batches=self.batches)

    def create(self, **params):  # the probe: one normal request
        self.probes.append(params)
        ids = [json.loads(b["text"])["id"] for b in params["messages"][0]["content"] if b["type"] == "text"]
        return message(ids)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(tagger, "client", lambda: fake)
    monkeypatch.setattr(batch.time, "sleep", lambda s: None)
    prompt = tagger.load_prompt(PROMPT)
    items = {f"aic:{n}": {"id": f"aic:{n}", "meta": {"title": f"Painting {n}"}, "image": None} for n in range(1, 6)}
    out = tmp_path / "aic-test.jsonl"
    return fake, prompt, items, out


def lines(out):
    return [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []


def batches_of(items, size):
    values = list(items.values())
    return [values[i : i + size] for i in range(0, len(values), size)]


def test_first_run_probes_once_then_submits_the_rest_and_saves_the_ids(setup):
    fake, prompt, items, out = setup
    batch.run_batches(prompt, "m", "aic", items, batches_of(items, 2), out, wait=False)
    assert len(fake.probes) == 1 and [r["artwork_id"] for r in lines(out)] == ["aic:1", "aic:2"], "the probe's tags"
    assert len(fake.batches.created) == 1 and len(fake.batches.created[0]) == 2, "the other 2 requests, in one batch"
    req = fake.batches.created[0][0]
    assert req["custom_id"].startswith("aic-") and req["params"]["system"] == prompt["system_text"]
    state = json.loads(batch.state_path(out).read_text())
    b = state["batches"][0]
    assert b["id"] == "msgbatch_1" and b["requests"] == 2 and b["prompt_version"] == PROMPT
    assert sorted(i for ids in b["ids"].values() for i in ids) == ["aic:3", "aic:4", "aic:5"]
    assert state["prompt_sha256"] and not b.get("collected")


def test_requests_are_split_into_batches_by_count_and_by_size(setup, monkeypatch):
    fake, prompt, items, out = setup
    monkeypatch.setattr(batch, "MAX_REQUESTS", 1)
    batch.run_batches(prompt, "m", "aic", items, batches_of(items, 1), out, wait=False)
    assert [len(c) for c in fake.batches.created] == [1, 1, 1, 1], "probe + four batches of one request"
    out.unlink()
    batch.state_path(out).unlink()
    fake.batches.created.clear()
    monkeypatch.setattr(batch, "MAX_REQUESTS", 10_000)
    monkeypatch.setattr(batch, "MAX_BYTES", 10)  # every request is bigger than this: one per batch again
    batch.run_batches(prompt, "m", "aic", items, batches_of(items, 1), out, wait=False)
    assert [len(c) for c in fake.batches.created] == [1, 1, 1, 1]


def test_a_probe_alone_submits_no_batch(setup):
    fake, prompt, items, out = setup
    batch.run_batches(prompt, "m", "aic", items, [list(items.values())], out, wait=False)
    assert len(fake.probes) == 1 and fake.batches.created == [] and len(lines(out)) == 5


def test_a_run_while_batches_are_in_progress_only_reports_them(setup):
    fake, prompt, items, out = setup
    batch.run_batches(prompt, "m", "aic", items, batches_of(items, 2), out, wait=False)
    fake.batches.counts_as_dict = True  # an SDK whose request_counts is a plain mapping
    batch.run_batches(prompt, "m", "aic", items, batches_of(items, 2), out, wait=False)
    b = json.loads(batch.state_path(out).read_text())["batches"][0]
    assert b["status"] == "in_progress" and b["counts"]["processing"] == 2 and not b.get("collected")
    assert len(fake.batches.created) == 1 and len(fake.probes) == 1, "nothing new is sent while a batch runs"


def test_an_ended_batch_is_collected_successes_errors_and_a_cut_reply(setup):
    fake, prompt, items, out = setup
    batch.run_batches(prompt, "m", "aic", items, batches_of(items, 1), out, wait=False)
    created = fake.batches.created[0]
    fake.batches.outcomes = {created[1]["custom_id"]: "errored", created[2]["custom_id"]: "cut"}
    fake.batches.status["msgbatch_1"] = ["ended"]
    batch.run_batches(prompt, "m", "aic", items, batches_of(items, 1), out, wait=False)
    b = json.loads(batch.state_path(out).read_text())["batches"][0]
    assert b["collected"] and b["tagged"] == 2 and b["failed"] == 2
    assert b["errors"] == {"errored": 1, "RuntimeError": 1}, "an API error, and a reply cut at max_tokens"
    assert b["input_tokens"] == 2000 + 1000 and b["usd"] == round(
        (3000 * batch.PRICE_IN + 1200 * batch.PRICE_OUT) / 1e6, 2
    )
    assert sorted(r["artwork_id"] for r in lines(out)) == ["aic:1", "aic:2", "aic:5"], "probe + the two successes"


def test_wait_keeps_checking_until_the_batches_end(setup):
    fake, prompt, items, out = setup
    fake.batches.status["msgbatch_1"] = ["in_progress", "ended"]
    batch.run_batches(prompt, "m", "aic", items, batches_of(items, 2), out, wait=True)
    b = json.loads(batch.state_path(out).read_text())["batches"][0]
    assert b["collected"] and b["tagged"] == 3 and len(lines(out)) == 5


def test_nothing_left_to_tag_and_a_changed_prompt(setup, monkeypatch):
    fake, prompt, items, out = setup
    said = []
    monkeypatch.setattr(batch, "log", lambda *a, **kw: said.append(kw))
    batch.save_state(out, {"batches": [{"id": "old", "collected": "yes"}], "prompt_sha256": "000000000000"})
    batch.run_batches(prompt, "m", "aic", items, [], out, wait=False)  # warns about the prompt, then has nothing to do
    assert said[0]["level"] == "warning" and said[0]["before"] == "000000000000" and said[0]["now"] != "000000000000"
    assert said[-1]["message"] == "nothing left to tag" and fake.probes == [] and fake.batches.created == []
    assert batch.load_state(out.with_name("missing.jsonl")) == {"batches": []}
