"""search_images (polyhistor_search.images): the paintings whose images are nearest to a text query, or to another
painting. Hermetic: a five-painting, 4-dimensional FAISS index and its catalog in a temporary DATA_DIR, with CLIP's
text encoder replaced by one fixed vector per query, so it runs in `make test-api` and in CI without the model."""

import json

import faiss
import numpy as np
import pandas as pd
import pytest
from polyhistor_schema import SearchFilters
from polyhistor_search import images

MODEL = {"clip_model": "toy-clip", "pretrained": "toy", "weights_revision": "rev1"}

# artwork_id, title, date_start, image vector. First axis: street scenes. Third axis: landscapes.
PAINTINGS = [
    ("aic:1", "Paris Street; Rainy Day", 1877, [1, 0, 0, 0]),
    ("aic:2", "Boulevard at Night", 1897, [0.9, 0.436, 0, 0]),
    ("aic:3", "A Quiet Landscape", 1665, [0, 0, 1, 0]),
    ("aic:4", "Street, undated", None, [0.8, 0, 0.6, 0]),
    ("wikiart:5", "Still Life", 1920, [0, 0, 0, 1]),
]
STREET, LANDSCAPE = [1, 0, 0, 0], [0, 0, 1, 0]


def fake_embed_text(text: str) -> np.ndarray:
    """Stands in for CLIP's text encoder: a query about streets points along the first axis, any other along the
    third."""
    return np.array(STREET if "street" in text else LANDSCAPE, dtype="float32")


@pytest.fixture
def toy_index(tmp_path, monkeypatch):
    """A five-painting image index on disk, as index-images would have saved it, and the catalog beside it."""
    data = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("DATA_VERSION", "toy")
    folder = data / "indexes" / "toy" / "images"
    folder.mkdir(parents=True)

    ids = [p[0] for p in PAINTINGS]
    vectors = np.array([p[3] for p in PAINTINGS], dtype="float32")
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    index = faiss.IndexFlatIP(4)
    index.add(vectors)
    faiss.write_index(index, str(folder / "faiss.index"))
    (folder / "id_map.json").write_text(json.dumps({str(row): a for row, a in enumerate(ids)}))
    np.save(folder / "embeddings.npy", vectors)
    meta = {
        "status": "built",
        **MODEL,
        "count": len(ids),
        "files": {"index": "faiss.index", "id_map": "id_map.json", "embeddings": "embeddings.npy"},
    }
    (folder / "index_meta.json").write_text(json.dumps(meta))

    catalog = data / "processed" / "toy"
    catalog.mkdir(parents=True)
    pd.DataFrame(
        {
            "artwork_id": ids,
            "title": [p[1] for p in PAINTINGS],
            "date_start": pd.array([p[2] for p in PAINTINGS], dtype="Int64"),
            "source_url": [f"https://example.org/{a}" for a in ids],
        }
    ).to_parquet(catalog / "artworks.parquet", index=False)

    monkeypatch.setattr(images, "model_info", lambda: dict(MODEL))
    monkeypatch.setattr(images, "embed_text", fake_embed_text)
    images._index_meta.cache_clear()
    images._index.cache_clear()
    yield folder
    images._index_meta.cache_clear()  # the index loads once per process: don't leave the toy one for other tests
    images._index.cache_clear()


def found(results) -> list[str]:
    return [c.artwork_id for c in results]


# --- a text query ---


def test_a_text_query_returns_the_nearest_images_first(toy_index):
    results = images.search_images(text="a rainy street", top_k=3)
    assert found(results) == ["aic:1", "aic:2", "aic:4"]
    assert [c.score for c in results] == pytest.approx([1.0, 0.9, 0.8], abs=1e-3), "score is the cosine similarity"


def test_a_result_says_how_it_was_found_and_links_to_the_catalog_record(toy_index):
    best = images.search_images(text="a rainy street", top_k=1)[0]
    assert best.found_by == ["image"]
    assert best.source_url == "https://example.org/aic:1"
    assert best.matched_text is None, "an image match has no text snippet"


def test_top_k_limits_the_list_and_a_small_index_returns_what_it_has(toy_index):
    assert len(images.search_images(text="a rainy street", top_k=2)) == 2
    assert len(images.search_images(text="a rainy street", top_k=50)) == 5


# --- more like this ---


