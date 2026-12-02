"""The tagger without Claude: the prompt files and the schema built from them, the cleaning rules, the inputs
(a two-painting catalog and a WikiArt CSV in a temporary DATA_DIR), one request's shape, the reply parsing, and a
whole run with a fake client that answers in the schema. Kinds: unit (schema, clean, parse) and integration (main).
Nothing here needs a key or the network: tagger.client() is replaced."""

import argparse
import json
from types import SimpleNamespace

import pandas as pd
import pytest
from PIL import Image
from polyhistor_schema import Artwork
from src import main as tagger

PROMPT = "tags-v2c"


# ---------------------------------------------------------------------------- fakes
class FakeClaude:
    """messages.create answers with tags for every painting it was sent, in the prompt's vocabulary."""

    def __init__(self, drop: set | None = None, stop_reason: str = "end_turn"):
        self.calls: list[dict] = []
        self.drop = drop or set()
        self.stop_reason = stop_reason
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **params):
        self.calls.append(params)
        ids = [json.loads(block["text"])["id"] for block in params["messages"][0]["content"] if block["type"] == "text"]
        paintings = [
            {
                "id": i,
                "object_type": "painting",
                "subjects": ["Umbrella", "street", "umbrella", "rain"],
                "themes": ["modern city"],
                "mood": "melancholic",
                "period": "impressionism",
                "place": "Holland",
                "context": ["haussmann's paris"],
            }
            for i in ids
            if i not in self.drop
        ]
        text = json.dumps({"paintings": paintings})
        return SimpleNamespace(
            stop_reason=self.stop_reason,
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=120 * len(ids), output_tokens=60 * len(ids)),
        )


def artwork(n: int, **kw) -> Artwork:
    base = dict(
        artwork_id=f"aic:{n}",
        title=f"Painting {n}",
        artist="Someone",
        source_url=f"https://www.artic.edu/artworks/{n}",
        dataset_version="test-v1",
        image_local_path=f"images/{n}.jpg",
    )
    return Artwork(**{**base, **kw})


@pytest.fixture
def data(tmp_path, monkeypatch):
    """A catalog of two AIC paintings (one well described, one not), their images, and a 2-row WikiArt CSV."""
    root = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(root))
    monkeypatch.setenv("DATA_VERSION", "test-v1")
    processed = root / "processed" / "test-v1"
    (processed / "images").mkdir(parents=True)
    rows = [
        artwork(1, description="A curator wrote this.", subjects=["streets"]).model_dump(),
        artwork(2).model_dump(),  # no description, no subjects: the one the default run tags
    ]
    pd.DataFrame(rows).to_parquet(processed / "artworks.parquet", index=False)
    for n in (1, 2):
        Image.new("RGB", (900, 600), (120, 40, 10)).save(processed / "images" / f"{n}.jpg")
    wikiart = root / "raw" / "wikiart"
    (wikiart / "images").mkdir(parents=True)
    (wikiart / "imagesinfo.csv").write_text(
        "artist,date,genre,pixelsx,pixelsy,size_bytes,source,style,title,filename\n"
        "Gustave Caillebotte,1877.0,cityscape,1,1,1,wikiart,Impressionism, Rue de Paris ,20684.jpg\n"
        "Unknown,,,1,1,1,wikiart,,Untitled,7.jpg\n"
    )
    Image.new("RGB", (300, 200)).save(wikiart / "images" / "20684.jpg")
    monkeypatch.setattr(tagger, "WIKIART_CSV", wikiart / "imagesinfo.csv")
    monkeypatch.setenv("WIKIART_IMAGES_DIR", str(wikiart / "images"))
    return root


@pytest.fixture
def claude(monkeypatch):
    fake = FakeClaude()
    monkeypatch.setattr(tagger, "_client", fake)
    return fake


# ---------------------------------------------------------------------------- prompts and schema
def test_every_prompt_version_loads_and_builds_a_strict_schema():
    versions = sorted(p.stem for p in tagger.PROMPTS_DIR.glob("*.json"))
    assert PROMPT in versions
    for v in versions:
        prompt = tagger.load_prompt(v)
        assert prompt["version"] == v and prompt["system_text"]
        item = prompt["schema"]["properties"]["paintings"]["items"]
        assert item["additionalProperties"] is False
        assert set(item["required"]) == {"id", *prompt["fields"]}


def test_vocabularies_become_enums_so_the_api_rejects_off_list_values():
    prompt = tagger.load_prompt(PROMPT)
    props = prompt["schema"]["properties"]["paintings"]["items"]["properties"]
    assert props["object_type"]["enum"] == prompt["fields"]["object_type"]["values"]
    assert props["subjects"] == {"type": "array", "items": {"type": "string"}}
    assert props["place"] == {"type": "string"}


