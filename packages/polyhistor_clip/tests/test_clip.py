"""polyhistor_clip: normalized vectors, the embedding helpers, model_info, and the macOS OpenMP restart.
Run with `make test-polyhistor-clip` (inside the index-images container, which has the package installed). A fake
model stands in for CLIP, so nothing is loaded or downloaded. The one test that loads the real model is marked
`system`: run it with `make test-polyhistor-clip ARGS="-m system --no-cov"` (the weights are baked into the image, offline)."""

import os
import sys

import numpy as np
import polyhistor_clip as clip
import pytest
import torch
from PIL import Image


class FakeModel:
    """Returns vectors of the right size but not of length 1, so the tests can see the normalizing."""

    def encode_image(self, batch):
        return torch.arange(1, batch.shape[0] * clip.EMBEDDING_DIM + 1, dtype=torch.float32).reshape(batch.shape[0], -1)

    def encode_text(self, tokens):
        return torch.full((tokens.shape[0], clip.EMBEDDING_DIM), 3.0)


def fake_preprocess(image):
    assert image.mode == "RGB"  # embed_images converts every image to RGB before CLIP's transform
    return torch.zeros(3, 4, 4)


def fake_tokenizer(texts):
    return torch.zeros(len(texts), 77, dtype=torch.long)


@pytest.fixture
def fake_clip(monkeypatch):
    monkeypatch.setattr(clip, "load_model", lambda: (FakeModel(), fake_preprocess, fake_tokenizer))


def lengths(vectors):
    return np.linalg.norm(vectors, axis=-1)


def test_normalized_gives_float32_vectors_of_length_one():
    out = clip._normalized(torch.tensor([[3.0, 4.0], [0.0, 2.0]], dtype=torch.float64))
    assert isinstance(out, np.ndarray) and out.dtype == np.float32
    np.testing.assert_allclose(out, [[0.6, 0.8], [0.0, 1.0]], rtol=1e-6)


def test_embed_images_returns_one_unit_vector_per_image_in_any_colour_mode(fake_clip):
    images = [Image.new("RGB", (8, 8)), Image.new("L", (8, 8)), Image.new("RGBA", (8, 8))]
    vectors = clip.embed_images(images)
    assert vectors.shape == (3, clip.EMBEDDING_DIM)
    np.testing.assert_allclose(lengths(vectors), 1.0, rtol=1e-5)


def test_embed_image_takes_a_path_or_an_image(fake_clip, tmp_path):
    path = tmp_path / "painting.jpg"
    Image.new("RGB", (8, 8), (200, 30, 30)).save(path)
    from_path, from_str, from_image = (
        clip.embed_image(path),
        clip.embed_image(str(path)),
        clip.embed_image(Image.open(path)),
    )
    assert from_path.shape == (clip.EMBEDDING_DIM,)
    np.testing.assert_array_equal(from_path, from_str)
    np.testing.assert_array_equal(from_path, from_image)


def test_embed_texts_and_embed_text_return_unit_vectors(fake_clip):
    batch = clip.embed_texts(["a rainy street", "a quiet harbour"])
    one = clip.embed_text("a rainy street")
    assert batch.shape == (2, clip.EMBEDDING_DIM) and one.shape == (clip.EMBEDDING_DIM,)
    np.testing.assert_allclose(lengths(batch), 1.0, rtol=1e-5)
    np.testing.assert_allclose(one, batch[0])


def test_model_info_names_the_pinned_model():
    """index_meta.json records this, and image search refuses an index whose model differs."""
    info = clip.model_info()
    assert info["clip_model"] == "ViT-B-32" and info["pretrained"] == "laion2b_s34b_b79k"
    assert info["weights_revision"] == clip.WEIGHTS_REVISION and len(clip.WEIGHTS_REVISION) == 40
    assert info["embedding_dim"] == 512
    assert clip.CLIP_MODEL == "ViT-B-32/laion2b_s34b_b79k"


# ---------------------------------------------------------------------------- the macOS OpenMP restart
@pytest.fixture
def mac(monkeypatch):
    """Pretend to be macOS, with no restart yet; records the restart instead of doing it."""
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("DYLD_LIBRARY_PATH", raising=False)
    monkeypatch.delenv("POLYHISTOR_OPENMP_RESTARTED", raising=False)
    restarts = []
    monkeypatch.setattr(os, "execv", lambda exe, argv: restarts.append((exe, argv)))
    return restarts


def torch_lib():
    return os.path.join(os.path.dirname(torch.__file__), "lib")


def test_openmp_fix_does_nothing_on_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "execv", lambda *a: pytest.fail("restarted on Linux"))
    clip.use_one_openmp_on_macos()


def test_openmp_fix_restarts_once_with_torchs_lib_folder_first(mac, monkeypatch):
    monkeypatch.setenv("DYLD_LIBRARY_PATH", "/opt/other")
    clip.use_one_openmp_on_macos()
    assert len(mac) == 1 and mac[0][0] == sys.executable
    assert os.environ["DYLD_LIBRARY_PATH"] == f"{torch_lib()}:/opt/other"
    assert os.environ["POLYHISTOR_OPENMP_RESTARTED"] == "1"


def test_openmp_fix_does_nothing_after_the_restart(mac, monkeypatch):
    monkeypatch.setenv("DYLD_LIBRARY_PATH", torch_lib())
    clip.use_one_openmp_on_macos()
    assert mac == []


def test_openmp_fix_stops_instead_of_restarting_forever(mac, monkeypatch):
    """If macOS stripped DYLD_LIBRARY_PATH during the restart, a second restart would loop: stop with advice."""
    monkeypatch.setenv("POLYHISTOR_OPENMP_RESTARTED", "1")
    with pytest.raises(SystemExit, match="did not survive the restart"):
        clip.use_one_openmp_on_macos()
    assert mac == []


# ---------------------------------------------------------------------------- the real model
@pytest.mark.system
def test_real_model_puts_matching_text_and_image_closest():
    """The real CLIP: a plain red image is closer to "red" than to "blue". Not in make test (loads the model)."""
    red = clip.embed_image(Image.new("RGB", (224, 224), (220, 20, 20)))
    texts = clip.embed_texts(["a plain red square", "a plain blue square"])
    assert red.shape == (512,) and abs(np.linalg.norm(red) - 1) < 1e-3
    assert red @ texts[0] > red @ texts[1]
