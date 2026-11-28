"""The published Hugging Face dataset, downloaded at one fixed revision so a run's numbers can be reproduced."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd

REPO_ID = "abigailhaddad/dod-daily-contracts"
COLS = ["date", "agency", "company", "place", "text", "link", "article_title", "row_index"]


def snapshot(cache: Path, repo_id: str = REPO_ID) -> tuple[pd.DataFrame, dict]:
    """All rows at the dataset's current revision, plus {sha, last_modified, files}."""
    from huggingface_hub import HfApi, hf_hub_download

    api = HfApi()
    info = api.dataset_info(repo_id)
    files = sorted(s.rfilename for s in info.siblings if s.rfilename.startswith("data/") and s.rfilename.endswith(".parquet"))
    if not files:
        raise RuntimeError(f"{repo_id} has no parquet files at {info.sha}")
    frames = []
    for f in files:
        p = hf_hub_download(repo_id, f, repo_type="dataset", revision=info.sha, cache_dir=str(cache))
        frames.append(pd.read_parquet(p, columns=COLS))
    df = pd.concat(frames, ignore_index=True)
    meta = {"repo": repo_id, "sha": info.sha, "last_modified": info.last_modified.isoformat(), "files": files,
            "rows": len(df)}
    return df, meta


def load_local(path: Path) -> pd.DataFrame:
    """Rows from a local folder of parquet files (tests, and checks against a saved copy)."""
    return pd.concat([pd.read_parquet(p, columns=COLS) for p in sorted(Path(path).glob("*.parquet"))],
                     ignore_index=True)


def age_hours(last_modified: str, now: dt.datetime | None = None) -> float:
    now = now or dt.datetime.now(dt.timezone.utc)
    t = dt.datetime.fromisoformat(last_modified)
    return (now - t).total_seconds() / 3600
