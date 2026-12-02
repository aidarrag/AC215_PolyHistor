"""dvc_tool.sh without a bucket: a throwaway git repo as REPO_DIR, and a fake `dvc` on PATH that records what it was
asked and writes the pointer files `dvc add` would. Checks what the tool decides (which folders a version includes,
when it refuses, what it tells you to run next), not DVC itself. Kind: integration (bash + git, no network)."""

import json
import os
import subprocess
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "dvc_tool.sh"

FAKE_DVC = r"""#!/usr/bin/env bash
# A stand-in for dvc: logs every call, answers `remote list` from a file, and writes a .dvc pointer per `add` target
echo "$*" >> "$DVC_FAKE_LOG"
case "$1" in
  init) mkdir -p .dvc && : > .dvc/config ;;
  remote)
    if [ "$2" = list ]; then cat "$DVC_FAKE_REMOTES" 2>/dev/null; else printf 'gcs\t%s\n' "$5" >> "$DVC_FAKE_REMOTES"; fi ;;
  add) for t in "${@:2}"; do printf 'outs:\n- md5: 0.dir\n  nfiles: 3\n  path: %s\n' "$(basename "$t")" > "$t.dvc"; done ;;
esac
exit 0
"""


@pytest.fixture
def repo(tmp_path):
    """An empty git repo with the fake dvc first on PATH; returns (repo dir, a runner)."""
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=repo, check=True)
    (repo / "README.md").write_text("x\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "dvc"
    fake.write_text(FAKE_DVC)
    fake.chmod(0o755)
    log = tmp_path / "dvc.log"

    def run(*args, env=None, version="data-test"):
        base = {k: v for k, v in os.environ.items() if k != "GOOGLE_APPLICATION_CREDENTIALS"}
        full_env = {
            **base,
            "HOME": str(home),
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "REPO_DIR": str(repo),
            "DATA_VERSION": version,
            "GCS_BUCKET": "test-bucket",
            "DVC_FAKE_LOG": str(log),
            "DVC_FAKE_REMOTES": str(tmp_path / "remotes.txt"),
            **(env or {}),
        }
        result = subprocess.run(["bash", str(TOOL), *args], env=full_env, capture_output=True, text=True)
        calls = log.read_text().splitlines() if log.exists() else []
        return result, calls

    return repo, run


def manifest(repo: Path, version: str = "data-test") -> None:
    processed = repo / "data" / "processed" / version
    processed.mkdir(parents=True)
    (processed / "manifest.json").write_text(json.dumps({"dataset_version": version}))
    (processed / "artworks.parquet").write_bytes(b"pq")


# ---------------------------------------------------------------------------- setup every command does
def test_first_run_initializes_dvc_adds_the_remote_and_ignores_ds_store(repo):
    repo_dir, run = repo
    result, calls = run("status")
    assert result.returncode == 0, result.stderr
    assert calls[0] == "init", "no .dvc/ yet: initialize before anything else"
    assert any(c.startswith("remote add -d gcs gs://test-bucket/dvc_store") for c in calls)
    assert (repo_dir / ".dvcignore").read_text().splitlines().count(".DS_Store") == 1
    assert "initialized DVC" in result.stdout and "DVC remote gcs -> gs://test-bucket/dvc_store" in result.stdout
    assert calls[-2:] == ["data status", "status --cloud"]

    result, calls = run("status")  # the second run adds nothing
    assert calls.count("init") == 1 and sum(c.startswith("remote add") for c in calls) == 1
    assert (repo_dir / ".dvcignore").read_text().splitlines().count(".DS_Store") == 1


def test_credentials_the_key_file_wins_else_a_warning(repo, tmp_path):
    repo_dir, run = repo
    key = tmp_path / "gcp-key.json"
    key.write_text("{}")
    result, _ = run("status", env={"GOOGLE_APPLICATION_CREDENTIALS": str(key)})
    assert f"credentials: {key}" in result.stdout
    result, _ = run("status")
    # In the container /secrets and /gcloud are mounted from the laptop, so a key there wins; in CI there is none
    assert ("credentials: none found" in result.stdout and "WARNING" in result.stdout) or (
        "credentials: /secrets/gcp-key.json" in result.stdout
        or "credentials: /gcloud/application_default_credentials.json" in result.stdout
    )


def test_an_unknown_command_fails_and_names_the_commands(repo):
    _, run = repo
    result, _ = run("sync")
    assert result.returncode == 1 and "unknown command 'sync' (use push, pull or status)" in result.stdout


def test_a_folder_that_is_not_a_git_repo_is_refused(repo, tmp_path):
    _, run = repo
    plain = tmp_path / "plain"
    plain.mkdir()
    result, calls = run("status", env={"REPO_DIR": str(plain)})
    assert result.returncode == 1 and "git cannot read the repo" in result.stdout
    assert calls == [], "dvc is never called"


# ---------------------------------------------------------------------------- push
def test_push_refuses_a_version_that_has_not_been_built(repo):
    _, run = repo
    result, calls = run("push")
    assert result.returncode == 1
    assert "data/processed/data-test/manifest.json not found: build the data first" in result.stdout
    assert not any(c.startswith("add") or c == "push" for c in calls)


def test_push_tracks_the_raw_sources_the_version_the_tags_and_only_real_indexes(repo):
    repo_dir, run = repo
    manifest(repo_dir)
    for folder in ("data/raw/aic/2026-01-01", "data/raw/wikiart", "data/tags/tags-v2c", "data/descriptions/desc-v1"):
        (repo_dir / folder).mkdir(parents=True)
        (repo_dir / folder / "file").write_text("x")
    for kind, status in (("images", "built"), ("text", "placeholder")):
        meta = repo_dir / "data" / "indexes" / "data-test" / kind
        meta.mkdir(parents=True)
        (meta / "index_meta.json").write_text(json.dumps({"status": status}, indent=1))
    result, calls = run("push")
    assert result.returncode == 0, result.stderr
    add = next(c for c in calls if c.startswith("add "))
    assert add.split()[1:] == [
        "data/raw/aic",
        "data/raw/wikiart",
        "data/processed/data-test",
        "data/tags",
        "data/descriptions",
        "data/indexes/data-test/images",
    ], "every raw source, the version, tags, descriptions, and the built index but not the placeholder"
    assert calls[-1] == "push"
    assert (repo_dir / "data" / "processed" / "data-test.dvc").exists(), "the pointer git will track"
    assert "git add .dvc .dvcignore .gitignore data" in result.stdout
    assert "git tag -a data-test" in result.stdout, "the version is not tagged yet"


def test_push_of_a_tagged_version_says_the_catalog_is_unchanged(repo):
    repo_dir, run = repo
    manifest(repo_dir)
    subprocess.run(["git", "tag", "-a", "data-test", "-m", "data-test"], cwd=repo_dir, check=True)
    result, calls = run("push")
    assert result.returncode == 0, result.stderr
    assert "data-test is already tagged: the catalog is unchanged" in result.stdout
    assert "git tag -a" not in result.stdout


# ---------------------------------------------------------------------------- pull
def test_pull_refuses_when_nothing_has_been_versioned(repo):
    _, run = repo
    result, calls = run("pull")
    assert result.returncode == 1 and "no .dvc files in data/" in result.stdout
    assert "pull --force" not in calls


def test_pull_downloads_what_the_pointers_say_and_reports_each_folder(repo):
    repo_dir, run = repo
    for folder, n in (("data/raw/aic", 2), ("data/processed/data-test", 3)):
        (repo_dir / folder).mkdir(parents=True)
        for i in range(n):
            (repo_dir / folder / f"f{i}").write_text("x")
        (repo_dir / f"{folder}.dvc").write_text(f"outs:\n- md5: 0.dir\n  nfiles: {n}\n  path: {Path(folder).name}\n")
    result, calls = run("pull")
    assert result.returncode == 0, result.stderr
    assert "pull --force" in calls
    assert "data/processed/data-test.dvc (3 files)" in result.stdout
    assert "on disk: data/raw/aic (2 files" in result.stdout
