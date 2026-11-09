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
    description_source: str | None = Field(default=None, description='"catalog": a curator wrote it (AIC) · '
                                           '"generated": a model wrote it from the image and metadata (WikiArt, '
                                           'services/describe) · None: no description')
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

EvidenceKind = Literal["catalog", "generated", "tags", "web", "image", "knowledge"]


class Evidence(BaseModel):
    """Why a painting belongs to a theme, and where that comes from."""

    kind: EvidenceKind = Field(description="catalog: a curator-written catalog description (AIC) · generated: a "
                                           "model-written description (WikiArt, description_source=\"generated\") · "
                                           "tags: the painting's LLM tags · web: a web source · image: what the agent "
                                           "saw in the image · knowledge: the model's own art-historical knowledge")
    detail: str = Field(description="The quote, the tags, or the observation")
    source_url: str | None = None


class Theme(BaseModel):
    """A node on the concept graph's ring: one idea a lens found in the brief."""

    theme_id: str = Field(description='"<lens>:<slug>", e.g. "historical:haussmanns-boulevards"')
    lens: str
    name: str
    description: str = Field(description="What the theme is")
    rationale: str = Field(default="", description="Why this theme answers the brief, from this lens")


class PaintingLink(BaseModel):
    """An edge of the concept graph: a painting and a theme, with the reason and its evidence."""

    artwork_id: str
    theme_id: str
    strength: float = Field(ge=0, le=1, description="How strongly the painting expresses the theme")
    explanation: str
    evidence: list[Evidence] = Field(min_length=1)
    added_by: Literal["lens", "orchestrator"] = Field(
        default="lens", description="lens: the lens that made the theme · orchestrator: cross-linked afterwards")

    @property
    def support(self) -> Literal["grounded", "web", "inferred"]:
        """grounded: something in our data says so (the catalog text, a generated description, the tags) · web: a web
        source does · inferred: only the image or the model's knowledge (the dashed lines in the wireframe).
        Generated descriptions count as grounded like the tags (both are in the data and checkable); the orchestrator's
        criteria still rank them below a curator's text (src/selection.py EVIDENCE_RANK)."""
        kinds = {e.kind for e in self.evidence}
        return "grounded" if kinds & {"catalog", "generated", "tags"} else "web" if "web" in kinds else "inferred"


class ToolCall(BaseModel):
    """One tool call a lens made, recorded by the code (not the model's own account)."""

    turn: int
    name: str
    arguments: dict
    is_error: bool = False
    artwork_ids: list[str] = Field(default_factory=list, description="Paintings the call returned")


class LensResult(BaseModel):
    """What every lens sub-agent returns: its themes, the paintings it links to them, how it got there."""

    lens: str
    summary: str = Field(description="Two or three sentences: what this lens found")
    reasoning: str = Field(default="", description="How the lens read the brief, which ideas it weighed, why it "
                                                   "chose these themes, and what the collection lacked")
    themes: list[Theme]
    links: list[PaintingLink]
    pairs: list["Pair"] = Field(default_factory=list, description="Its strongest painting-to-painting relations")
    tool_calls: list[ToolCall] = Field(default_factory=list)


class Pair(BaseModel):
    """Two paintings that say something together: an edge between paintings, typed by a lens's vocabulary
    ("artist:influence", "historical:counterpoint", "visual:echo", ...; each lens's prompt file lists its types)."""

    a: str = Field(description="artwork_id")
    b: str = Field(description="artwork_id")
    type: str = Field(description='"<lens>:<relation>", a type from that lens\'s list')
    explanation: str = Field(description="One sentence: what the two say together")
    evidence: list[Evidence] = Field(min_length=1)
    proposed_by: str = Field(default="", description="The lens that proposed it, or \"curator\"")


class ExhibitRequest(BaseModel):
    """Body of POST /exhibits (the agent service)."""

    brief: str = Field(min_length=1)
    lenses: list[str] | None = Field(default=None, description="Which lenses to run; all of them by default")
    exhibit_size: int = Field(default=10, ge=1, le=30)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    debug: bool = Field(default=False, description="Include each lens's full trace (what it said and every tool call)")


class ConceptGraph(BaseModel):
    """Themes, the candidate pool, and every link between them: what the concept graph draws."""

    themes: list[Theme]
    artwork_ids: list[str] = Field(description="The candidate pool")
    links: list[PaintingLink]