def test_an_unknown_prompt_version_names_the_ones_that_exist():
    with pytest.raises(SystemExit, match="no prompt tags-v9.json; have:"):
        tagger.load_prompt("tags-v9")


# ---------------------------------------------------------------------------- clean
def test_clean_lowercases_deduplicates_caps_and_applies_aliases():
    fields = tagger.load_prompt(PROMPT)["fields"]
    raw = {
        "object_type": "painting",
        "subjects": ["Umbrella", "umbrella ", "Rain", "", None, *[f"s{i}" for i in range(10)]],
        "themes": ["Modern City"],
        "mood": "melancholic",
        "period": "impressionism",
        "place": "Holland",
        "context": ["haussmann's paris"],
    }
    out = tagger.clean(fields, raw, meta={})
    assert out["subjects"][:2] == ["umbrella", "rain"] and len(out["subjects"]) == fields["subjects"]["max"]
    assert out["themes"] == ["modern city"]
    assert out["place"] == "netherlands", "the alias map in the prompt file"
    assert out["mood"] == "melancholic"


def test_clean_drops_values_off_the_vocabulary_and_handles_missing_fields():
    fields = tagger.load_prompt(PROMPT)["fields"]
    out = tagger.clean(fields, {"object_type": "fresco", "mood": "", "period": None})
    assert out["object_type"] is None and out["mood"] is None and out["period"] is None
    assert out["subjects"] == [] and out["place"] is None


def test_period_comes_from_the_metadata_when_the_style_is_known():
    fields = tagger.load_prompt(PROMPT)["fields"]
    known = tagger.clean(fields, {"period": "baroque"}, meta={"style": "Impressionism"})
    assert known["period"] == "impressionism" and known["period_source"] == "metadata"
    unknown = tagger.clean(fields, {"period": "baroque"}, meta={"style": "Something New"})
    assert unknown["period"] == "baroque" and unknown["period_source"] == "model"


# ---------------------------------------------------------------------------- inputs and paths
def test_tags_path_names_the_file_by_source_and_version(data):
    assert tagger.tags_path("aic", "tags-v2c") == data / "tags" / "tags-v2c" / "aic-test-v1.jsonl"
    assert tagger.tags_path("wikiart", "tags-v2c") == data / "tags" / "tags-v2c" / "wikiart-wikiart.jsonl"


def test_load_aic_skips_well_described_paintings_unless_asked_for_all(data):
    items = tagger.load_aic(all_records=False)
    assert [i["id"] for i in items] == ["aic:2"]
    assert items[0]["image"].exists() and items[0]["meta"]["title"] == "Painting 2"
    assert [i["id"] for i in tagger.load_aic(all_records=True)] == ["aic:1", "aic:2"]


def test_load_wikiart_reads_the_csv_and_finds_images_by_filename(data):
    items = {i["id"]: i for i in tagger.load_wikiart()}
    assert set(items) == {"wikiart:20684", "wikiart:7"}
    assert items["wikiart:20684"]["meta"] == {
        "title": "Rue de Paris",
        "artist": "Gustave Caillebotte",
        "date": "1877",
        "style": "Impressionism",
        "genre": "cityscape",
    }
    assert items["wikiart:20684"]["image"].exists()
    assert items["wikiart:7"]["image"] is None and "date" not in items["wikiart:7"]["meta"]


def test_load_wikiart_says_what_to_pull_when_the_csv_is_missing(data, monkeypatch):
    monkeypatch.setattr(tagger, "WIKIART_CSV", data / "nowhere.csv")
    with pytest.raises(SystemExit, match="imagesinfo.csv"):
        tagger.load_wikiart()


# ---------------------------------------------------------------------------- one request
def test_image_block_shrinks_to_a_jpeg_under_the_max_side(data):
    block = tagger.image_block(data / "processed" / "test-v1" / "images" / "1.jpg", max_side=256)
    assert block["type"] == "image" and block["source"]["media_type"] == "image/jpeg"
    import base64
    import io

    with Image.open(io.BytesIO(base64.b64decode(block["source"]["data"]))) as im:
        assert max(im.size) <= 256 and im.format == "JPEG"


def test_request_params_puts_each_image_before_its_metadata_with_the_schema(data):
    prompt = tagger.load_prompt(PROMPT)
    batch = tagger.load_aic(all_records=True)
    params = tagger.request_params(prompt, batch, model="claude-test")
    content = params["messages"][0]["content"]
    assert [b["type"] for b in content] == ["image", "text", "image", "text"]
    assert json.loads(content[1]["text"])["id"] == "aic:1"
    assert params["system"] == prompt["system_text"]
    assert params["output_config"]["format"]["schema"] == prompt["schema"]
    assert params["thinking"] == {"type": "disabled"} and params["max_tokens"] == 400 * 2 + 600


