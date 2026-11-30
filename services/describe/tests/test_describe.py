"""describe.py without the model: the sample, the prompt details, resuming, images, and whole runs with a fake
mlx_vlm (a dry run, two described, a resume, a missing image, a stop). Hermetic: a small WikiArt CSV and a few tiny
images in a temporary data folder. The real model only runs in the system test at the end."""

import json
import sys
from types import SimpleNamespace

import pytest
from PIL import Image
from src import describe as d

CSV_HEAD = "artist,date,genre,pixelsx,pixelsy,size_bytes,source,style,title,filename\n"


def row(artist, date, genre, style, title, filename):
    return f"{artist},{date},{genre},1,1,1,wikiart,{style},{title},{filename}\n"


@pytest.fixture
def data(tmp_path):
    """A WikiArt pull with three styles (25, 12 and 3 paintings) and one painting with no style; every painting has an
    image except wikiart:1002 (missing) and wikiart:1003 (not an image)."""
    raw = tmp_path / "raw" / "wikiart"
    (raw / "images").mkdir(parents=True)
    rows = [row("Isaac Levitan", "1897.0", "landscape", "Realism", "Spring. High water", "1001.jpg")]
    rows += [row(f"Painter {i}", "", "", "Realism", f"Work {i}", f"{1000 + i}.jpg") for i in range(2, 26)]
    rows += [row("Monet", "c.1877", "cityscape", "Impressionism", f"Station {i}", f"{2000 + i}.jpg") for i in range(12)]
    rows += [
        row("Newman", "1955.0", "abstract", "Color Field Painting", f"Uriel {i}", f"{3000 + i}.jpg") for i in range(3)
    ]
    rows += [row("Unknown", "", "", "", "Untitled sketch", "4000.jpg")]
    (raw / "imagesinfo.csv").write_text(CSV_HEAD + "".join(rows))
    for line in rows:
        name = line.strip().rsplit(",", 1)[1]
        if name == "1002.jpg":
            continue
        if name == "1003.jpg":
            (raw / "images" / name).write_bytes(b"not an image")
        else:
            Image.new("RGB", (4, 4), "red").save(raw / "images" / name, format="JPEG")
    return tmp_path


def test_load_wikiart_names_ids_like_the_tagger_and_tidies_style_and_date(data):
    df = d.load_wikiart(data).set_index("artwork_id")
    assert df.loc["wikiart:1001", "date"] == "1897"  # "1897.0" -> "1897"
    assert df.loc["wikiart:4000", "style"] == "(none)"
    assert df.loc["wikiart:3000", "date"] == "1955" and df.loc["wikiart:2000", "date"] == "c.1877"
    assert len(df) == 41


def test_load_wikiart_without_the_pull_says_how_to_get_it(tmp_path):
    with pytest.raises(SystemExit, match="make pull-data"):
        d.load_wikiart(tmp_path)


def test_select_takes_a_share_of_every_style_with_a_floor_and_is_reproducible(data):
    df = d.load_wikiart(data)
    sample = d.select(df, fraction=0.10, minimum=10, seed=215)
    counts = sample["style"].value_counts().to_dict()
    assert counts == {"Realism": 10, "Impressionism": 10, "Color Field Painting": 3, "(none)": 1}  # 10% of 25 is
    # below the floor of 10; 12 gives 10; a style smaller than the floor is taken whole
    assert sample["artwork_id"].is_unique
    again = d.select(df, fraction=0.10, minimum=10, seed=215)
    assert (
        again["artwork_id"].tolist() == sample["artwork_id"].tolist()
    )  # the same seed: the same paintings, in the same order
    assert d.select(df, 0.10, 10, seed=1)["artwork_id"].tolist() != sample["artwork_id"].tolist()
    styles = sample["style"].tolist()
    assert styles != sorted(styles)  # shuffled, not grouped by style: a run stopped halfway covers every style
    assert len(d.select(df, fraction=0.5, minimum=2, seed=215)) == 12 + 6 + 2 + 1  # round() halves to even: 12 of 25


def test_details_only_says_what_wikiart_knows():
    full = SimpleNamespace(
        title=" Spring. High water ", artist="Isaac Levitan", date="1897", style="Realism", genre="landscape"
    )
    assert (
        d.details(full) == "Title: Spring. High water. Artist: Isaac Levitan, 1897. Style: Realism. Genre: landscape."
    )
    bare = SimpleNamespace(title="", artist="", date="1897", style="(none)", genre="")
    assert d.details(bare) == ""  # a date without an artist is not stated
    assert d.details(SimpleNamespace(title="Untitled", artist="Unknown", date="", style="(none)", genre="")) == (
        "Title: Untitled. Artist: Unknown."
    )


def test_already_done_ignores_a_half_written_last_line(tmp_path):
    out = tmp_path / "wikiart.jsonl"
    assert d.already_done(out) == set()
    out.write_text('{"artwork_id": "wikiart:1", "description": "x"}\n{"artwork_id": "wikiart:2"}\n{"artwork_id": "wiki')
    assert d.already_done(out) == {"wikiart:1", "wikiart:2"}


def test_open_image_gives_a_small_rgb_image(tmp_path):
    big = tmp_path / "big.png"
    Image.new("RGBA", (2000, 500), (0, 0, 0, 0)).save(big)
    im = d.open_image(big)
    assert im.mode == "RGB" and im.size == (768, 192)
    with pytest.raises(OSError):
        d.open_image(tmp_path / "missing.jpg")


