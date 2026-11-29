"""Index images: the checks that stop a bad index being written, the fingerprint that decides when to rebuild,
reading the images, writing and re-reading the index, and the whole step on a tiny catalog.
Run with `make test` (inside the index-images container). CLIP is not loaded: a fake stands in for it."""

import json

import faiss
import numpy as np
import pandas as pd
import pytest
from PIL import Image
from polyhistor_schema import Artwork
from src import main as step
from src.main import EMBEDDING_DIM, already_built, check_clip_model_env, check_vectors, embed_all, image_fingerprint


def unit_vectors(n: int) -> np.ndarray:
    v = np.random.default_rng(0).normal(size=(n, EMBEDDING_DIM)).astype(np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


@pytest.fixture
def data(tmp_path, monkeypatch):
    """An empty DATA_VERSION=test under a temporary DATA_DIR, never /data. Returns its images folder."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATA_VERSION", "test")
    monkeypatch.delenv("FORCE_REBUILD", raising=False)
    images = tmp_path / "processed" / "test" / "images"
    images.mkdir(parents=True)
    return images


@pytest.fixture
def fake_clip(monkeypatch):
    """CLIP replaced by a fake: one unit vector per image, and a list of the batch sizes it was given."""
    batches = []

    def embed_images(images):
        batches.append(len(images))
        return unit_vectors(len(images))

    monkeypatch.setattr(step, "embed_images", embed_images)
    monkeypatch.setattr(step, "load_model", lambda: None)
    return batches


def painting(n: int, image: str | None = "auto") -> Artwork:
    return Artwork(
        artwork_id=f"aic:{n}",
        title=f"Painting {n}",
        image_local_path=f"images/{n}.jpg" if image == "auto" else image,
        source_url=f"https://www.artic.edu/artworks/{n}",
        dataset_version="test",
    )


def save_jpeg(images, n: int) -> None:
    Image.new("RGB", (8, 8), (n * 10 % 256, 80, 120)).save(images / f"{n}.jpg")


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


def test_stops_on_a_vector_per_id_mismatch_or_duplicate_ids():
    with pytest.raises(SystemExit, match="expected one 512-dim vector per painting"):
        check_vectors(unit_vectors(3), ["aic:1", "aic:2"], total=3, skipped=[])
    with pytest.raises(SystemExit, match="2 distinct"):
        check_vectors(unit_vectors(3), ["aic:1", "aic:2", "aic:2"], total=3, skipped=[])


@pytest.mark.parametrize("value", ["", "unset", "TBD", "ViT-B-32/laion2b_s34b_b79k"])
def test_clip_model_setting_accepts_the_pinned_model_or_none(monkeypatch, value):
    monkeypatch.setenv("CLIP_MODEL", value)
    check_clip_model_env()


def test_clip_model_setting_refuses_another_model(monkeypatch):
    monkeypatch.setenv("CLIP_MODEL", "ViT-L-14/openai")
    with pytest.raises(SystemExit, match="pinned to"):
        check_clip_model_env()


def test_embed_all_reads_images_in_batches_and_skips_missing_or_broken_ones(data, fake_clip, monkeypatch):
    monkeypatch.setattr(step, "BATCH_SIZE", 2)
    for n in (1, 2, 4):
        save_jpeg(data, n)
    (data / "5.jpg").write_bytes(b"not a jpeg")
    art = [painting(1), painting(2), painting(3), painting(4), painting(5), painting(6, image=None)]

    vectors, ids, skipped = embed_all(art)

    assert ids == ["aic:1", "aic:2", "aic:4"]  # row-aligned with the vectors, in catalog order
    assert vectors.shape == (3, EMBEDDING_DIM)
    assert fake_clip == [2, 1]  # batches of 2: [1, 2], [3 missing, 4], [5 broken, 6 no path]
    reasons = {s["artwork_id"]: s["reason"] for s in skipped}
    assert set(reasons) == {"aic:3", "aic:5", "aic:6"}
    assert reasons["aic:3"].startswith("FileNotFoundError")
    assert reasons["aic:5"].startswith("UnidentifiedImageError")
    assert reasons["aic:6"] == "no image_local_path"


def test_embed_all_with_no_readable_image_returns_an_empty_array(data, fake_clip):
    vectors, ids, skipped = embed_all([painting(1), painting(2)])
    assert vectors.shape == (0, EMBEDDING_DIM) and ids == [] and len(skipped) == 2
    assert fake_clip == []  # CLIP is never called on an empty batch


def written_index(data, fingerprint="abc", **meta_changes):
    """Write a 3-row index and its index_meta.json the way main() does; returns the output folder."""
    out = step.paths.index_dir("images")
    out.mkdir(parents=True)
    step.write_index(out, unit_vectors(3), ["aic:1", "aic:2", "aic:3"])
    meta = {
        "status": "built",
        **step.model_info(),
        "count": 3,
        "dataset_version": "test",
        "image_fingerprint": fingerprint,
    }
    (out / step.META_FILE).write_text(json.dumps({**meta, **meta_changes}))
    return out


def test_write_index_files_agree_row_for_row(data):
    out = written_index(data)
    index = faiss.read_index(str(out / step.INDEX_FILE))
    id_map = json.loads((out / step.ID_MAP_FILE).read_text())
    vectors = np.load(out / step.EMBEDDINGS_FILE)
    assert index.ntotal == len(id_map) == vectors.shape[0] == 3
    assert id_map == {"0": "aic:1", "1": "aic:2", "2": "aic:3"}
    _, rows = index.search(vectors[1:2], 1)  # a painting's own vector finds its own row: "more like this" works
    assert id_map[str(rows[0][0])] == "aic:2"


def test_already_built_only_when_meta_and_files_match(data):
    assert not already_built("abc")  # nothing written yet
    written_index(data)
    assert already_built("abc")
    assert not already_built("a-different-image-set")


@pytest.mark.parametrize(
    "change",
    [
        {"status": "placeholder"},
        {"dataset_version": "data-v0"},
        {"weights_revision": "an-older-commit"},
        {"count": 4},  # the files hold 3 rows
    ],
)
def test_already_built_rebuilds_when_anything_differs(data, change):
    written_index(data, **change)
    assert not already_built("abc")


def test_already_built_rebuilds_when_a_file_is_unreadable(data):
    out = written_index(data)
    (out / step.INDEX_FILE).write_bytes(b"truncated")
    assert not already_built("abc")


def write_catalog(data, artworks):
    rows = [a.model_dump() for a in artworks]
    pd.DataFrame(rows).to_parquet(data.parent / "artworks.parquet", index=False)


def test_main_builds_the_index_then_skips_until_forced(data, fake_clip, monkeypatch):
    """The whole step on a 3-painting catalog (one image missing): build, rerun (skips), FORCE_REBUILD (builds)."""
    monkeypatch.delenv("CLIP_MODEL", raising=False)
    for n in (1, 2):
        save_jpeg(data, n)
    write_catalog(data, [painting(1), painting(2), painting(3, image=None)])
    monkeypatch.setattr(step, "MAX_SKIPPED_FRACTION", 0.5)  # 1 of 3 missing is fine here

    step.main()
    out = step.paths.index_dir("images")
    meta = json.loads((out / step.META_FILE).read_text())
    assert meta["status"] == "built"
    assert (meta["count"], meta["artworks"], meta["skipped"], meta["skipped_ids"]) == (2, 3, 1, ["aic:3"])
    assert meta["image_fingerprint"] == image_fingerprint([painting(1), painting(2), painting(3, image=None)])
    assert json.loads((out / step.ID_MAP_FILE).read_text()) == {"0": "aic:1", "1": "aic:2"}
    assert fake_clip == [2]

    step.main()  # same data, model and images: skipped, CLIP not called again
    assert fake_clip == [2]

    monkeypatch.setenv("FORCE_REBUILD", "1")
    step.main()
    assert fake_clip == [2, 2]


def test_main_writes_no_index_when_the_images_are_missing(data, fake_clip, monkeypatch):
    write_catalog(data, [painting(n) for n in range(1, 5)])  # no image files at all
    with pytest.raises(SystemExit, match="No images could be read"):
        step.main()
    assert not (step.paths.index_dir("images") / step.META_FILE).exists()  # no "built" marker left behind
