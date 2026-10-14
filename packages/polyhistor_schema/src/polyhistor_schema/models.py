"""Shared data contracts.

These are the formats every piece of the pipeline agrees on. Change them only after
telling the whole team: a quiet change here breaks someone else's code.

Owners: Alex drafts `Artwork`; the tool formats (`SearchRequest`, `Candidate`) are agreed by
Kyle (who returns them) and Moksha (whose API exposes them).
"""

from typing import Literal

from pydantic import BaseModel, Field

FoundBy = Literal["text", "image", "keyword", "subject"]


class Artwork(BaseModel):
    """One painting in the catalog. Produced by Alex's preprocess step."""

    artwork_id: str = Field(description='Namespaced id, e.g. "aic:20684"')
    source: str = Field(default="aic", description="Holding collection; kept so others can be added later")
    title: str
    artist: str | None = None
    date_display: str | None = Field(default=None, description='As shown in the UI, e.g. "c. 1882-86"')
    date_start: int | None = Field(default=None, description="Numeric start year, for filters")
    date_end: int | None = Field(default=None, description="Numeric end year, for filters")
    medium: str | None = None
    place_of_origin: str | None = None
    style: str | None = None
    subjects: list[str] = Field(default_factory=list, description="AIC subject and theme terms")
    description: str | None = None
    description_license: str = Field(default="CC-BY-4.0", description="AIC descriptions are CC-BY 4.0")
    image_url: str | None = Field(default=None, description="IIIF URL")
    image_local_path: str | None = Field(default=None, description="Path relative to the dataset folder")
    rights_status: str = Field(default="public_domain")
    source_url: str = Field(description="The artwork's page on artic.edu")
    dataset_version: str

    @classmethod
    def from_row(cls, row: dict) -> "Artwork":
        """Build from a pandas/parquet row: turns NaN into None and arrays into lists."""
        clean = {}
        for key, value in row.items():
            if isinstance(value, float) and value != value:  # NaN
                value = None
            elif key == "subjects":
                value = [] if value is None else [str(s) for s in value]
            clean[key] = value
        return cls(**clean)


class DocumentChunk(BaseModel):
    """One chunk of text stored in the vector database. Produced by Benedict's index_text step."""

    chunk_id: str = Field(description='e.g. "aic:20684#0"')
    artwork_id: str
    doc_type: str = Field(default="aic_catalog", description='"aic_catalog" now; "wikipedia" when enrichment lands')
    text: str
    source_url: str
    license: str
    chunk_index: int
    date_start: int | None = None
    dataset_version: str
    embedding_model: str


class SearchFilters(BaseModel):
    """Optional filters every search tool accepts. Unused in MS2, but in the signatures so MS3 needs no changes."""

    date_from: int | None = None
    date_to: int | None = None


class SearchRequest(BaseModel):
    """Body of POST /search."""

    query: str = Field(min_length=1)
    mode: Literal["text", "image", "combined"] = "combined"
    top_k: int = Field(default=10, ge=1, le=50)
    filters: SearchFilters = Field(default_factory=SearchFilters)


class Candidate(BaseModel):
    """What every search tool returns, one per painting. Produced by Kyle's search functions."""

    artwork_id: str
    score: float
    found_by: list[FoundBy] = Field(description="Which tools found it; a list so merged results keep both")
    matched_text: str | None = Field(default=None, description="Matching snippet, for explanations")
    source_url: str | None = None


class SearchResult(Candidate):
    """What the API returns: a Candidate plus the full catalog record for display."""

    artwork: Artwork


class Versions(BaseModel):
    """Returned by GET /health and written into logs, so every result traces to its data and models."""

    dataset_version: str
    clip_model: str
    text_embedding_model: str
    git_commit: str
