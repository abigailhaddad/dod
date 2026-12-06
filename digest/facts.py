"""Everything the email says, computed from the dataset rows. render.py only formats what's here.

A week is Monday to Sunday by the announcement date in the dataset (the date in war.gov's article URL).
"""
from __future__ import annotations

import datetime as dt
import difflib
import statistics

import pandas as pd

from . import parse

TOP_AWARDS = 5          # the lead plus four more
TOP_NEW = 5
TOP_FLAGGED = 5
TOP_MOVES = 2
PRIOR_WEEKS = 8         # service totals are compared with the median of this many earlier weeks
MOVE_MIN_DIFF = 500e6   # a service's move must be at least this many dollars
MOVE_MIN_RATIO = 2.5    # and at least this many times (or 1/this) the median
MOVE_FLOOR = 50e6       # medians below this count as this, so a tiny base can't produce a huge ratio
NEAR_NAME = 0.88        # a name this close (difflib ratio) to an earlier one is not counted as new


def _agency(a) -> str | None:
    from build_web_data import normalize_agency  # the site's mapping of war.gov's agency-header spellings
    return normalize_agency(a)


def monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def last_full_week(today: dt.date) -> dt.date:
    """The Monday of the most recent Monday–Sunday week that has ended before `today`."""
    return monday(today) - dt.timedelta(days=7)


def _rows(df: pd.DataFrame) -> pd.DataFrame:
    """One row per award paragraph, as the dataset has them. (Until 2026-11 some dataset rows held several award
    paragraphs run together and this split them; the scraper now does that, and the published rows were repaired
    by scripts/split_merged_rows.py.) `seg` is always 0; it stays in the output so the facts file keeps its shape."""
    d = df.copy()
    d["day"] = pd.to_datetime(d["date"]).dt.date
    d["text"] = d["text"].fillna("")
    d["seg"] = 0
    d["tagged"] = d["text"].map(parse.is_tagged)
    return d


def _award(r) -> dict | None:
    h = parse.headline(r.text)
    if not h:
        return None
    pc = parse.purpose_clause(r.text, h["end"])
    company = r.company if isinstance(r.company, str) and r.company.strip() else None
    opening = None
    if not company:  # the text's own opening, quoted, when the name wasn't extracted
        import re
        m = re.search(r",?\s+(?:is|was|were|are|has|have|will)\b[^.]{0,40}?\b(?:awarded|compete)", r.text[:220])
        if m and 3 <= m.start() <= 140:
            opening = r.text[:m.start()].strip().rstrip(",")
    return {"date": r.day.isoformat(), "agency": _agency(r.agency), "agency_raw": r.agency, "company": company,
            "opening": opening, "place": r.place if isinstance(r.place, str) else None, "link": r.link,
            "row_index": int(r.row_index), "seg": int(r.seg), "amount": h["amount"], "amount_text": h["amount_text"],
            "phrase": h["phrase"], "kind": h["kind"], "listed": h.get("listed"),
            "listed_total": h.get("listed_total"), "purpose": pc and pc[1],
            "purpose_form": pc and pc[0],
            "multi": parse.is_multi(r.text, company), "flags": parse.flags(r.text),
            "name_key": parse.name_key(company), "text": r.text}


def _key(a: dict) -> tuple:
    """One award paragraph: its announcement, its place there, and its segment."""
    return a["link"], a["row_index"], a["seg"]


def _corrections(rows: pd.DataFrame, since: dt.date) -> list[dict]:
    c = rows[rows["tagged"] & (rows["day"] >= since)]
    return [{"date": r.day.isoformat(), "text": r.text, "link": r.link} for r in c.itertuples()]


def _attach_corrections(a: dict, corrs: list[dict]) -> None:
    d = dt.date.fromisoformat(a["date"])
    hits = [c for c in corrs if c["date"] >= a["date"]
            and parse.correction_matches(c["text"], a["text"], d, a["company"], a["amount_text"])]
    a["corrections"] = [{"date": c["date"], "link": c["link"], "withdrawn": parse.is_withdrawal(c["text"]),
                         "quote": _correction_quote(c["text"])} for c in hits]
    a["withdrawn"] = any(c["withdrawn"] for c in a["corrections"])


def _correction_quote(text: str) -> str:
    """The sentence of a correction that says what changed: the 'not awarded' sentence for a withdrawal, else the
    one naming the correct value."""
    import re
    for rx in (re.compile(r"not (?:been )?awarded", re.I), parse.WITHDRAWN_RE, re.compile(r"\bcorrect\b", re.I),
               re.compile(r"\S")):
        m = rx.search(text, len(text.split(":", 1)[0]) + 1)
        if m:
            return parse.sentence_around(text, m.start(), m.end(), max_words=30)
    return text[:200]


