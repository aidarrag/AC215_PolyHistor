"""Facts about the candidates, and the rule that chooses an exhibit without an LLM. Owner: Moksha.

criteria()  per painting: fit (its strongest link), its best evidence kind, how many lenses link to it, and its image
            neighbours. Computed in code so the curator (src/curator.py) chooses from checkable facts, and the page
            can show them.
scores()    one number per painting for the page's ranking: its value on its own (below).
choose()    the fallback when the curator call is skipped (no API key, fake lenses) or fails: the most valuable
            painting, then the most valuable given that one, and so on, with at most MAX_PER_ARTIST per artist.

    value = Σ over its links:  strength × lens weight × evidence weight × REPEAT ^ (chosen paintings already on that
            theme)  +  AGREEMENT × (lenses linking to it − 1)

so a painting is worth more when it brings themes the exhibit lacks (and, once all are covered, the ones it has least
of), when several lenses connect to it, and when its links rest on our data rather than inference.
Lens weights: AGENT_LENS_WEIGHTS="artist=1,visual=1.2,..." (default 1 each).
"""

import os

from polyhistor_schema import ConceptGraph, PaintingCriteria, PaintingLink, PaintingSummary

EVIDENCE_WEIGHT = {"grounded": 1.0, "web": 0.9, "inferred": 0.7}     # by PaintingLink.support
# Best evidence first: a curator's text or a cited source, then model-written text in our data, then inference
EVIDENCE_RANK = ["catalog", "web", "generated", "tags", "image", "knowledge"]
REPEAT = 0.3          # a theme the exhibit already covers still counts, less each time: 1, 0.3, 0.09, ...
AGREEMENT = 0.5       # per extra lens that links to the painting
MAX_PER_ARTIST = 2


def lens_weights() -> dict[str, float]:
    pairs = [p.split("=") for p in os.environ.get("AGENT_LENS_WEIGHTS", "").split(",") if "=" in p]
    return {k.strip(): float(v) for k, v in pairs}


class Graph:
    """The graph, indexed for scoring."""

    def __init__(self, graph: ConceptGraph, paintings: dict[str, PaintingSummary] | None = None):
        self.graph = graph
        self.paintings = paintings or {}
        self.lens_of = {t.theme_id: t.lens for t in graph.themes}
        self.links: dict[str, list[PaintingLink]] = {}
        for link in graph.links:
            self.links.setdefault(link.artwork_id, []).append(link)
        self.weights = lens_weights()

    def artist(self, artwork_id: str) -> str | None:
        p = self.paintings.get(artwork_id)
        return p.artist if p and p.artist else None

    def lenses(self, artwork_id: str) -> list[str]:
        return sorted({self.lens_of[l.theme_id] for l in self.links.get(artwork_id, [])})

    def value(self, artwork_id: str, others: list[str]) -> float:
        """Its value given the other paintings already in the exhibit."""
        count: dict[str, int] = {}
        for o in others:
            for l in self.links.get(o, []):
                count[l.theme_id] = count.get(l.theme_id, 0) + 1
        score = sum(l.strength * self.weights.get(self.lens_of[l.theme_id], 1.0) * EVIDENCE_WEIGHT[l.support]
                    * REPEAT ** count.get(l.theme_id, 0) for l in self.links.get(artwork_id, []))
        return round(score + AGREEMENT * max(len(self.lenses(artwork_id)) - 1, 0), 4)


def criteria(graph: ConceptGraph, neighbours: dict[str, list] | None = None) -> dict[str, PaintingCriteria]:
    g, neighbours = Graph(graph), neighbours or {}
    out = {}
    for a, links in g.links.items():
        kinds = {e.kind for l in links for e in l.evidence}
        out[a] = PaintingCriteria(fit=max(l.strength for l in links),
                                  evidence=next((k for k in EVIDENCE_RANK if k in kinds), "knowledge"),
                                  agreement=len(g.lenses(a)),
                                  neighbours=[n[0] for n in neighbours.get(a, [])])
    return out


def scores(graph: ConceptGraph) -> dict[str, float]:
    """Each painting's value on its own, best first: what the page ranks the pool by."""
    g = Graph(graph)
    return dict(sorted(((a, g.value(a, [])) for a in g.links), key=lambda kv: -kv[1]))


def choose(graph: ConceptGraph, paintings: dict[str, PaintingSummary], size: int) -> list[str]:
    """The rule's exhibit: the most valuable painting, then the most valuable given that one, and so on."""
    g = Graph(graph, paintings)
    order = {a: i for i, a in enumerate(graph.artwork_ids)}   # ties go to the painting found first
    chosen: list[str] = []
    while len(chosen) < size:
        per_artist: dict[str, int] = {}
        for c in chosen:
            if g.artist(c):
                per_artist[g.artist(c)] = per_artist.get(g.artist(c), 0) + 1
        options = [a for a in g.links if a not in chosen and per_artist.get(g.artist(a), 0) < MAX_PER_ARTIST]
        if not options:
            break
        chosen.append(max(options, key=lambda a: (g.value(a, chosen), -order.get(a, len(order)))))
    return chosen
