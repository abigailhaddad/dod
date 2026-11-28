"""How the DoD contract announcements email is made. Shown on data-stories.abigailhaddad.com/dod/#how (from
methods/dod.md, which `python -m digest.methods` writes); each email ends with one line linking there. Keep this in
step with parse.py, facts.py, render.py and run.py; tests/test_digest.py checks the committed file matches.
"""
from __future__ import annotations

import sys
from pathlib import Path

SITE = "https://data-stories.abigailhaddad.com"
SLUG = "dod"

METHOD = """\
Each Thursday this email covers the previous Monday-to-Sunday week of the Defense Department's daily contract \
announcements (war.gov/News/Contracts). A scraper on github.com/abigailhaddad/dod copies every announcement to \
huggingface.co/datasets/abigailhaddad/dod-daily-contracts, one row per award paragraph, back to July 2014. A week \
is the announcement dates in war.gov's article addresses.

Dollar figures: the email uses the first dollar figure in each award paragraph, which is the figure war.gov leads \
with. What that figure is depends on the paragraph: the value of a new contract, a modification or an order, a \
ceiling or maximum (common for indefinite-delivery contracts, where actual orders may total far less), an estimated \
value, a combined ceiling shared by several companies, or the cumulative value of a contract after a \
modification. Each figure in the email says which, in plain words chosen by code from the words around it, and \
quotes the phrase it came from. Later figures in a paragraph (obligated funds, options, earlier totals) are not \
used. Paragraphs that start with CORRECTION, UPDATE or NOTE are not counted as awards. A few rows of the dataset \
hold several award paragraphs run together; the email splits them after each "... is the contracting activity" \
sentence and counts each piece that has its own dollar figure as an award.

Corrections: an award is matched to a later correction when the correction names the award's announcement date \
and also its first dollar figure, one of its contract numbers, or its company. A correction that says the award was \
not made ("not awarded", "erroneously published") takes it out of the rankings and totals and lists it as \
withdrawn; other corrections are quoted under the award. Only corrections published by the time the email is built \
are seen.

Company names are the opening "Company, City, State" of each paragraph, split off by a pattern match \
(github.com/abigailhaddad/dod, fields.py); they are as war.gov wrote them, and the email says nothing about who a \
company is beyond that. For a paragraph naming several companies, the first is shown, followed by "and others". \
"Names not in any earlier announcement" are companies whose name (lower case, punctuation and endings such as Inc. \
and LLC dropped) appears nowhere in the text of any earlier announcement in the dataset, and is not a near spelling \
of an earlier extracted name. A misspelled or renamed company can still show up there, and a company with no \
extracted name can't.

Service totals add up each service's first-listed figures for the week, with each agency header mapped to one \
spelling. Because ceilings and modifications are added together, a total is a rough measure of announced activity, \
not of money obligated. A service is listed when its week total differs from the median of its previous eight \
weeks by at least $500 million and by a factor of at least 2.5 (medians under $50 million count as $50 million).

"Sole-source, not competed or undefinitized" lists awards whose paragraph says "sole-source", "not competitively \
procured", "not competed", "other than full and open competition", "only one responsible source", "undefinitized" \
or "letter contract", quoting the sentence.

The email is written entirely by code; no AI is used. Before it is saved, code checks that every quote appears word \
for word in its paragraph and every dollar figure is one it computed. It is sent only for the newest full week, \
once, and only if the dataset was updated in the past 48 hours and has announcements dated after the week; \
otherwise it is saved as a draft. Code: github.com/abigailhaddad/dod (digest/).
"""


def footer() -> str:
    return f"How this is made, and past editions: {SITE}/{SLUG}/#how"


def text() -> str:
    return METHOD


def write(root: Path) -> Path:
    p = root / "methods" / f"{SLUG}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text(), encoding="utf-8")
    return p


if __name__ == "__main__":
    print(write(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