def test_hours():
    assert d.hours(90) == "2 min" and d.hours(5400) == "1.5 h"


def run(monkeypatch, data, *args):
    monkeypatch.setattr(sys, "argv", ["describe.py", "--data-dir", str(data), "--seed", "215", *args])
    d.main()


def test_dry_run_writes_the_sample_and_describes_nothing(data, monkeypatch, capsys):
    run(monkeypatch, data, "--dry-run")
    out_dir = data / "descriptions" / "desc-v1"
    sample = json.loads((out_dir / "sample.json").read_text())
    assert sample["sample"] == 24 and sample["styles"] == 4 and sample["wikiart_paintings"] == 41
    assert sample["per_style"]["Realism"] == {"wikiart": 25, "sample": 10}
    assert len(sample["artwork_ids"]) == 24 and sample["artwork_ids"][0].startswith("wikiart:")
    assert not (out_dir / "wikiart.jsonl").exists()
    assert "sample: 24 of 41 WikiArt paintings across 4 styles (10% of each, at least 10)" in capsys.readouterr().out


class FakeMLX:
    """Stands in for mlx_vlm: load() gives a model and a processor, generate() writes the same paragraph every time and
    records each prompt it got; stop_after makes the next call raise KeyboardInterrupt, as Ctrl+C would."""

    def __init__(self, monkeypatch, stop_after=None):
        self.prompts, self.images, self.stop_after = [], [], stop_after
        mlx = SimpleNamespace(
            load=lambda model: (SimpleNamespace(config={"name": model}), "processor"), generate=self.generate
        )
        utils = SimpleNamespace(
            apply_chat_template=lambda processor, config, prompt, num_images: f"<{num_images}>{prompt}"
        )
        monkeypatch.setitem(sys.modules, "mlx_vlm", mlx)
        monkeypatch.setitem(sys.modules, "mlx_vlm.prompt_utils", utils)

    def generate(self, model, processor, prompt, image, max_tokens, temperature):
        if self.stop_after is not None and len(self.prompts) == self.stop_after:
            raise KeyboardInterrupt
        self.prompts.append(prompt)
        self.images.append(image[0])
        return SimpleNamespace(text="A quiet   river\nin spring.", finish_reason="stop")


def test_a_run_describes_the_sample_from_the_image_and_details_and_resumes(data, monkeypatch, capsys):
    mlx = FakeMLX(monkeypatch)
    run(monkeypatch, data, "--limit", "2", "--model", "fake-model")
    out = data / "descriptions" / "desc-v1" / "wikiart.jsonl"
    records = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(records) == 2 and len(mlx.prompts) == 2
    first = records[0]
    assert first["description"] == "A quiet river in spring."  # whitespace and newlines folded
    assert first["description_source"] == "generated" and first["basis"] == "image+metadata"
    assert first["model"] == "fake-model" and first["prompt_version"] == "desc-v1" and first["finish_reason"] == "stop"
    assert first["seconds"] >= 0
    assert mlx.prompts[0].startswith("<1>Write a museum catalog description")  # the prompt file, one image
    assert "Do not state facts" in mlx.prompts[0] and "{details}" not in mlx.prompts[0]
    assert mlx.images[0].mode == "RGB" and mlx.images[0].size == (4, 4)
    assert "2/2" in capsys.readouterr().out

    run(monkeypatch, data, "--limit", "2", "--model", "fake-model")  # the same command again carries on
    records = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(records) == 4 and len({r["artwork_id"] for r in records}) == 4
    assert "already described: 2" in capsys.readouterr().out

    run(monkeypatch, data, "--model", "fake-model")  # the rest, skipping the paintings without a usable image
    ids = {json.loads(line)["artwork_id"] for line in out.read_text().splitlines()}
    sample = set(json.loads((data / "descriptions" / "desc-v1" / "sample.json").read_text())["artwork_ids"])
    unusable = {"wikiart:1002", "wikiart:1003"} & sample
    assert ids == sample - unusable and unusable  # the fixture's seed puts at least one of them in the sample
    text = capsys.readouterr().out
    assert f"skipped {len(unusable)} (image missing or unreadable)" in text
    for a in unusable:
        assert a in text
    run(monkeypatch, data, "--model", "fake-model")  # again: the unusable two are tried again (their image may be
    assert len(mlx.prompts) == 22 and "this run: 2" in capsys.readouterr().out  # fixed by now), nothing is described


def test_ctrl_c_keeps_what_was_written_and_says_how_to_carry_on(data, monkeypatch, capsys):
    FakeMLX(monkeypatch, stop_after=1)
    run(monkeypatch, data, "--model", "fake-model")
    out = data / "descriptions" / "desc-v1" / "wikiart.jsonl"
    assert len(out.read_text().splitlines()) == 1
    assert "stopped: run the same command again to carry on" in capsys.readouterr().out


@pytest.mark.system
def test_the_real_model_describes_one_painting(data, monkeypatch, capsys):
    """Loads Gemma 4 on MLX (Apple Silicon, ~15 GB): cd services/describe && uv run --with pytest pytest -m system"""
    pytest.importorskip("mlx_vlm")
    run(monkeypatch, data, "--limit", "1")
    record = json.loads((data / "descriptions" / "desc-v1" / "wikiart.jsonl").read_text().splitlines()[0])
    assert record["finish_reason"] == "stop" and len(record["description"].split()) > 20