def _weekly_by_agency(awards: list[dict], weeks: list[dt.date]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    idx = {w: i for i, w in enumerate(weeks)}
    for a in awards:
        if a["withdrawn"] or not a["agency"]:
            continue
        w = monday(dt.date.fromisoformat(a["date"]))
        if w in idx:
            out.setdefault(a["agency"], [0.0] * len(weeks))[idx[w]] += a["amount"]
    return out


def compute(df: pd.DataFrame, week: dt.date, data_meta: dict | None = None) -> dict:
    if week.weekday() != 0:
        raise ValueError(f"{week} is not a Monday")
    end = week + dt.timedelta(days=6)
    rows = _rows(df)
    max_day = rows["day"].max()
    first = week - dt.timedelta(weeks=PRIOR_WEEKS)
    window = rows[(rows["day"] >= first) & (rows["day"] <= end)]
    corrs = _corrections(rows, first)

    awards, no_amount, tagged_in_week = [], [], 0
    for r in window.itertuples():
        if r.tagged:
            tagged_in_week += int(week <= r.day <= end)
            continue
        a = _award(r)
        if a is None:
            if week <= r.day <= end:
                no_amount.append({"date": r.day.isoformat(), "link": r.link, "text": r.text[:200]})
            continue
        _attach_corrections(a, corrs)
        awards.append(a)
    this = [a for a in awards if week.isoformat() <= a["date"] <= end.isoformat()]
    this.sort(key=lambda a: (-a["amount"], a["date"], a["row_index"], a["seg"]))
    live = [a for a in this if not a["withdrawn"]]
    withdrawn = [a for a in this if a["withdrawn"]]

    # Names new to the archive: not in any earlier paragraph's text, and not close to any earlier extracted name.
    earlier = rows[rows["day"] < week]
    corpus = " " + " ".join(parse.norm_text(t) for t in earlier["text"]) + " "
    earlier_keys = sorted({k for c in earlier["company"].dropna().unique() for k in parse.name_keys(c)})
    first_day = earlier["day"].min() if len(earlier) else None
    earlier_set = set(earlier_keys)
    new, seen_keys, near = [], set(), []
    for a in live:
        keys = parse.name_keys(a["company"])
        if not keys or keys[0] in seen_keys:
            continue
        seen_keys.add(keys[0])
        if any(f" {k} " in corpus for k in keys):
            continue
        prefix = next((p for k in keys for p in parse.word_prefixes(k) if p in earlier_set), None)
        if prefix:
            near.append({"company": a["company"], "near": prefix})
            continue
        close = next((c[0] for k in keys for c in [difflib.get_close_matches(k, earlier_keys, n=1, cutoff=NEAR_NAME)]
                      if c), None)
        if close:
            near.append({"company": a["company"], "near": close})
            continue
        new.append(a)
    no_name = sum(1 for a in live if not a["name_key"])

    # Service totals against the median of the previous weeks.
    weeks = [first + dt.timedelta(weeks=i) for i in range(PRIOR_WEEKS + 1)]
    by_agency = _weekly_by_agency(awards, weeks)
    moves = []
    for ag, vals in by_agency.items():
        cur, prior = vals[-1], vals[:-1]
        med = statistics.median(prior)
        diff = cur - med
        ratio = max(cur, MOVE_FLOOR) / max(med, MOVE_FLOOR)
        if abs(diff) >= MOVE_MIN_DIFF and (ratio >= MOVE_MIN_RATIO or ratio <= 1 / MOVE_MIN_RATIO):
            biggest = next((a for a in live if a["agency"] == ag), None)
            moves.append({"agency": ag, "week_total": cur, "prior_median": med, "diff": diff, "ratio": ratio,
                          "prior_weeks": prior, "largest": biggest and {k: biggest[k] for k in
                                                                         ("amount", "company", "opening", "link")}})
    moves.sort(key=lambda m: -max(m["ratio"], 1 / m["ratio"]))

    # Each award appears once in the email, in the first section that has it: the lead, largest, withdrawn, new
    # names, then flagged.
    lead = this[0] if this else None
    largest = [a for a in live if a is not lead][:TOP_AWARDS - 1]
    shown = {_key(a) for a in ([lead] if lead else []) + largest + withdrawn}
    new_left = [a for a in new if _key(a) not in shown]
    new_shown = new_left[:TOP_NEW]
    shown |= {_key(a) for a in new_shown}
    flagged_left = [a for a in live if a["flags"] and _key(a) not in shown]
    flagged = flagged_left[:TOP_FLAGGED]
    # What each cap left out, so the email can say so (render.more_line): items that qualified for a section, weren't
    # shown in an earlier one, and didn't fit.
    lead_live = bool(lead) and not lead["withdrawn"]
    cut = {"largest": len(live) - lead_live - len(largest), "new_names": len(new_left) - len(new_shown),
           "moves": max(len(moves) - TOP_MOVES, 0), "flagged": len(flagged_left) - len(flagged)}

    weekdays = [week + dt.timedelta(days=i) for i in range(5)]
    days_with_rows = set(rows.loc[(rows["day"] >= week) & (rows["day"] <= end), "day"])
    return {
        "week": week.isoformat(), "week_end": end.isoformat(), "data_through": max_day.isoformat(),
        "data": data_meta or {}, "archive_start": first_day.isoformat() if first_day else None,
        "rows_in_week": int(((rows["day"] >= week) & (rows["day"] <= end)).sum()),
        "awards_in_week": len(this), "tagged_in_week": tagged_in_week, "no_amount": no_amount,
        "missing_weekdays": [d.isoformat() for d in weekdays if d not in days_with_rows],
        "lead": lead, "largest": largest, "withdrawn": withdrawn,
        "new_names": new_shown, "new_names_total": len(new), "near_names": near, "no_name": no_name,
        "moves": moves[:TOP_MOVES], "moves_all": moves, "cut": cut, "live_in_week": len(live), "flagged": flagged,
        "flagged_total": sum(1 for a in live if a["flags"]),
        "week_total_live": sum(a["amount"] for a in live),
    }
