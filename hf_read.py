"""Read dataset files from Hugging Face whole, then work on the local copy.

pd.read_parquet("hf://datasets/...") goes through HfFileSystem and reads a file in pieces (footer, then each
row group and column), one request each. Every request counts against the account's limit of 5,000 resolver
requests per 5 minutes, shared by every job that uses the account (the limit was hit on 2026-12-04). Here every
file wanted comes down in one snapshot_download call, cached by commit, and is read from disk.
"""
import os
from pathlib import Path


def download_files(repo_id, files, revision=None):
    """Download `files` (paths in the repo) in one call. Return {path in repo: local Path} for the ones that
    exist; a name the repo does not have is left out and the caller decides what that means. Errors reaching
    the Hub (rate limit, network, missing repository) are raised."""
    files = list(files)
    if not files:
        return {}
    from huggingface_hub import snapshot_download

    root = Path(snapshot_download(repo_id, repo_type="dataset", revision=revision, allow_patterns=files,
                                  token=os.environ.get("HF_TOKEN") or None))
    return {f: root / f for f in files if (root / f).is_file()}


def read_parquet_files(repo_id, files, revision=None, **kw):
    """pd.read_parquet over each of `files`, in order; a file the repo lacks raises FileNotFoundError."""
    import pandas as pd

    got = download_files(repo_id, files, revision)
    out = []
    for f in files:
        if f not in got:
            raise FileNotFoundError(f"{f} is not in {repo_id}")
        out.append(pd.read_parquet(got[f], **kw))
    return out
