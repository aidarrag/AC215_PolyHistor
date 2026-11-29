"""Ingest's real pull (INGEST_MODE=aic) with a fake AIC: keyset pagination, resuming from saved pages, the two passes
and the cap, and the retry policy. Hermetic: a stand-in for httpx.Client answers like api.artic.edu, time.sleep is a
no-op, and everything is written under a temporary DATA_DIR. Kinds: unit (post_with_retry, saved_pages), integration
(fetch_pass, fetch_aic, main)."""

import json

import httpx
import pytest
from src import main as ingest
from src.main import HAS_DESCRIPTION, fetch_aic, fetch_pass, main, post_with_retry, saved_pages


class FakeResponse:
    def __init__(self, status_code: int, body=None, text: str = ""):
        self.status_code, self._body, self.text = status_code, body, text

    def json(self):
        return self._body


class FakeAIC:
    """Answers like the AIC search API: a count for `limit: 0`, otherwise the records after the id in the query,
    at most `limit` of them. `failures` is a queue of status codes (or exceptions) to answer with first."""

    def __init__(self, described=(), undescribed=(), failures=()):
        self.records = {"described": list(described), "undescribed": list(undescribed)}
        self.failures = list(failures)
        self.calls: list[dict] = []

    def post(self, url, json):
        self.calls.append(json)
        if self.failures:
            failure = self.failures.pop(0)
            if isinstance(failure, Exception):
                raise failure
            return FakeResponse(failure, text="AIC says no")
        filters = json["query"]["bool"]["filter"]
        name = "described" if HAS_DESCRIPTION in filters else "undescribed"
        after = next((f["range"]["id"]["gt"] for f in filters if "range" in f), None)
        matching = [r for r in self.records[name] if after is None or r["id"] > after]
        if json.get("limit") == 0:
            return FakeResponse(200, {"pagination": {"total": len(matching)}, "data": []})
        return FakeResponse(200, {"data": matching[: json["limit"]]})

    # fetch_aic uses it as `with httpx.Client(...) as client`
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def rec(i: int, described: bool = True) -> dict:
    return {"id": i, "title": f"Painting {i}", "description": "A catalog text." if described else None}


@pytest.fixture
def no_sleep(monkeypatch):
    """time.sleep as a recorder: the tests check the backoff without waiting for it."""
    waits: list[float] = []
    monkeypatch.setattr(ingest.time, "sleep", waits.append)
    return waits


@pytest.fixture
def aic(monkeypatch, no_sleep):
    """A fake AIC with 5 described and 3 undescribed paintings, installed as httpx.Client; pages of 2."""
    fake = FakeAIC(described=[rec(i) for i in (10, 20, 30, 40, 50)], undescribed=[rec(i, False) for i in (60, 70, 80)])
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: fake)
    monkeypatch.setattr(ingest, "PAGE_SIZE", 2)
    return fake


# ---------------------------------------------------------------------------- post_with_retry
def test_a_200_answer_is_returned_as_json():
    client = FakeAIC(described=[rec(1)])
    assert post_with_retry(client, {"query": ingest.pass_query("described"), "limit": 0}) == {
        "pagination": {"total": 1},
        "data": [],
    }


def test_rate_limits_and_server_errors_are_retried_with_exponential_backoff(no_sleep):
    client = FakeAIC(described=[rec(1)], failures=[429, 503, httpx.ConnectError("boom")])
    body = {"query": ingest.pass_query("described"), "limit": 0}
    assert post_with_retry(client, body, retry_delay=1.0)["pagination"]["total"] == 1
    assert no_sleep == [1.0, 2.0, 4.0], "doubling waits, one per failure"
    assert len(client.calls) == 4


def test_a_403_is_retried_twice_then_stops_the_run(no_sleep):
    client = FakeAIC(described=[rec(1)], failures=[403, 403, 403])
    with pytest.raises(SystemExit, match="HTTP 403"):
        post_with_retry(client, {"query": ingest.pass_query("described"), "limit": 0})
    assert len(client.calls) == 3 and len(no_sleep) == 2


def test_any_other_error_stops_the_run_at_once_with_aics_message(no_sleep):
    client = FakeAIC(failures=[400])
    with pytest.raises(SystemExit, match="HTTP 400: AIC says no"):
        post_with_retry(client, {"query": ingest.pass_query("described"), "limit": 0})
    assert len(client.calls) == 1 and no_sleep == []


