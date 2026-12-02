"""The stratified WikiArt sample (src/sample.py) on a 12-row CSV, and the evaluation metrics (src/evaluate.py) on
hand-made runs. Pure functions and a temporary DATA_DIR: no model, no network."""

import json
from collections import Counter

import pytest
from src import evaluate as ev
from src import sample


# ---------------------------------------------------------------------------- sample
def test_era_buckets_years_found_anywhere_in_the_date():
    assert sample.era("1877.0") == "1850–99"
    assert sample.era("c.1450") == "1400s"
    assert sample.era("2010") == "2000+"
    assert sample.era("ca 1200") == "before 1400"
    assert sample.era("") == "no date" and sample.era(None) == "no date" and sample.era("unknown") == "no date"


def test_allocate_is_proportional_exact_and_deterministic():
    alloc = sample.allocate(Counter({"a": 50, "b": 30, "c": 20}), 7)
    assert alloc == {"a": 4, "b": 2, "c": 1}, "3.5/2.1/1.4 floored to 6, the largest remainder (a) gets the 7th"
    assert sum(sample.allocate(Counter({"x": 1, "y": 1, "z": 1}), 2).values()) == 2


@pytest.fixture
def wikiart_csv(tmp_path, monkeypatch):
    root = tmp_path / "data"
    raw = root / "raw" / "wikiart"
    raw.mkdir(parents=True)
    rows = ["artist,date,genre,pixelsx,pixelsy,size_bytes,source,style,title,filename"]
    for i in range(12):
        style = "Impressionism" if i % 2 else "Realism"
        genre = "landscape" if i % 3 else ""
        rows.append(f"A{i},{1850 + i * 10}.0,{genre},1,1,1,wikiart,{style},T{i},{1000 + i}.jpg")
    (raw / "imagesinfo.csv").write_text("\n".join(rows) + "\n")
    monkeypatch.setenv("DATA_DIR", str(root))
    return root


def test_frame_derives_ids_and_fills_empty_strata(wikiart_csv):
    df = sample.frame(wikiart_csv / "raw" / "wikiart" / "imagesinfo.csv")
    assert list(df["id"][:2]) == ["wikiart:1000", "wikiart:1001"]
    assert set(df["genre"]) == {"landscape", "(none)"} and set(df["style"]) == {"Impressionism", "Realism"}
    assert set(df["era"]) == {"1850–99", "1900–49", "1950–99"}


def test_stratified_ids_is_seeded_saved_and_reused(wikiart_csv):
    ids = sample.stratified_ids(5, seed=1)
    assert len(ids) == 5 and ids <= {f"wikiart:{1000 + i}" for i in range(12)}
    report_path = wikiart_csv / "tags" / "samples" / "wikiart-n5-seed1.json"
    report = json.loads(report_path.read_text())
    assert report["population"] == 12 and sorted(ids) == report["ids"]
    assert set(report["marginals"]) == {"style", "genre", "era"}
    report_path.write_text(json.dumps({"ids": ["wikiart:1000"]}))  # a rerun reads the saved selection, never redraws
    assert sample.stratified_ids(5, seed=1) == {"wikiart:1000"}
    assert sample.stratified_ids(50, seed=1) == {f"wikiart:{1000 + i}" for i in range(12)}, "n ≥ rows: everything"


# ---------------------------------------------------------------------------- metrics
def test_as_list_normalises_every_shape_a_field_can_have():
    assert ev.as_list(None, "subjects") == []
    assert ev.as_list({"subjects": ["a", "", "b"]}, "subjects") == ["a", "b"]
    assert ev.as_list({"mood": "serene, contemplative and calm"}, "mood") == ["serene", "contemplative", "calm"]
    assert ev.as_list({"period": "baroque"}, "period") == ["baroque"]


def test_tag_set_jaccard_and_mean():
    a = ev.tag_set({"subjects": ["Rain"], "themes": ["city"], "mood": "serene"})
    assert a == {"subjects:rain", "themes:city", "mood:serene"}
    assert ev.jaccard(a, a) == 1.0 and ev.jaccard(a, set()) == 0.0 and ev.jaccard(set(), set()) is None
    assert ev.mean([1.0, None, 0.0]) == 0.5 and ev.mean([None]) is None


CASES = [
    {"id": "aic:1", "expect": {"object_type": ["painting"], "mood": ["serene"]}},
    {"id": "aic:2", "expect": {"object_type": ["print"]}},
    {"id": "aic:3", "expect": {}},
]
RUN = {
    "aic:1": {"object_type": "painting", "subjects": ["rain", "street"], "themes": ["city"], "mood": "serene"},
    "aic:2": {"object_type": "painting", "subjects": ["gold leaf", "saint"], "themes": ["faith"], "mood": "devotional"},
}


def test_score_run_measures_accuracy_against_expect_and_tag_health():
    m = ev.score_run(RUN, CASES)
    assert m["returned"] == pytest.approx(2 / 3)
    assert m["object_type_acc"] == 0.5 and m["mood_acc"] == 1.0 and m["period_acc"] is None
    assert m["distinct_moods"] == 2 and m["calm_share"] == 0.5
    assert m["mean_overlap"] == 0.0 and m["near_dups"] == 0 and m["series_pair"] is None
    assert m["material_subjects"] == 0.25 and m["subjects_per_painting"] == 2.0


def test_consistency_needs_two_runs_and_rewards_agreement():
    assert ev.consistency([RUN]) == {}
    same = ev.consistency([RUN, RUN])
    assert same["subjects_consistency"] == 1.0 and same["enum_agreement"] == 1.0
    other = {k: {**v, "subjects": ["x"], "mood": "somber"} for k, v in RUN.items()}
    assert ev.consistency([RUN, other])["subjects_consistency"] == 0.0


def test_cost_projects_the_price_per_thousand_paintings():
    metas = [{"returned": 10, "input_tokens": 10_000, "output_tokens": 1_000, "seconds": 30, "failures": []}]
    c = ev.cost(metas, [RUN])
    assert c["tokens_in"] == 1000 and c["tokens_out"] == 100 and c["seconds"] == 30 and c["failures"] == 0
    assert c["usd_per_1k"] == pytest.approx((1000 * ev.PRICE_IN + 100 * ev.PRICE_OUT) / 1e6 * 1000)
    assert ev.cost([], [RUN]) == {}


def test_summarize_and_fmt():
    rows = ev.summarize({"v": {"runs": [RUN, RUN], "metas": []}}, CASES)
    assert rows[0]["variant"] == "v" and rows[0]["runs"] == 2 and rows[0]["enum_agreement"] == 1.0
    assert ev.fmt(None) == "–" and ev.fmt("x") == "x" and ev.fmt(0.256) == "26%"
    assert ev.fmt(2.345, "num") == "2.3" and ev.fmt(3.6, "int") == "4" and ev.fmt(0.0123, "usd") == "$0.012"
