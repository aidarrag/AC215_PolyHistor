"""tidy.py: the 4-bit model's garbled words become the words it meant, real words are left alone, a repeat is
dropped, italics go, and running it twice changes nothing. Then a whole run on a temporary descriptions file."""

import json
import sys

import pytest
from src import tidy as t

FIXES = [
    ("a somい mood", "a somber mood"),
    ("a somress, almost mournful tone", "a somber, almost mournful tone"),
    ("The Somnaous sky", "The Somber sky"),  # a capital stays a capital
    ("a somい, somber, and reverent mood", "a somber and reverent mood"),  # the repeat where it then wrote it right
    ("somい somber light", "somber light"),
    ("somang-filled mood", "somber mood"),  # a garbled "-filled" goes with the word
    ("a figure gazés out", "a figure gazes out"),
    ("sepusk tones", "sepia tones"),
    ("sepinkish-brown washes", "sepia-brown washes"),  # the rest of a hyphenated word stays
    ("warm ochuss earth", "warm ochre earth"),
    ("dapptons of gold", "dapples of gold"),  # plural
    ("dappttled light", "dappled light"),
    ("torsws of the dancers", "torsos of the dancers"),
    ("the title *Printemps* appears", "the title Printemps appears"),
    ("**bold** and *italic*", "bold and italic"),
]
REAL = [
    "something somewhere",
    "a somber, sombre mood",
    "a somersault",
    "somnolent figures",
    "a gazebo",
    "the gazette",
    "gazelles gazing",
    "separate sepals",
    "a sepulchral light",
    "ochre and ochres",
    "dappled light dapples",
    "torsion of the torsos",
    "Sometimes she gazes",
]


@pytest.mark.parametrize(("before", "after"), FIXES)
def test_a_garbled_word_becomes_the_word_it_meant(before, after):
    assert t.tidy(before) == after


@pytest.mark.parametrize("text", REAL)
def test_real_words_are_left_alone(text):
    assert t.tidy(text) == text


@pytest.mark.parametrize("text", [b for b, _ in FIXES] + REAL)
def test_running_it_twice_changes_nothing(text):
    once = t.tidy(text)
    assert t.tidy(once) == once


def test_changed_words_names_each_change():
    assert (
        t.changed_words("a somい mood, *Printemps*", "a somber mood, Printemps")
        == "somい -> somber; *Printemps* -> Printemps"
    )
    assert t.changed_words("same", "same") == ""


@pytest.fixture
def descriptions(tmp_path):
    path = tmp_path / "descriptions" / "desc-v1" / "wikiart.jsonl"
    path.parent.mkdir(parents=True)
    records = [
        {"artwork_id": "wikiart:1", "description": "A somい mood.", "model": "m"},
        {"artwork_id": "wikiart:2", "description": "Nothing to fix: café, naïve.", "model": "m"},
        {"artwork_id": "wikiart:3", "description": "The title *Printemps* gazés.", "model": "m"},
    ]
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
    return path


def run(monkeypatch, path, *args):
    monkeypatch.setattr(sys, "argv", ["tidy.py", "--data-dir", str(path.parents[2]), *args])
    t.main()


def test_dry_run_prints_the_changes_and_writes_nothing(descriptions, monkeypatch, capsys):
    before = descriptions.read_text()
    run(monkeypatch, descriptions, "--dry-run")
    out = capsys.readouterr().out
    assert "wikiart:1: somい -> somber" in out and "wikiart:3: *Printemps* gazés. -> Printemps gazes." in out
    assert "wikiart:2" not in out and "2 of 3 descriptions would change" in out
    assert descriptions.read_text() == before


def test_a_run_fixes_the_file_in_place_and_keeps_the_rest_as_it_was(descriptions, monkeypatch, capsys):
    run(monkeypatch, descriptions)
    lines = descriptions.read_text().splitlines()
    records = [json.loads(line) for line in lines]
    assert [r["description"] for r in records] == [
        "A somber mood.",
        "Nothing to fix: café, naïve.",
        "The title Printemps gazes.",
    ]
    assert all(r["model"] == "m" for r in records) and descriptions.read_text().endswith("\n")
    assert "café" in lines[1]  # ensure_ascii=False: accents are written as they are, not escaped
    assert not descriptions.with_suffix(".tmp").exists()
    assert "2 of 3 descriptions changed" in capsys.readouterr().out
    run(monkeypatch, descriptions)
    assert "0 of 3 descriptions changed" in capsys.readouterr().out


def test_without_a_run_it_says_so(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="make describe"):
        run(monkeypatch, tmp_path / "descriptions" / "desc-v1" / "wikiart.jsonl")