class PaintingSummary(BaseModel):
    """Enough to show a painting in a list: the agents' results carry these for every painting in the pool."""

    artwork_id: str
    title: str
    artist: str | None = None
    date: str | None = None


class TraceTurn(BaseModel):
    """One turn of a lens's conversation, for debugging: what Claude said, and the tools it called."""

    turn: int
    text: str = Field(default="", description="What Claude wrote this turn (its stated reasoning)")
    calls: list[dict] = Field(default_factory=list, description="name, arguments, is_error, result (shortened)")


class PaintingCriteria(BaseModel):
    """Facts about a candidate, computed by code before the curator chooses (and shown so its choice can be checked)."""

    fit: float = Field(description="Its strongest link's strength")
    evidence: str = Field(description="Its best evidence kind: catalog > web > generated > tags > image > knowledge")
    agreement: int = Field(description="How many lenses link to it (after cross-linking)")
    neighbours: list[str] = Field(default_factory=list, description="Its most image-similar paintings in the pool")


class Section(BaseModel):
    """One idea of the exhibit: themes from several lenses, rated by how central it is to the brief."""

    section_id: str = Field(description='"s1", "s2", ...')
    title: str
    idea: str = Field(description="Two or three sentences: the idea, as a wall text")
    rating: Literal["core", "supporting"]
    theme_ids: list[str]
    slots: int = Field(description="How many exhibit paintings it gets")
    why: str = Field(description="Why this rating and this many slots")


class Pick(BaseModel):
    """A painting in the exhibit: its section, its role there, and why the curator chose it."""

    artwork_id: str
    section_id: str
    role: Literal["anchor", "support", "bridge"] = Field(description="anchor: best states the section's idea (one "
                                                                     "per section) · support · bridge: also ties to "
                                                                     "another section")
    reason: str


class ExhibitResponse(BaseModel):
    """What POST /exhibits returns."""

    brief: str
    exhibit: list[str] = Field(description="The chosen paintings, in order")
    graph: ConceptGraph
    lenses: dict[str, LensResult] = Field(default_factory=dict, description="Each lens's full result, reasoning included")
    paintings: dict[str, PaintingSummary] = Field(default_factory=dict, description="Title, artist, date of each painting in the pool")
    failed_lenses: dict[str, str] = Field(default_factory=dict, description="Lenses that failed, with the reason")
    weights: dict[str, float] = Field(default_factory=dict, description="The orchestrator's weight per lens: how much "
                                      "the brief calls for that lens (the brain node); sums to 1. Empty until "
                                      "the brain node exists")
    scores: dict[str, float] = Field(default_factory=dict, description="The orchestrator's fused score per painting in "
                                     "the pool (what ordered the exhibit), so the page can rank and explain")
    # The curator's structure (services/agent/src/curator.py). curated_by "rule" means the curator call was skipped or
    # failed and the exhibit is the rule's choice (src/selection.py): then sections and picks are empty
    curated_by: Literal["curator", "rule"] = "rule"
    argument: str = Field(default="", description="How the brief was read and organised: the exhibit's opening text")
    sections: list[Section] = Field(default_factory=list)
    picks: list[Pick] = Field(default_factory=list, description="One per exhibit painting, in exhibit order")
    bench: dict[str, list[str]] = Field(default_factory=dict, description="Per section_id: alternates, best first")
    pairs: list[Pair] = Field(default_factory=list, description="Painting-to-painting edges among the exhibit and bench "
                                                              "(the lenses' and the curator's)")
    criteria: dict[str, PaintingCriteria] = Field(default_factory=dict, description="Per painting in the pool")
    traces: dict[str, list[TraceTurn]] | None = Field(default=None, description="Only with debug: each lens, turn by turn")


class RefineRequest(BaseModel):
    """Body of POST /exhibits/refine/jobs: re-run only the curator on an exhibit's existing research, with the user's
    instruction, keeping the paintings they chose."""

    exhibit: "ExhibitResponse" = Field(description="The exhibit as the page has it (its exhibit list after the user's edits)")
    feedback: str = Field(min_length=1, description='What to change, e.g. "drop the war idea, more Dutch painters"')
    keep: list[str] = Field(default_factory=list, description="Paintings that must stay in")
    exhibit_size: int | None = Field(default=None, ge=1, le=30, description="Default: the current exhibit's size")


LensResult.model_rebuild()   # LensResult names Pair, defined after it
