"""Reciprocal rank fusion: how text and image results are merged, and search_combined, which runs both searches and
merges them (with the two searches replaced by stand-ins). Run with `make test-api` (inside the api container)."""

import pytest
from polyhistor_schema import Candidate, SearchFilters
from polyhistor_search import combined
from polyhistor_search.combined import rrf_merge


def ranked(ids, tool, text=None):
    return [
        Candidate(artwork_id=i, score=1.0 - n / 10, found_by=[tool], matched_text=text and f"{text} {i}")
        for n, i in enumerate(ids)
    ]


def test_painting_found_by_both_lists_ranks_first():
    text = ranked(["a", "b", "c"], "text", text="chunk")
    image = ranked(["a", "c", "d"], "image")
    merged = rrf_merge([image, text], top_k=10)
    assert [c.artwork_id for c in merged] == ["a", "c", "b", "d"]  # a and c are in both lists
    assert set(merged[0].found_by) == {"text", "image"}
    assert merged[0].matched_text == "chunk a"  # the text match is kept even though the image list came first


def test_scores_are_summed_reciprocal_ranks():
    merged = rrf_merge([ranked(["a"], "text"), ranked(["b", "a"], "image")], k=60, top_k=10)
    score = {c.artwork_id: c.score for c in merged}
    assert score["a"] == pytest.approx(1 / 61 + 1 / 62, abs=1e-6)
    assert score["b"] == pytest.approx(1 / 61, abs=1e-6)


def test_top_k_and_empty_lists():
    assert len(rrf_merge([ranked(list("abcdef"), "text")], top_k=3)) == 3
    assert rrf_merge([[], []]) == []


def test_inputs_are_not_modified():
    text = ranked(["a"], "text")
    rrf_merge([text, ranked(["a"], "image")])
    assert text[0].found_by == ["text"]


# --- search_combined: both searches, then the merge ---


@pytest.fixture
def both_searches(monkeypatch):
    """search_combined with the image and the text search replaced: each answers a fixed ranking and records how it
    was called."""
    calls = {}

    def search_images(text=None, artwork_id=None, filters=None, top_k=10):
        calls["image"] = {"query": text, "filters": filters, "top_k": top_k}
        return ranked(["a", "c", "d"], "image")

    def search_text(query, filters=None, top_k=10):
        calls["text"] = {"query": query, "filters": filters, "top_k": top_k}
        return ranked(["a", "b", "c"], "text", text="chunk")

    monkeypatch.setattr(combined, "search_images", search_images)
    monkeypatch.setattr(combined, "search_text", search_text)
    return calls


def test_combined_search_sends_the_query_and_the_filters_to_both_searches(both_searches):
    filters = SearchFilters(date_from=1860, date_to=1930)
    combined.search_combined("the modern city", filters=filters, top_k=5)
    assert both_searches["image"]["query"] == both_searches["text"]["query"] == "the modern city"
    assert both_searches["image"]["filters"] is filters and both_searches["text"]["filters"] is filters


@pytest.mark.parametrize(("top_k", "pool"), [(5, 30), (10, 30), (20, 60)])
def test_combined_search_asks_each_search_for_a_larger_pool_than_it_returns(both_searches, top_k, pool):
    combined.search_combined("the modern city", top_k=top_k)
    assert both_searches["image"]["top_k"] == both_searches["text"]["top_k"] == pool


def test_combined_search_returns_the_merged_ranking(both_searches):
    merged = combined.search_combined("the modern city", top_k=3)
    assert [c.artwork_id for c in merged] == ["a", "c", "b"]  # a and c were found by both searches
    assert set(merged[0].found_by) == {"text", "image"}
    assert merged[0].matched_text == "chunk a"
