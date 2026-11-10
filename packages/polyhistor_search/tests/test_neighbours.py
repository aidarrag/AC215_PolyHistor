"""images.neighbours: which paintings in a set look most alike (for checking "visual echo" pairs)."""

import numpy as np

from polyhistor_search import images


def test_neighbours_rank_within_the_set_and_skip_paintings_without_vectors(monkeypatch):
    vectors = np.array([[1, 0], [0.9, 0.436], [0, 1]], dtype="float32")          # a ~ b, c is apart
    monkeypatch.setattr(images, "_index", lambda: {"row_of": {"a": 0, "b": 1, "c": 2}, "vectors": vectors})
    out = images.neighbours(["a", "b", "c", "no-vector"], k=1)
    assert out["a"][0][0] == "b" and out["b"][0][0] == "a" and out["c"][0][0] == "b"
    assert "no-vector" not in out
    assert images.neighbours(["a"], k=1) == {}                                     # nothing to compare with
