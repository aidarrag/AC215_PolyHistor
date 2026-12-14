"""Two parts of preprocess that talk to the AIC API, run without the network: building the committed 50-painting
fixture (src/build_fixture.py: anchors, one pick per date bin, the top-up, the retries, the JSONL it writes) and
downloading images (download_images: a 404 is not retried, a server error or a dropped connection is). A fake HTTP
client answers from a script and nothing sleeps. Kind: integration (temporary DATA_DIR and output file)."""

import json
import sys
from types import SimpleNamespace

import httpx
import pytest
from polyhistor_schema import Artwork
from src import build_fixture as bf
from src import main as pre


def record(n: int, year: int, **kw) -> dict:
    """An AIC API record in the fields map_aic_record reads; usable unless a field is taken away."""
    base = {
        "id": n,
        "title": f"Painting {n}",
        "artist_title": "Someone",
        "date_display": str(year),
        "date_start": year,
        "date_end": year,
        "medium_display": "Oil on canvas",
        "subject_titles": ["rain"],
        "theme_titles": [],
        "description": f"<p>About painting {n}.</p>",
        "image_id": f"img-{n}",
        "is_public_domain": True,
    }
    return {**base, **kw}


class Resp:
    def __init__(self, status: int, payload: dict | None = None):
        self.status_code, self._payload, self.text = status, payload or {}, json.dumps(payload or {})

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code != 200:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeAIC:
    """GET /artworks?ids=... returns the anchors; POST /artworks/search returns two usable records per date bin
    (fresh ids each time), so every bin has one to spare for the top-up."""

    def __init__(self, anchors: list[dict]):
        self.anchors, self.calls, self.next_id = anchors, [], 1000

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if method == "GET":
            return Resp(200, {"data": self.anchors})
        lo = kw["json"]["query"]["bool"]["filter"][-1]["range"]["date_start"].get("gte", 1300)
        recs = [record(self.next_id + k, lo + k) for k in range(2)]
        self.next_id += 2
        return Resp(200, {"data": recs})


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(bf.time, "sleep", lambda s: None)
    monkeypatch.setattr(pre.time, "sleep", lambda s: None)


# ---------------------------------------------------------------------------- build_fixture
def test_request_retries_with_backoff_then_gives_up(monkeypatch):
    waits = []
    monkeypatch.setattr(bf.time, "sleep", waits.append)
    seq = [Resp(503), Resp(429), Resp(200, {"ok": 1})]
    http = SimpleNamespace(request=lambda *a, **kw: seq.pop(0))
    assert bf.request(http, "GET", "u") == {"ok": 1}
    assert waits[:2] == [5, 10] and waits[-1] == bf.REQUEST_DELAY, "5 s, 10 s, then the polite delay after a 200"
    always = SimpleNamespace(request=lambda *a, **kw: Resp(500))
    with pytest.raises(RuntimeError, match="500"):
        bf.request(always, "GET", "u")


def test_usable_and_the_bin_query():
    assert bf.usable(record(1, 1900)) and not bf.usable(record(2, 1900, description=None))
    assert not bf.usable(record(3, 1900, image_id=None)) and not bf.usable(record(4, 1900, is_public_domain=False))
    http = FakeAIC([])
    bf.fetch_bin(http, None, 1400, 3)
    body = http.calls[0][2]["json"]
    assert body["query"]["bool"]["filter"][-1] == {"range": {"date_start": {"lt": 1400}}} and body["limit"] == 12
    bf.fetch_bin(http, 1900, None, 50)
    assert http.calls[1][2]["json"]["query"]["bool"]["filter"][-1] == {"range": {"date_start": {"gte": 1900}}}
    assert http.calls[1][2]["json"]["limit"] == 100, "never more than a page of 100"


def test_build_keeps_usable_anchors_one_per_bin_then_tops_up(monkeypatch):
    anchors = [record(20684, 1877), record(27992, 1884, description=None)]  # the second is not usable
    monkeypatch.setattr(bf, "client", lambda: FakeAIC(anchors))
    chosen = bf.build(12)  # 12 - 2 anchors = 10, so one per bin (9 bins) and a top-up
    ids = [r["id"] for r in chosen]
    assert len(chosen) == 12 and ids[0] == 20684 and 27992 not in ids
    assert len(set(ids)) == 12, "no painting twice"


def test_main_writes_the_fixture_sorted_by_date_and_warns_when_short(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bf, "client", lambda: FakeAIC([record(20684, 1877)]))
    out = tmp_path / "fixture.jsonl"
    monkeypatch.setattr(sys, "argv", ["build_fixture", "--size", "12", "--out", str(out)])
    bf.main()
    rows = [json.loads(x) for x in out.read_text().splitlines()]
    years = [r["date_start"] for r in rows]
    assert len(rows) == 12 and years == sorted(years) and all(r["dataset_version"] == "fixture" for r in rows)
    assert any(r["artwork_id"] == "aic:20684" for r in rows)
    monkeypatch.setattr(
        sys, "argv", ["build_fixture", "--size", "40", "--out", str(out)]
    )  # 1 + 9 bins x 2 = 19 at most
    bf.main()
    assert len(out.read_text().splitlines()) == 19
    captured = capsys.readouterr()
    assert "only 19 usable records" in captured.out + captured.err


# ---------------------------------------------------------------------------- download_images
class FakeHTTPX:
    """httpx.Client stand-in: get(url) plays the script for that url (a status, or an exception to raise)."""

    script: dict = {}
    gets: list = []

    def __init__(self, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url):
        FakeHTTPX.gets.append(url)
        step = FakeHTTPX.script[url].pop(0)
        if isinstance(step, Exception):
            raise step
        return httpx.Response(step, content=b"jpeg-bytes", request=httpx.Request("GET", url))


def art(n: int, url: str | None = "auto") -> Artwork:
    return Artwork(
        artwork_id=f"aic:{n}",
        title=f"Painting {n}",
        source_url=f"https://www.artic.edu/artworks/{n}",
        dataset_version="test-v1",
        image_url=f"https://iiif.example/{n}.jpg" if url == "auto" else url,
        image_local_path=f"images/{n}.jpg",
    )


def test_download_images_retries_what_can_succeed_and_skips_what_cannot(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATA_VERSION", "test-v1")
    monkeypatch.setattr(httpx, "Client", FakeHTTPX)
    images = tmp_path / "processed" / "test-v1" / "images"
    images.mkdir(parents=True)
    (images / "2.jpg").write_bytes(b"already here")
    FakeHTTPX.gets = []
    FakeHTTPX.script = {
        "https://iiif.example/1.jpg": [200],
        "https://iiif.example/3.jpg": [404],  # AIC won't serve it: no retry
        "https://iiif.example/4.jpg": [503, 200],  # a server error: retried
        "https://iiif.example/5.jpg": [httpx.ConnectError("reset"), 200],  # a dropped connection: retried
    }
    done = pre.download_images([art(1), art(2), art(3), art(4), art(5), art(6, url=None)])
    assert done == 4, "1 downloaded, 2 already there, 4 and 5 after a retry; 3 refused, 6 has no image"
    assert (images / "1.jpg").read_bytes() == b"jpeg-bytes" and (images / "2.jpg").read_bytes() == b"already here"
    assert not (images / "3.jpg").exists()
    assert (
        FakeHTTPX.gets.count("https://iiif.example/3.jpg") == 1
        and FakeHTTPX.gets.count("https://iiif.example/4.jpg") == 2
    )
