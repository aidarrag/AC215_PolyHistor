"""The rule that chooses an exhibit without an LLM: the fallback when the curator call is skipped (no API key, fake
lenses) or fails its checks twice. Owner: Moksha.

scores()    each painting's value on its own: also the order in which the curator sees the candidates when there are
            more than its safety bound (src/curator.py MAX_CANDIDATES).
choose()    the most valuable painting, then the most valuable given that one, and so on.

    value = ( Σ over its links:  strength × evidence weight × REPEAT ^ (chosen paintings already on that theme)
              +  AGREEMENT × (lenses linking to it − 1) )
            × ARTIST_REPEAT ^ (chosen paintings by the same artist)

so a painting is worth more when it brings themes the exhibit lacks (and, once all are covered, the ones it has least
of), when several lenses found it, when its links rest on our data rather than inference, and when its artist isn't
in the exhibit yet. The artist factor is a penalty, not a cap: when the brief is about one artist, every lens links
that artist's works strongly and they still win.
"""

from polyhistor_schema import ConceptGraph, PaintingLink, PaintingSummary

EVIDENCE_WEIGHT = {"grounded": 1.0, "web": 0.9, "inferred": 0.7}     # by PaintingLink.support
REPEAT = 0.3          # a theme the exhibit already covers still counts, less each time: 1, 0.3, 0.09, ...
AGREEMENT = 0.5       # per extra lens that links to the painting
ARTIST_REPEAT = 0.5   # each work by an artist already in the exhibit halves the next one's value


class Graph:
    """The graph, indexed for scoring."""

    def __init__(self, graph: ConceptGraph, paintings: dict[str, PaintingSummary] | None = None):
        self.graph = graph
        self.paintings = paintings or {}
        self.lens_of = {t.theme_id: t.lens for t in graph.themes}
        self.links: dict[str, list[PaintingLink]] = {}
        for link in graph.links:
            self.links.setdefault(link.artwork_id, []).append(link)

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
        score = sum(l.strength * EVIDENCE_WEIGHT[l.support]
                    * REPEAT ** count.get(l.theme_id, 0) for l in self.links.get(artwork_id, []))
        score += AGREEMENT * max(len(self.lenses(artwork_id)) - 1, 0)
        artist = self.artist(artwork_id)
        same = sum(1 for o in others if artist and self.artist(o) == artist)
        return round(score * ARTIST_REPEAT ** same, 4)


def scores(graph: ConceptGraph) -> dict[str, float]:
    """Each painting's value on its own, best first."""
    g = Graph(graph)
    return dict(sorted(((a, g.value(a, [])) for a in g.links), key=lambda kv: -kv[1]))


def choose(graph: ConceptGraph, paintings: dict[str, PaintingSummary], size: int) -> list[str]:
    """The rule's exhibit: the most valuable painting, then the most valuable given that one, and so on."""
    g = Graph(graph, paintings)
    order = {a: i for i, a in enumerate(graph.artwork_ids)}   # ties go to the painting found first
    chosen: list[str] = []
    while len(chosen) < size:
        options = [a for a in g.links if a not in chosen]
        if not options:
            break
        chosen.append(max(options, key=lambda a: (g.value(a, chosen), -order.get(a, len(order)))))
    return chosen