def test_more_like_this_leaves_the_painting_itself_out_and_still_fills_top_k(toy_index, monkeypatch):
    def no_encoder(text):
        raise AssertionError("more like this uses the painting's saved vector, not the text encoder")

    monkeypatch.setattr(images, "embed_text", no_encoder)
    results = images.search_images(artwork_id="aic:1", top_k=2)
    assert found(results) == ["aic:2", "aic:4"]
    assert "aic:1" not in found(images.search_images(artwork_id="aic:1", top_k=50))


def test_more_like_this_works_when_the_painting_itself_is_outside_the_date_filter(toy_index):
    results = images.search_images(artwork_id="aic:1", filters=SearchFilters(date_from=1890), top_k=2)
    assert found(results) == ["aic:2", "wikiart:5"]


# --- date filters ---


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        (SearchFilters(date_from=1800), ["aic:1", "aic:2", "wikiart:5"]),
        (SearchFilters(date_to=1700), ["aic:3"]),
        (SearchFilters(date_from=1870, date_to=1880), ["aic:1"]),
        (SearchFilters(date_from=1877, date_to=1897), ["aic:1", "aic:2"]),  # both ends are included
        (SearchFilters(date_from=2000), []),
    ],
)
def test_date_filters_keep_only_paintings_that_start_in_the_range(toy_index, filters, expected):
    assert found(images.search_images(text="a rainy street", filters=filters, top_k=5)) == expected


def test_a_painting_without_a_date_is_found_only_when_no_date_filter_is_set(toy_index):
    assert "aic:4" in found(images.search_images(text="a rainy street", top_k=5))
    assert "aic:4" in found(images.search_images(text="a rainy street", filters=SearchFilters(), top_k=5))
    everything_dated = SearchFilters(date_from=0, date_to=3000)
    assert "aic:4" not in found(images.search_images(text="a rainy street", filters=everything_dated, top_k=5))


def test_the_filter_is_applied_before_the_search_so_the_list_is_still_full(toy_index):
    # The two nearest images to a landscape query are from 1665 and undated. Filtering after the search would
    # return nothing for "from 1800"; searching only the allowed paintings returns two of the three from 1800 on.
    assert found(images.search_images(text="a landscape", top_k=2)) == ["aic:3", "aic:4"]
    results = images.search_images(text="a landscape", filters=SearchFilters(date_from=1800), top_k=2)
    assert len(results) == 2
    assert set(found(results)) <= {"aic:1", "aic:2", "wikiart:5"}


# --- refusing a bad call or a bad index ---


@pytest.mark.parametrize("arguments", [{}, {"text": "a rainy street", "artwork_id": "aic:1"}])
def test_it_takes_a_text_or_a_painting_and_not_both_or_neither(toy_index, arguments):
    with pytest.raises(ValueError, match="either text or artwork_id"):
        images.search_images(**arguments)


def test_more_like_this_refuses_a_painting_without_an_image_vector(toy_index):
    with pytest.raises(ValueError, match="aic:999 has no image vector"):
        images.search_images(artwork_id="aic:999")


def test_it_says_when_no_image_index_is_built(toy_index):
    (toy_index / "index_meta.json").unlink()
    with pytest.raises(RuntimeError, match="No image index built for toy"):
        images.search_images(text="a rainy street")


def test_it_refuses_an_index_built_with_another_clip_model(toy_index, monkeypatch):
    monkeypatch.setattr(images, "model_info", lambda: {**MODEL, "weights_revision": "rev2"})
    with pytest.raises(RuntimeError, match=r"another CLIP model.*weights_revision"):
        images.search_images(text="a rainy street")


def test_it_refuses_index_files_that_disagree_on_how_many_paintings_there_are(toy_index):
    ids = [p[0] for p in PAINTINGS][:-1]
    (toy_index / "id_map.json").write_text(json.dumps({str(row): a for row, a in enumerate(ids)}))
    with pytest.raises(RuntimeError, match="Image index files disagree: faiss 5, id_map 4"):
        images.search_images(text="a rainy street")


# --- loading ---


def test_the_index_loads_once_and_warm_up_loads_it_with_the_model(toy_index, monkeypatch):
    loaded = []
    monkeypatch.setattr(images, "load_model", lambda: loaded.append("clip"))
    images.warm_up()
    assert loaded == ["clip"]
    assert images._index() is images._index()
    assert images._index()["ids"] == [p[0] for p in PAINTINGS]
