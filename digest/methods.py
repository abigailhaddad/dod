"""How the DoD contract announcements email is made. Shown on data-stories.abigailhaddad.com/dod/#how (from
methods/dod.md, which `python -m digest.methods` writes); each email ends with one line linking there. Keep this in
step with parse.py, facts.py, render.py and run.py; tests/test_digest.py checks the committed file matches.
"""
from __future__ import annotations

import sys
from pathlib import Path

SITE = "https://data-stories.abigailhaddad.com"
SLUG = "dod"

REPO = "https://github.com/abigailhaddad/dod"
G = f"{REPO}/blob/main"

# One sentence and a bullet per step, each linking to the file that does it. Thresholds, patterns and term lists stay
# in the code, not here, so this page can't drift from it (tests/test_digest.py checks).
METHOD = f"""\
This weekly email covers the Defense Department's daily contract announcements for the previous Monday-to-Sunday \
week.

- Data: [war.gov/News/Contracts](https://www.war.gov/News/Contracts/), copied to a \
[Hugging Face dataset](https://huggingface.co/datasets/abigailhaddad/dod-daily-contracts) by \
[the daily scraper]({G}/scrape.py)
- Reading each award: dollar figure, company, corrections and competition wording are found by pattern \
([digest/parse.py]({G}/digest/parse.py), [fields.py]({G}/fields.py))
- Selection: largest awards, company names not in any earlier announcement, and service totals far from their \
usual week ([digest/facts.py]({G}/digest/facts.py))
- Writing: code only ([digest/render.py]({G}/digest/render.py))
- Checks: each quote must appear word for word in its announcement and each dollar figure must be one the code \
computed, or nothing is drafted or sent \
([digest/render.py]({G}/digest/render.py)); a send needs a freshly updated dataset ([digest/run.py]({G}/digest/run.py))
- Caveat: the dollar figure war.gov leads with may be a contract ceiling or the value of a modification, not money \
spent; each figure in the email says which kind it is
"""


def footer() -> str:
    return f"[How this is made]({SITE}/{SLUG}/#how) · [Code]({REPO})"


def text() -> str:
    return METHOD


def write(root: Path) -> Path:
    p = root / "methods" / f"{SLUG}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text(), encoding="utf-8")
    return p


if __name__ == "__main__":
    print(write(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
