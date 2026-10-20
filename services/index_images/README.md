# index-images

Embeds every painting's image with CLIP and stores the vectors in a FAISS index. Owner: Andrew.

- Model: OpenCLIP ViT-B-32 (`laion2b_s34b_b79k`), pinned in `packages/polyhistor_clip`; weights are baked into the image at build time and the container runs offline.
- Vectors are normalized to length 1, so FAISS's inner product (`IndexFlatIP`) is the cosine similarity.
- Unreadable or missing images are skipped and listed; more than 5% skipped stops the step (the images weren't downloaded).

| | |
| --- | --- |
| Reads | the catalog and `data/processed/<v>/images/` |
| Writes | `data/indexes/<v>/images/`: `faiss.index`, `id_map.json` (row → `artwork_id`), `embeddings.npy`, `index_meta.json` (written last) |
| Skips when | `index_meta.json` says `built` for the same data version, CLIP model and image files (a fingerprint of every image) |
| Settings | `DATA_VERSION`, `FORCE_REBUILD` |

## Run it

Needs the catalog and images in `data/processed/<DATA_VERSION>/` (`make pull-data`, or preprocess).

```bash
docker compose up --build --no-deps index-images                  # build, or skip if already built
FORCE_REBUILD=1 docker compose up --build --no-deps index-images  # rebuild even if built
make test-index-images                                            # this service's tests
```
