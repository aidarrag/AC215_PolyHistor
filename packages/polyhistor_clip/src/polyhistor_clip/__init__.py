"""The pinned CLIP model, shared by Andrew's image index and Kyle's image search. Owner: Andrew.

Images and text queries must be embedded with exactly the same model and preprocessing, or their vectors don't
compare. Both sides import this package instead of loading CLIP themselves:

    from polyhistor_clip import embed_text, embed_image
    embed_text("people with umbrellas on a wet city street")   # -> np.ndarray, shape (512,), length 1
    embed_image("data/processed/data-v1/images/20684.jpg")     # path or PIL image -> same

Vectors are float32 and L2-normalized, so the inner product of two of them is their cosine similarity.
The model loads once per process, on first use (call load_model() to load it up front).

Weights: OpenCLIP ViT-B-32 trained on LAION-2B (laion2b_s34b_b79k), downloaded from the Hugging Face Hub at a pinned
commit. In Docker they are baked into the image at build time (HF_HOME), so containers run offline.
"""

import importlib.util
import os
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import open_clip
import torch
from huggingface_hub import hf_hub_download
from PIL import Image

MODEL_NAME = "ViT-B-32"
PRETRAINED = "laion2b_s34b_b79k"
CLIP_MODEL = f"{MODEL_NAME}/{PRETRAINED}"  # the CLIP_MODEL value in .env and every log line
WEIGHTS_REPO = "laion/CLIP-ViT-B-32-laion2B-s34B-b79K"
WEIGHTS_REVISION = "1a25a446712ba5ee05982a381eed697ef9b435cf"  # Hugging Face commit, Jan 2025
WEIGHTS_FILE = "open_clip_model.safetensors"
EMBEDDING_DIM = 512


def use_one_openmp_on_macos() -> None:
    """macOS only; call it first thing in any program that uses CLIP and FAISS together.

    The macOS wheels of torch and faiss-cpu each bundle their own libomp, and two OpenMP runtimes in one process
    crash (a segfault, or "OMP: Error #15"). This restarts the process once with DYLD_LIBRARY_PATH pointing at torch's
    lib folder, so faiss loads torch's libomp and there is only one. Linux (Docker) doesn't need it: it returns at once.
    """
    if sys.platform != "darwin":
        return
    torch_lib = str(Path(importlib.util.find_spec("torch").origin).parent / "lib")
    current = os.environ.get("DYLD_LIBRARY_PATH", "")
    if torch_lib in current.split(":"):
        return
    if os.environ.get("POLYHISTOR_OPENMP_RESTARTED"):
        raise SystemExit(
            "DYLD_LIBRARY_PATH did not survive the restart (macOS strips it for system Pythons); "
            f"run with DYLD_LIBRARY_PATH={torch_lib} set yourself"
        )
    os.environ["DYLD_LIBRARY_PATH"] = ":".join(p for p in [torch_lib, current] if p)
    os.environ["POLYHISTOR_OPENMP_RESTARTED"] = "1"
    os.execv(sys.executable, sys.orig_argv)


@lru_cache(maxsize=1)
def load_model():
    """(model, preprocess, tokenizer), loaded once. preprocess is CLIP's own image transform (resize, crop, normalize)."""
    weights = hf_hub_download(WEIGHTS_REPO, WEIGHTS_FILE, revision=WEIGHTS_REVISION)
    model, _, preprocess = open_clip.create_model_and_transforms(MODEL_NAME, pretrained=weights)
    model.eval()
    return model, preprocess, open_clip.get_tokenizer(MODEL_NAME)


def _normalized(features: torch.Tensor) -> np.ndarray:
    features = features / features.norm(dim=-1, keepdim=True)
    return features.cpu().float().numpy()


def embed_images(images: list[Image.Image]) -> np.ndarray:
    """A batch of PIL images -> (n, 512) normalized vectors. Images are converted to RGB first."""
    model, preprocess, _ = load_model()
    batch = torch.stack([preprocess(im.convert("RGB")) for im in images])
    with torch.no_grad():
        return _normalized(model.encode_image(batch))


def embed_image(image: str | Path | Image.Image) -> np.ndarray:
    """One image (a path or a PIL image) -> (512,) normalized vector."""
    if isinstance(image, Image.Image):
        return embed_images([image])[0]
    with Image.open(image) as im:
        return embed_images([im])[0]


def embed_texts(texts: list[str]) -> np.ndarray:
    """A batch of texts -> (n, 512) normalized vectors (CLIP reads at most 77 tokens; longer text is cut)."""
    model, _, tokenizer = load_model()
    with torch.no_grad():
        return _normalized(model.encode_text(tokenizer(texts)))


def embed_text(query: str) -> np.ndarray:
    """One text query -> (512,) normalized vector, comparable with the image vectors."""
    return embed_texts([query])[0]


def model_info() -> dict:
    """What to record in index_meta.json so a reader can check it is using the same model."""
    return {
        "clip_model": MODEL_NAME,
        "pretrained": PRETRAINED,
        "weights_repo": WEIGHTS_REPO,
        "weights_revision": WEIGHTS_REVISION,
        "weights_file": WEIGHTS_FILE,
        "open_clip_version": open_clip.__version__,
        "embedding_dim": EMBEDDING_DIM,
    }


__all__ = [
    "CLIP_MODEL",
    "EMBEDDING_DIM",
    "MODEL_NAME",
    "PRETRAINED",
    "embed_image",
    "embed_images",
    "embed_text",
    "embed_texts",
    "load_model",
    "model_info",
    "use_one_openmp_on_macos",
]
