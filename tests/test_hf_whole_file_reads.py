"""Hugging Face shards are read from one whole-file snapshot_download, never over hf:// range reads. No network:
huggingface_hub.snapshot_download is replaced by a fake that serves a local folder and counts the calls."""

import shutil
import sys
from pathlib import Path

import huggingface_hub
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import compact_shards
import hf_read
import scrape
import split_merged_rows


def frame(links, dates=None):
    n = len(links)
    return pd.DataFrame({
        "date": dates or ["2026-01-01"] * n, "agency": "ARMY", "text": [f"award to {l}" for l in links],
        "link": links, "article_title": "Contracts", "row_index": range(n), "scraped_at": "2026-01-01T00:00:00+00:00",
    })


class FakeHub:
    def __init__(self, tmp_path, monkeypatch):
        self.repo = tmp_path / "hub"
        self.snap = tmp_path / "snap"
        self.repo.mkdir()
        self.calls = []
        monkeypatch.setattr(huggingface_hub, "snapshot_download", self.snapshot_download)
        monkeypatch.setenv("HF_TOKEN", "")

    def add(self, name, df):
        (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(self.repo / name, index=False)

    def snapshot_download(self, repo_id, repo_type=None, revision=None, allow_patterns=None, **kw):
        self.calls.append((repo_id, revision, tuple(allow_patterns)))
        shutil.rmtree(self.snap, ignore_errors=True)
        self.snap.mkdir()
        for pat in allow_patterns:  # exact names only, as the code under test passes
            if (self.repo / pat).is_file():
                (self.snap / pat).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(self.repo / pat, self.snap / pat)
        return str(self.snap)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(scrape, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(scrape, "SEEN_PATH", tmp_path / "data" / "seen_articles.json")
    return FakeHub(tmp_path, monkeypatch)


def test_many_shards_come_down_in_one_call_and_keep_their_order(hub):
    for i in range(5):
        hub.add(f"data/shard-{i:05d}.parquet", frame([f"l{i}a", f"l{i}b"]))
    names = [f"data/shard-{i:05d}.parquet" for i in (3, 0, 4)]
    frames = hf_read.read_parquet_files("x/y", names)
    assert [list(f["link"]) for f in frames] == [["l3a", "l3b"], ["l0a", "l0b"], ["l4a", "l4b"]]
    assert len(hub.calls) == 1


def test_a_shard_the_repo_lacks_is_an_error_not_a_silent_skip(hub):
    hub.add("data/shard-00000.parquet", frame(["a"]))
    with pytest.raises(FileNotFoundError):
        hf_read.read_parquet_files("x/y", ["data/shard-00000.parquet", "data/shard-00007.parquet"])
    assert hf_read.download_files("x/y", ["data/shard-00007.parquet"]) == {}


def test_no_files_means_no_request(hub):
    assert hf_read.download_files("x/y", []) == {}
    assert hub.calls == []


def test_load_seen_on_a_fresh_checkout_reads_every_shard_from_one_download(hub, monkeypatch):
    hub.add("data/shard-00000.parquet", frame(["a", "b"]))
    hub.add("data/shard-00001.parquet", frame(["c"]))
    monkeypatch.setattr(scrape, "_hf_shard_files", lambda: ["data/shard-00000.parquet", "data/shard-00001.parquet"])
    assert scrape.load_seen() == {"a", "b", "c"}
    assert len(hub.calls) == 1


def test_load_seen_fails_if_a_listed_shard_is_missing(hub, monkeypatch):
    hub.add("data/shard-00000.parquet", frame(["a"]))
    monkeypatch.setattr(scrape, "_hf_shard_files", lambda: ["data/shard-00000.parquet", "data/shard-00001.parquet"])
    with pytest.raises(FileNotFoundError):
        scrape.load_seen()


def test_resume_state_reads_the_newest_published_shard(hub, monkeypatch):
    hub.add("data/shard-00001.parquet", frame(["a", "b"]))
    monkeypatch.setattr(scrape, "_hf_shard_files", lambda: ["data/shard-00000.parquet", "data/shard-00001.parquet"])
    num, buf = scrape.load_resume_state()
    assert num == 1 and [r["link"] for r in buf] == ["a", "b"]
    assert len(hub.calls) == 1


def test_recent_keys_download_the_prior_shards_together_and_skip_a_missing_one(hub):
    hub.add("data/shard-00001.parquet", frame(["a"], dates=["2026-01-20"]))  # shard 0 is not on the hub
    keys = scrape.load_recent_keys([], 2)
    assert scrape.row_key("award to a") in keys
    assert len(hub.calls) == 1 and set(hub.calls[0][2]) == {"data/shard-00000.parquet", "data/shard-00001.parquet"}


def test_recent_keys_prefer_a_local_shard_and_ask_the_hub_only_for_the_rest(hub):
    (scrape.DATA_DIR).mkdir()
    frame(["local"], dates=["2026-01-20"]).to_parquet(scrape.DATA_DIR / "shard-00000.parquet", index=False)
    hub.add("data/shard-00001.parquet", frame(["remote"], dates=["2026-01-21"]))
    keys = scrape.load_recent_keys([], 2)
    assert {scrape.row_key("award to local"), scrape.row_key("award to remote")} <= keys
    assert hub.calls[0][2] == ("data/shard-00001.parquet",)
    scrape.load_recent_keys([], 1)  # everything needed is on disk
    assert len(hub.calls) == 1


def test_compact_shards_reads_at_the_pinned_revision(hub, monkeypatch):
    hub.add("data/shard-00000.parquet", frame(["a"]))
    hub.add("data/shard-00001.parquet", frame(["b"]))

    class Api:
        def dataset_info(self, repo):
            return type("I", (), {"sha": "abc123"})()

        def list_repo_files(self, repo, repo_type=None, revision=None):
            assert revision == "abc123"
            return ["README.md", "data/shard-00000.parquet", "data/shard-00001.parquet"]

    monkeypatch.setattr(huggingface_hub, "HfApi", Api)
    names, df, sha = compact_shards.read_hf()
    assert names == ["shard-00000.parquet", "shard-00001.parquet"] and sha == "abc123"
    assert list(df["link"]) == ["a", "b"]
    assert [c[1] for c in hub.calls] == ["abc123"]


def test_split_merged_rows_reads_the_given_revision(hub, monkeypatch):
    hub.add("data/shard-00000.parquet", frame(["a"]))

    class Api:
        def list_repo_files(self, repo, repo_type=None, revision=None):
            return ["data/shard-00000.parquet", "README.md"]

    monkeypatch.setattr(huggingface_hub, "HfApi", Api)
    names, df = split_merged_rows.read_dataset("rev9")
    assert names == ["data/shard-00000.parquet"] and list(df["link"]) == ["a"]
    assert [c[1] for c in hub.calls] == ["rev9"]


def test_no_script_reads_hugging_face_over_hf_urls():
    for path in [*ROOT.glob("*.py"), *(ROOT / "scripts").glob("*.py")]:
        code = [ln for ln in path.read_text().splitlines() if "hf://" in ln and not ln.lstrip().startswith(("#", '"'))]
        assert path.name == "hf_read.py" or not code, (path.name, code)
