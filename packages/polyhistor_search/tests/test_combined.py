"""Reciprocal rank fusion: how text and image results are merged. Run with `make test` (inside the api container)."""

import pytest
from polyhistor_schema import Candidate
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