def test_the_run_stops_after_max_retries(no_sleep):
    client = FakeAIC(failures=[500] * 10)
    with pytest.raises(SystemExit, match="Saved pages are kept"):
        post_with_retry(client, {"query": ingest.pass_query("described"), "limit": 0}, max_retries=2, retry_delay=1)
    assert len(client.calls) == 3


# ---------------------------------------------------------------------------- fetch_pass
def test_fetch_pass_pages_by_last_id_never_by_page_number(aic, tmp_path):
    have = fetch_pass(aic, tmp_path, "described", want=5)
    assert have == 5
    assert [p.name for p in saved_pages(tmp_path, "described")] == [
        "described-001.json",
        "described-002.json",
        "described-003.json",
    ]
    page_requests = [c for c in aic.calls if c.get("limit") != 0]
    assert all(c["page"] == 1 for c in page_requests), "AIC refuses page 2: every request is page 1 after an id"
    afters = [
        next((f["range"]["id"]["gt"] for f in c["query"]["bool"]["filter"] if "range" in f), None)
        for c in page_requests
    ]
    assert afters == [None, 20, 40]
    assert page_requests[-1]["limit"] == 1, "the last page asks only for what is still wanted"
    assert not list(tmp_path.glob("*.tmp")), "no half-written page left behind"


def test_fetch_pass_resumes_after_the_pages_already_on_disk(aic, tmp_path):
    (tmp_path / "described-001.json").write_text(json.dumps({"data": [rec(10), rec(20)]}))
    have = fetch_pass(aic, tmp_path, "described", want=5)
    assert have == 5
    first_page_request = next(c for c in aic.calls if c.get("limit") != 0)
    assert {"range": {"id": {"gt": 20}}} in first_page_request["query"]["bool"]["filter"]
    assert len(saved_pages(tmp_path, "described")) == 3, "two new pages after the saved one"
    assert json.loads((tmp_path / "described-002.json").read_text())["data"][0]["id"] == 30


def test_fetch_pass_stops_at_the_cap(aic, tmp_path):
    assert fetch_pass(aic, tmp_path, "described", want=3) == 3
    assert len(saved_pages(tmp_path, "described")) == 2  # 2 + 1


# ---------------------------------------------------------------------------- fetch_aic
def test_fetch_aic_takes_described_paintings_first_then_fills_up_to_the_cap(aic, tmp_path):
    count = fetch_aic(tmp_path, max_records=7)
    assert count == 7
    records = [json.loads(line) for line in (tmp_path / "records.jsonl").read_text().splitlines()]
    assert [r["id"] for r in records] == [10, 20, 30, 40, 50, 60, 70]
    assert len(saved_pages(tmp_path / "pages", "undescribed")) == 1, "only the 2 undescribed still wanted"


def test_fetch_aic_deduplicates_records_that_appear_on_two_pages(aic, tmp_path):
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "described-001.json").write_text(json.dumps({"data": [rec(10), rec(20)]}))
    (pages / "described-002.json").write_text(json.dumps({"data": [rec(20), rec(30)]}))  # 20 twice
    aic.records = {"described": [rec(i) for i in (10, 20, 30)], "undescribed": []}
    count = fetch_aic(tmp_path, max_records=100)
    ids = [json.loads(line)["id"] for line in (tmp_path / "records.jsonl").read_text().splitlines()]
    assert count == 3 and ids == [10, 20, 30]


# ---------------------------------------------------------------------------- main, in aic mode
def test_aic_mode_writes_a_dated_snapshot_under_raw_aic(aic, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DATA_VERSION", "data-test")
    monkeypatch.setenv("INGEST_MODE", "aic")
    monkeypatch.setenv("MAX_RECORDS", "4")
    monkeypatch.setenv("SNAPSHOT_DATE", "2026-02-02")
    monkeypatch.delenv("FORCE_REBUILD", raising=False)
    main()
    out = tmp_path / "data" / "raw" / "aic" / "2026-02-02" / "records.jsonl"
    assert len(out.read_text().splitlines()) == 4
    assert not (tmp_path / "data" / "raw" / "fixture").exists()


def test_an_unknown_mode_stops_the_run(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DATA_VERSION", "data-test")
    monkeypatch.setenv("INGEST_MODE", "museum-of-the-future")
    monkeypatch.delenv("FORCE_REBUILD", raising=False)
    with pytest.raises(SystemExit, match="Unknown INGEST_MODE"):
        main()
