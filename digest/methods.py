"""How this topic's email is made. Shown on data-stories.abigailhaddad.com/dod/#how (from methods/dod.md, which
`python -m digest.methods` writes from text.yaml's `methods`); each email ends with one line linking there
(topic_mail.footer, in render.py). Keep it in
step with parse.py, facts.py, render.py and run.py; tests/test_digest.py checks the committed file matches.
"""
from __future__ import annotations

import sys
from pathlib import Path

from .text import REPO, t

SLUG = "dod"

G = f"{REPO}/blob/main"


def text() -> str:
    return t("methods", code=G)


def write(root: Path) -> Path:
    p = root / "methods" / f"{SLUG}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text(), encoding="utf-8")
    return p


if __name__ == "__main__":
    print(write(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