def test_an_unreadable_image_is_left_out_and_the_basis_says_metadata(data):
    prompt = tagger.load_prompt(PROMPT)
    bad = data / "processed" / "test-v1" / "images" / "1.jpg"
    bad.write_bytes(b"not a jpeg")
    batch = tagger.load_aic(all_records=True)
    content = tagger.request_params(prompt, batch)["messages"][0]["content"]
    assert [b["type"] for b in content] == ["text", "image", "text"]
    assert batch[0]["image"] is None
    records = tagger.to_records(batch, {"paintings": [{"id": "aic:1"}, {"id": "aic:2"}]}, prompt)
    assert [r["basis"] for r in records] == ["metadata", "image+metadata"]


def test_parse_reply_refuses_a_reply_cut_at_max_tokens():
    cut = SimpleNamespace(stop_reason="max_tokens", content=[SimpleNamespace(type="text", text="{")])
    with pytest.raises(RuntimeError, match="smaller --batch-size"):
        tagger.parse_reply(cut)
    ok = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text='{"paintings": []}')])
    assert tagger.parse_reply(ok) == {"paintings": []}


def test_tag_batch_returns_one_cleaned_record_per_painting_the_model_answered(data, claude):
    prompt = tagger.load_prompt(PROMPT)
    batch = tagger.load_aic(all_records=True)
    claude.drop = {"aic:2"}
    records, usage = tagger.tag_batch(batch, prompt, model="claude-test")
    assert [r["artwork_id"] for r in records] == ["aic:1"], "a painting the model dropped is retried next run"
    r = records[0]
    assert r["subjects"] == ["umbrella", "street", "rain"] and r["place"] == "netherlands"
    assert r["model"] == "claude-test" and r["prompt_version"] == PROMPT and r["basis"] == "image+metadata"
    assert usage == {"input_tokens": 240, "output_tokens": 120}
    assert claude.calls[0]["model"] == "claude-test"


# ---------------------------------------------------------------------------- a whole run
def run_main(monkeypatch, **overrides):
    args = dict(
        source="aic",
        prompt=PROMPT,
        all=False,
        limit=0,
        sample=0,
        seed=215,
        batch_size=0,
        batch=False,
        wait=False,
    )
    args.update(overrides)
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", lambda self: argparse.Namespace(**args))
    tagger.main()


def read_tags(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_a_run_tags_the_under_described_paintings_and_a_rerun_skips_them(data, claude, monkeypatch):
    out = tagger.tags_path("aic", PROMPT)
    run_main(monkeypatch)
    records = read_tags(out)
    assert [r["artwork_id"] for r in records] == ["aic:2"]
    assert len(claude.calls) == 1, "one painting per request when images are sent"

    run_main(monkeypatch)  # the same again: nothing new
    assert len(claude.calls) == 1 and len(read_tags(out)) == 1

    run_main(monkeypatch, all=True)  # now the well-described one too
    assert [r["artwork_id"] for r in read_tags(out)] == ["aic:2", "aic:1"]


def test_wikiart_is_sent_twenty_per_request_when_there_are_no_images(data, claude, monkeypatch):
    monkeypatch.delenv("WIKIART_IMAGES_DIR")
    run_main(monkeypatch, source="wikiart")
    assert len(claude.calls) == 1
    records = read_tags(tagger.tags_path("wikiart", PROMPT))
    assert {r["artwork_id"] for r in records} == {"wikiart:20684", "wikiart:7"}
    assert all(r["basis"] == "metadata" for r in records)
    by_id = {r["artwork_id"]: r for r in records}
    assert by_id["wikiart:20684"]["period_source"] == "metadata", "Impressionism is in the style map"


def test_a_failed_request_is_logged_and_the_run_goes_on(data, claude, monkeypatch):
    monkeypatch.setattr(tagger, "_client", FakeClaude(stop_reason="max_tokens"))
    run_main(monkeypatch, all=True)
    assert not tagger.tags_path("aic", PROMPT).read_text().strip(), "no record from cut-off replies"


def test_limit_caps_a_run(data, claude, monkeypatch):
    run_main(monkeypatch, all=True, limit=1)
    assert [r["artwork_id"] for r in read_tags(tagger.tags_path("aic", PROMPT))] == ["aic:1"]


def test_sample_is_for_wikiart_only(data, claude, monkeypatch):
    with pytest.raises(SystemExit, match="--sample is for --source wikiart"):
        run_main(monkeypatch, sample=5)
