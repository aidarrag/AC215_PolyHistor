"""Index images: the checks that stop a bad index being written, and the fingerprint that decides when to rebuild.
Run with `make test` (inside the index-images container). CLIP is not loaded."""

import numpy as np
import pytest
from polyhistor_schema import Artwork
from src.main import EMBEDDING_DIM, check_vectors, image_fingerprint


def unit_vectors(n: int) -> np.ndarray:
    v = np.random.default_rng(0).normal(size=(n, EMBEDDING_DIM)).astype(np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def test_accepts_normalized_vectors_with_a_few_skipped():
    ids = [f"aic:{i}" for i in range(98)]
    check_vectors(unit_vectors(98), ids, total=100, skipped=[{}, {}])  # 2% skipped: fine


def test_stops_when_no_image_was_readable():
    with pytest.raises(SystemExit, match="No images could be read"):
        check_vectors(np.empty((0, EMBEDDING_DIM), np.float32), [], total=50, skipped=[{}] * 50)


def test_stops_when_too_many_images_are_missing():
    """More than 5% missing means the images weren't downloaded, not a few bad files."""
    with pytest.raises(SystemExit, match="missing or unreadable"):
        check_vectors(unit_vectors(90), [f"aic:{i}" for i in range(90)], total=100, skipped=[{}] * 10)


def test_stops_on_vectors_that_are_not_length_one():
    with pytest.raises(SystemExit, match="length 1"):
        check_vectors(unit_vectors(10) * 2, [f"aic:{i}" for i in range(10)], total=10, skipped=[])


def test_fingerprint_changes_only_when_an_image_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATA_VERSION", "test")
    images = tmp_path / "processed" / "test" / "images"
    images.mkdir(parents=True)
    (images / "1.jpg").write_bytes(b"first image")
    art = [
        Artwork(
            artwork_id="aic:1",
            title="One",
            image_local_path="images/1.jpg",
            source_url="https://www.artic.edu/artworks/1",
            dataset_version="test",
        )
    ]
    before = image_fingerprint(art)
    assert image_fingerprint(art) == before  # same files, same fingerprint: the step skips
    (images / "1.jpg").write_bytes(b"replaced image")
    assert image_fingerprint(art) != before  # a changed image triggers a rebuild
