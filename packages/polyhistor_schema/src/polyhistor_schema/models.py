"""Shared data contracts.

These are the formats every piece of the pipeline agrees on. Change them only after
telling the whole team: a quiet change here breaks someone else's code.

Owners: Alex drafts `Artwork`; the tool formats (`SearchRequest`, `Candidate`) are agreed by
Kyle (who returns them) and Moksha (whose API exposes them).
"""

from typing import Literal

from pydantic import BaseModel, Field

FoundBy = Literal["text", "image"]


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
    """Optional filters every search tool accepts: the painting's start year must fall in [date_from, date_to]."""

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


# ---------------------------------------------------------------------------- tags (Alex's tag service)
class PaintingTags(BaseModel):
    """One painting's LLM tags, one line of data/tags/<prompt version>/<source>-<version>.jsonl (services/tag)."""

    model_config = {"extra": "ignore"}

    artwork_id: str
    object_type: str | None = None
    subjects: list[str] = Field(default_factory=list)
    themes: list[str] = Field(default_factory=list)
    mood: str | None = None
    period: str | None = None
    place: str | None = None
    context: list[str] = Field(default_factory=list)
    basis: str = Field(default="metadata", description='"image+metadata" if the tagger saw the image')
    model: str | None = None
    prompt_version: str | None = None


class ArtworkWithTags(Artwork):
    """An Artwork plus its tags, if it has any: what the exact-lookup endpoint returns."""

    tags: PaintingTags | None = None


# ---------------------------------------------------------------------------- the agent layer
# Lens sub-agents each return a LensResult; the orchestrator merges them into a ConceptGraph and an exhibit.
# Lenses are named by their prompt files (services/agent/src/prompts/<lens>.md), so a new lens is a new file.

EvidenceKind = Literal["catalog", "tags", "web", "image", "knowledge"]


class Evidence(BaseModel):
    """Why a painting belongs to a theme, and where that comes from."""

    kind: EvidenceKind = Field(description="catalog: the catalog description · tags: the painting's LLM tags · "
                                           "web: a web source · image: what the agent saw in the image · "
                                           "knowledge: the model's own art-historical knowledge")
    detail: str = Field(description="The quote, the tags, or the observation")
    source_url: str | None = None


class Theme(BaseModel):
    """A node on the concept graph's ring: one idea a lens found in the brief."""

    theme_id: str = Field(description='"<lens>:<slug>", e.g. "historical:haussmanns-boulevards"')
    lens: str
    name: str
    description: str
    queries: list[str] = Field(default_factory=list, description="The searches the agent ran for it")


class PaintingLink(BaseModel):
    """An edge of the concept graph: a painting and a theme, with the reason and its evidence."""

    artwork_id: str
    theme_id: str
    strength: float = Field(ge=0, le=1, description="How strongly the painting expresses the theme")
    explanation: str
    evidence: list[Evidence] = Field(min_length=1)

    @property
    def support(self) -> Literal["grounded", "web", "inferred"]:
        """grounded: the catalog text or tags say so · web: a web source does · inferred: only the image or the
        model's knowledge (the dashed lines in the wireframe)."""
        kinds = {e.kind for e in self.evidence}
        return "grounded" if kinds & {"catalog", "tags"} else "web" if "web" in kinds else "inferred"


class LensResult(BaseModel):
    """What every lens sub-agent returns: its themes, the paintings it links to them, and a short summary."""

    lens: str
    summary: str
    themes: list[Theme]
    links: list[PaintingLink]


class ExhibitRequest(BaseModel):
    """Body of POST /exhibits (the agent service)."""

    brief: str = Field(min_length=1)
    lenses: list[str] | None = Field(default=None, description="Which lenses to run; all of them by default")
    exhibit_size: int = Field(default=10, ge=1, le=30)
    filters: SearchFilters = Field(default_factory=SearchFilters)


class ConceptGraph(BaseModel):
    """Themes, the candidate pool, and every link between them: what the concept graph draws."""

    themes: list[Theme]
    artwork_ids: list[str] = Field(description="The candidate pool")
    links: list[PaintingLink]


class ExhibitResponse(BaseModel):
    """What POST /exhibits returns."""

    brief: str
    exhibit: list[str] = Field(description="The chosen paintings, in order")
    graph: ConceptGraph
    lens_summaries: dict[str, str]
    failed_lenses: dict[str, str] = Field(default_factory=dict, description="Lenses that failed, with the reason")
