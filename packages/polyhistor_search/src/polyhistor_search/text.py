"""Meaning search over Benedict's ChromaDB collection. Owner: Kyle.

To implement:
  1. Embed `query` with the SAME model Benedict used (TEXT_EMBEDDING_MODEL).
  2. Query the ChromaDB collection for the nearest chunks (ask for more than top_k; several chunks
     can belong to one painting). Apply filters via chunk metadata (date_start).
  3. Keep each painting's best chunk, sort by score, return top_k Candidates with
     found_by=["text"] and the chunk text as matched_text.
"""

from polyhistor_schema import Candidate, SearchFilters


def search_text(query: str, filters: SearchFilters | None = None, top_k: int = 10) -> list[Candidate]:
    raise NotImplementedError("search_text is not built yet (Kyle)")
