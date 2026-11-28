"""The email, in Markdown, from facts.compute(). Every number comes from the facts dict, and every quoted phrase
is checked against the paragraph it came from (check()).
"""
from __future__ import annotations

import datetime as dt
import re

from .methods import footer

TOPIC = "DoD contract announcements"
WEEKDAY = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTH = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
         "November", "December"]
ACRONYMS = {"U.S.", "DARPA"}


def money(x: float) -> str:
    """$16.1 billion, $1.53 billion, $332.5 million, $9.8 million. The exact figure is in the quote beside it."""
    if x >= 1e9:
        s = f"{x / 1e9:.2f}".rstrip("0").rstrip(".")
        return f"${s} billion"
    if x >= 1e6:
        s = f"{x / 1e6:.1f}".rstrip("0").rstrip(".")
        return f"${s} million"
    return f"${x:,.0f}"


def day(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{MONTH[d.month - 1][:3]}. {d.day}" if d.month != 5 else f"May {d.day}"


def week_label(week: str) -> str:
    s = dt.date.fromisoformat(week)
    e = s + dt.timedelta(days=6)
    if s.month == e.month:
        return f"{MONTH[s.month - 1]} {s.day}–{e.day}, {e.year}"
    if s.year == e.year:
        return f"{MONTH[s.month - 1]} {s.day} – {MONTH[e.month - 1]} {e.day}, {e.year}"
    return f"{MONTH[s.month - 1]} {s.day}, {s.year} – {MONTH[e.month - 1]} {e.day}, {e.year}"


def agency(a: str | None) -> str:
    if not a:
        return "agency not given"
    out = []
    for w in a.split():
        if w in ACRONYMS:
            out.append(w)
        elif w.lower() in {"and", "of", "for", "the"} and out:
            out.append(w.lower())
        else:
            out.append(w.capitalize() if not w.startswith("U.S") else w)
    return " ".join(out)


def who(a: dict, place: bool = False) -> str:
    if a["company"]:
        name = f"**{a['company'].rstrip('*').strip()}**" + (f" ({a['place']})" if place and a["place"] else "")
    elif a["opening"]:
        name = f"**“{a['opening']}”** (name not extracted)"
    else:
        name = "**company not extracted**"
    return name + (" and others" if a["multi"] else "")


def subject(f: dict) -> str:
    return f"DoD contract announcements: week of {week_label(f['week'])}"


def _quote(s: str) -> str:
    return f"“{s}”"


def _link(a: dict) -> str:
    return f"[{day(a['date'])} announcement]({a['link']})"


def _when(iso: str, after: str) -> str:
    d, a = dt.date.fromisoformat(iso), dt.date.fromisoformat(after)
    return WEEKDAY[d.weekday()] if 0 < (d - a).days < 7 else day(iso)


def lead(f: dict) -> str:
    a = f["lead"]
    if a is None:
        return "No contract awards were announced this week."
    purpose = a["purpose"] if a["purpose"] and len(a["purpose"].split()) >= 3 else None
    what = f"{money(a['amount'])} {'combined ' if a['multi'] else ''}{'ceiling' if 'ceiling' in a['kind'] else 'award'}"
    service = agency(a["agency"])
    if a["withdrawn"]:
        c = next(c for c in a["corrections"] if c["withdrawn"])
        return (f"The week's largest announcement, a {what} from the {service}"
                + (f" {_quote('for ' + purpose)}" if purpose else "")
                + f", was withdrawn in a correction posted {_when(c['date'], a['date'])}: {_quote(c['quote'])} "
                f"([correction]({c['link']}))")
    name = (a["company"] and a["company"].rstrip("*").strip()) or (a["opening"] and _quote(a["opening"])) \
        or "a company the text names"
    return (f"The largest award announced this week: {what} from the {service} to {name}"
            + (" and others" if a["multi"] else "")
            + (f", {_quote('for ' + purpose)}" if purpose else "") + f" ({_link(a)}).")


def award_line(a: dict) -> str:
    s = f"{who(a)}, {agency(a['agency'])}: {money(a['amount'])}, {a['kind']} ({_quote(a['phrase'])}). {_link(a)}."
    seen = set()
    for c in a.get("corrections", []):
        if not c["withdrawn"] and c["quote"] not in seen:
            seen.add(c["quote"])
            s += f" Correction posted {day(c['date'])}: {_quote(c['quote'])}"
    return s


def bullets(f: dict) -> list[tuple[str, list[str]]]:
    """(section heading, lines). Sections with nothing in them are left out."""
    out = []
    lead_a = f["lead"]
    if lead_a is not None and not lead_a["withdrawn"]:
        out.append(("Largest awards", [award_line(lead_a)] + [award_line(a) for a in f["largest"]]))
    elif f["largest"]:
        out.append(("Largest awards", [award_line(a) for a in f["largest"]]))
    wd = [a for a in f["withdrawn"] if a is not lead_a]
    if wd or (lead_a is not None and lead_a["withdrawn"]):
        lines = []
        for a in f["withdrawn"]:
            c = next(c for c in a["corrections"] if c["withdrawn"])
            lines.append(f"{who(a)}, {agency(a['agency'])}: {money(a['amount'])}, {a['kind']} "
                         f"({_quote(a['phrase'])}). {_link(a)}. "
                         f"Correction posted {day(c['date'])}: {_quote(c['quote'])} ([correction]({c['link']}))")
        out.append(("Withdrawn after announcement", lines))
    if f["new_names"]:
        since = dt.date.fromisoformat(f["archive_start"]).year if f["archive_start"] else None
        lines = [f"{who(a, place=True)}, {agency(a['agency'])}: "
                 f"{money(a['amount'])}, {a['kind']}. {_link(a)}." for a in f["new_names"]]
        out.append((f"Company names not in any earlier announcement back to {since}", lines))
    if f["moves"]:
        lines = []
        for m in f["moves"]:
            s = (f"**{agency(m['agency'])}**: {money(m['week_total'])} in announced first-listed amounts, against a "
                 f"median of {money(m['prior_median'])} a week over the previous eight weeks.")
            if m["largest"] and m["week_total"] > m["prior_median"]:
                s += f" Largest single item: {money(m['largest']['amount'])}."
            lines.append(s)
        out.append(("Biggest moves by service", lines))
    if f["flagged"]:
        lines = []
        for a in f["flagged"]:
            fl = "; ".join(_quote(q) for _, q in a["flags"])
            lines.append(f"{who(a)}, {agency(a['agency'])}: {money(a['amount'])}. {fl} {_link(a)}.")
        out.append(("Sole-source, not competed or undefinitized, as the text says", lines))
    return out


def note(f: dict) -> str | None:
    """What isn't comparable this week, when something isn't."""
    parts = []
    if f["missing_weekdays"]:
        parts.append("No announcements are dated " + ", ".join(
            f"{WEEKDAY[dt.date.fromisoformat(d).weekday()]}, {day(d)}" for d in f["missing_weekdays"]) + ".")
    return " ".join(parts) or None


def body(f: dict) -> str:
    parts = [lead(f)]
    for head, lines in bullets(f):
        parts.append(f"**{head}**\n\n" + "\n".join(f"- {x}" for x in lines))
    n = note(f)
    if n:
        parts.append(n)
    parts.append(footer())
    return "\n\n".join(parts) + "\n"


# ---- checks run before anything is saved or sent ----

QUOTE_RE = re.compile(r"“([^”]+)”")
NUM_RE = re.compile(r"\$[\d.,]+(?: (?:million|billion))?|\b\d[\d,.]*\b")


def _quote_sources(f: dict) -> list[str]:
    texts = []
    for a in ([f["lead"]] if f["lead"] else []) + f["largest"] + f["withdrawn"] + f["new_names"] + f["flagged"]:
        texts.append(a["text"])
        texts += [c["quote"] for c in a.get("corrections", [])]
    return texts


def check(f: dict, subj: str, text: str) -> list[str]:
    """Problems that stop the email: a quote not found word for word in its source paragraph, a dollar figure
    that isn't one of the computed ones, more than one number in the lead outside quotes, or a count in the
    subject or a heading."""
    problems = []
    norm = lambda s: re.sub(r"\s+", " ", s)
    sources = [norm(t) for t in _quote_sources(f)]
    for q in QUOTE_RE.findall(text):
        for piece in (p.strip(" ,") for p in q.split("…")):
            if piece and not any(piece in s for s in sources):
                problems.append(f"quote not in source: {piece!r}")
    allowed = {money(x) for x in _money_values(f)}
    for m in re.finditer(r"\$[\d.,]+ (?:million|billion)", QUOTE_RE.sub("", text)):
        if m.group() not in allowed:
            problems.append(f"dollar figure not computed: {m.group()}")
    lead_text = QUOTE_RE.sub("", text.split("\n\n", 1)[0])
    lead_text = re.sub(r"\]\([^)]*\)", "]", lead_text)
    lead_text = re.sub(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\.? \d{1,2}\b", "", lead_text)
    if len(NUM_RE.findall(lead_text)) > 1:
        problems.append(f"more than one number in the lead: {NUM_RE.findall(lead_text)}")
    for h in [subj] + re.findall(r"^\*\*([^*]+)\*\*$", text, re.M):
        if re.search(r"\(\d+\)|\b\d+ (?:awards|contracts|companies|items)\b", h):
            problems.append(f"count in subject or heading: {h!r}")
    return problems


def _money_values(f: dict) -> list[float]:
    vals = []
    for a in ([f["lead"]] if f["lead"] else []) + f["largest"] + f["withdrawn"] + f["new_names"] + f["flagged"]:
        vals.append(a["amount"])
    for m in f["moves"]:
        vals += [m["week_total"], m["prior_median"]] + ([m["largest"]["amount"]] if m["largest"] else [])
    return vals
