"""Tidy generated descriptions after a run: fix the 4-bit model's garbled words and strip markdown. Owner: Kyle.

Gemma 4 (4-bit) sometimes gets the end of a word wrong, always on the same few words: "somber" comes out as
"somい", "somress" or "somnaous", "gazes" as "gazés", "sepia" as "sepusk". The word it meant is always clear
from the stem, and rerunning wouldn't help (temperature 0 writes the same thing again), so each garbled word is
replaced with the word it meant. Where the model then wrote the word correctly ("a somい, somber, and reverent
mood"), the repeat is dropped ("a somber and reverent mood"). Titles in markdown italics (*Printemps*) lose the
asterisks. Only these fixes are made, every change is printed, and running it twice changes nothing.

Run:  make describe-tidy ARGS="--dry-run"   print the changes, write nothing
      make describe-tidy                     fix data/descriptions/desc-v1/wikiart.jsonl in place
"""

import argparse
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

DATA = Path(__file__).resolve().parents[3] / "data"

# stem the model garbles -> the word it meant ("dapptons of gold" -> "dapples")
MEANT = {"som": "somber", "gaz": "gazes", "sep": "sepia", "och": "ochre", "dapp": "dappled", "tors": "torsos"}
# real words that start with those stems, left alone (a hyphenated word is checked by its first part)
REAL = re.compile(r"""(?ix) ^(
    some\w* | somber(ly)? | sombre | sombrero | somersault\w* | somnolen\w* | somnambul\w*
  | gaze[sd]? | gazing | gazers? | gazebos? | gazelles? | gazette
  | sepias? | separat\w* | sepals? | septum | sept | sepulch\w* | sepulcr\w*
  | ochres? | ochers? | ochre\w*
  | dappl(e|ed|es|ing)
  | torsos? | torsion
)$""")
LETTER = r"(?:\w|[^\x00-\x7F\u2000-\u206F])"   # any alphabet, with its accents and vowel signs; not dashes or quotes
GARBLED = re.compile(rf"\b({'|'.join(MEANT)}){LETTER}*((?:-{LETTER}+)*)", re.IGNORECASE)
WORDS = "|".join(set(MEANT.values()) | {"dapples"})
REPEAT_AND = re.compile(rf"\b({WORDS}), \1, and\b")   # "somber, somber, and dramatic" -> "somber and dramatic"
REPEAT = re.compile(rf"\b({WORDS}),? \1\b")           # "somber, somber" -> "somber"
ITALICS = re.compile(r"\*([^*\n]+)\*")


def meant(match: re.Match) -> str:
    word = match.group()
    if REAL.match(word.split("-")[0]):
        return word
    fixed = MEANT[match.group(1).lower()]
    if fixed == "dappled" and word.lower().endswith("s"):   # "dapptons of gold"
        fixed = "dapples"
    fixed = fixed.capitalize() if word[0].isupper() else fixed
    rest = match.group(2)   # "sepinkish-brown" -> "sepia-brown"; but "somang-filled mood" -> "somber mood"
    return fixed + ("" if rest.lower() == "-filled" else rest)


def tidy(text: str) -> str:
    text = GARBLED.sub(meant, text)
    text = REPEAT.sub(r"\1", REPEAT_AND.sub(r"\1 and", text))
    return ITALICS.sub(r"\1", text).replace("*", "")


def changed_words(before: str, after: str) -> str:
    a, b = before.split(), after.split()
    return "; ".join(f"{' '.join(a[i1:i2])} -> {' '.join(b[j1:j2])}"
                     for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op != "equal")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fix garbled words and strip markdown in generated descriptions")
    parser.add_argument("--version", default="desc-v1", help="data/descriptions/<version> (default desc-v1)")
    parser.add_argument("--dry-run", action="store_true", help="print the changes, write nothing")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    args = parser.parse_args()

    path = args.data_dir / "descriptions" / args.version / "wikiart.jsonl"
    if not path.exists():
        raise SystemExit(f"{path} not found: run `make describe` first")
    lines, changed = [], 0
    for line in path.read_text().splitlines():
        record = json.loads(line)
        before = record["description"]
        record["description"] = tidy(before)
        if record["description"] != before:
            changed += 1
            print(f"{record['artwork_id']}: {changed_words(before, record['description'])}")
        lines.append(json.dumps(record, ensure_ascii=False))

    print(f"\n{changed:,} of {len(lines):,} descriptions {'would change' if args.dry_run else 'changed'}  ({path})")
    if changed and not args.dry_run:
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n")
        tmp.replace(path)   # all or nothing: a crash mid-write can't leave a half-written file


if __name__ == "__main__":
    main()
