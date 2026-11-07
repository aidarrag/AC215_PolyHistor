"""Check a saved exhibit run for honest evidence, at no API cost. Owner: Benedict.

    uv run --no-project python services/agent/eval/check_run.py                         # the newest run
    uv run --no-project python services/agent/eval/check_run.py examples/exhibits/<run>.json

Reads each painting's catalog record and tags from the running API (`make api` or `make exhibit` leaves it up), so it
checks what the agent claims against what the data actually says:
  catalog   every quoted phrase is in the painting's catalog text (title, artist, medium, style, subjects, description);
            a quote may skip text with "..." and each piece is checked
  tags      at least one named tag is among the painting's tags
  web       the evidence has a source URL
  ids       every linked painting exists in the catalog
Per lens it also reports the evidence kinds, the links that rest on the model's knowledge alone, and, for the
literary lens, whether each explanation says if the painting depicts or evokes its reference.
Exits 1 when a catalog quote or a tag isn't in the data, or a painting doesn't exist.
"""

import argparse
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def norm(text: str) -> str:
    """Lowercase, no accents or punctuation, single spaces: so a quote matches whatever its quotes and spacing."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text)).strip()


def fetch(api: str, path: str) -> dict | None:
    try:
        with urllib.request.urlopen(f"{api}{path}", timeout=10) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return None
        raise


def quoted_fragments(detail: str) -> list[str]:
    """The quoted phrases in an evidence detail, split where the quote skips text ("...") or adds its own words
    ("[...]", the usual mark for an editorial insertion)."""
    quotes = re.findall(r"[\"“](.+?)[\"”]", detail or "")
    return [norm(f) for q in quotes for f in re.split(r"\.\.\.|…|\[[^\]]*\]", q) if len(norm(f)) > 8]


def tag_terms(tags: dict | None) -> list[str]:
    if not tags:
        return []
    values = [*tags.get("subjects", []), *tags.get("themes", []), *tags.get("context", []),
              tags.get("place"), tags.get("period"), tags.get("mood"), tags.get("object_type")]
    return [norm(v) for v in values if v]


def check(run: dict, api: str) -> bool:
    records, tags, ok = {}, {}, True
    for lens, result in run["lenses"].items():
        kinds, problems, unverifiable = Counter(), [], 0
        knowledge_only = says_how = 0
        for link in result["links"]:
            aid = link["artwork_id"]
            if aid not in records:
                records[aid] = fetch(api, f"/artworks/{aid}")
                tags[aid] = fetch(api, f"/artworks/{aid}/tags")
            record = records[aid]
            if record is None:
                problems.append(f"{aid}: not in the catalog")
                continue
            catalog = norm(" ".join(str(record.get(k) or "") for k in ("title", "artist", "medium", "style", "description"))
                           + " " + " ".join(record.get("subjects") or []))
            for ev in link["evidence"]:
                kinds[ev["kind"]] += 1
                if ev["kind"] == "catalog":
                    fragments = quoted_fragments(ev.get("detail"))
                    if not fragments:
                        unverifiable += 1
                    missing = [f for f in fragments if f not in catalog]
                    if missing:
                        problems.append(f"{aid}: catalog quote not in its catalog text: \"{missing[0][:80]}\"")
                elif ev["kind"] == "tags":
                    named = [norm(t) for t in re.split(r"[;,]", ev.get("detail") or "") if norm(t)]
                    terms = tag_terms(tags[aid])
                    if named and not any(n in t or t in n for n in named for t in terms):
                        problems.append(f"{aid}: none of the named tags are its tags: {ev.get('detail')!r}"[:160])
                elif ev["kind"] == "web" and not (ev.get("source_url") or "").startswith("http"):
                    problems.append(f"{aid}: web evidence without a URL")
            if {ev["kind"] for ev in link["evidence"]} == {"knowledge"}:
                knowledge_only += 1
            if re.search(r"\b(depict|evoke)", link["explanation"], re.I):
                says_how += 1

        n = len(result["links"])
        print(f"== {lens}: {len(result['themes'])} themes, {n} links")
        print(f"   evidence: {dict(kinds)}")
        print(f"   links on the model's knowledge alone: {knowledge_only} of {n}")
        if unverifiable:
            print(f"   catalog evidence without a quote (can't be checked): {unverifiable}")
        if lens == "literary":
            print(f"   explanations that say depicts or evokes: {says_how} of {n}")
        for p in problems:
            print(f"   FAIL {p}")
        print(f"   {'all evidence checks passed' if not problems else f'{len(problems)} failed'}")
        ok = ok and not problems
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run", nargs="?", help="a saved run (default: the newest in examples/exhibits/)")
    parser.add_argument("--api", default="http://localhost:8000", help="the running API")
    args = parser.parse_args()
    path = Path(args.run) if args.run else max((REPO / "examples" / "exhibits").glob("*.json"), key=lambda p: p.stat().st_mtime)
    run = json.loads(path.read_text(encoding="utf-8"))
    print(f"{path.name}: \"{run['brief']}\"")
    try:
        ok = check(run, args.api.rstrip("/"))
    except urllib.error.URLError as err:
        sys.exit(f"API not reachable at {args.api} ({err.reason}): start it with `make api`")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
