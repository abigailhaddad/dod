"""The email, in Markdown, from facts.compute(). Every number comes from the facts dict, and every quoted phrase
is checked against the paragraph it came from (check()).
"""
from __future__ import annotations

import datetime as dt
import re

from topic_mail import footer, how_url

from .methods import SLUG
from .text import REPO, TEXT, TOPIC, t

WEEKDAY = TEXT["weekdays"]
MONTH = TEXT["months"]
ACRONYMS = {"U.S.", "DARPA"}
LINE_PURPOSE_WORDS = 2   # an award line quotes 'for ...' when it has at least this many words (the lead: 3)


def money(x: float) -> str:
    """$16.1 billion, $1.53 billion, $332.5 million, $9.8 million. The exact figure is in the quote beside it."""
    if x >= 1e9:
        s = f"{x / 1e9:.2f}".rstrip("0").rstrip(".")
        return t("billions", x=s)
    if x >= 1e6:
        s = f"{x / 1e6:.1f}".rstrip("0").rstrip(".")
        return t("millions", x=s)
    return f"${x:,.0f}"


def day(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{MONTH[d.month - 1][:3]}. {d.day}" if d.month != 5 else f"{MONTH[4]} {d.day}"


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
        return t("no_agency")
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
        name = t("name_unextracted", opening=a["opening"])
    else:
        name = t("company_unextracted")
    return name + (t("and_others") if a["multi"] else "")


def subject(f: dict) -> str:
    return t("subject", topic=TOPIC, week=week_label(f["week"]))


def _quote(s: str) -> str:
    return f"“{s}”"


def _link(a: dict) -> str:
    return t("announcement_link", day=day(a["date"]), link=a["link"])


def _when(iso: str, after: str) -> str:
    d, a = dt.date.fromisoformat(iso), dt.date.fromisoformat(after)
    return WEEKDAY[d.weekday()] if 0 < (d - a).days < 7 else day(iso)


def _purpose(a: dict, min_words: int) -> str | None:
    p = a.get("purpose")
    return p if p and len(p.replace("…", " ").split()) >= min_words else None


def _what(a: dict, phrase: bool = True) -> str:
    """What the figure is, then what is being bought ('for ...', quoted) when the text says so right after the
    figure; otherwise the quoted phrase the figure came from (or nothing more, phrase=False)."""
    p = _purpose(a, LINE_PURPOSE_WORDS)
    if p:
        return t("what_purpose", kind=a["kind"], purpose=_quote(t("purpose", purpose=p)))
    return t("what_phrase", kind=a["kind"], phrase=_quote(a["phrase"])) if phrase else a["kind"]


def lead(f: dict) -> str:
    a = f["lead"]
    if a is None:
        return t("lead_none")
    purpose = _purpose(a, 3)
    what = t("lead_amount", amount=money(a["amount"]), combined=t("combined") if a["multi"] else "",
             noun=t("noun_ceiling") if "ceiling" in a["kind"] else t("noun_award"))
    purpose_q = _quote(t("purpose", purpose=purpose)) if purpose else None
    service = agency(a["agency"])
    if a["withdrawn"]:
        c = next(c for c in a["corrections"] if c["withdrawn"])
        return t("lead_withdrawn", what=what, service=service,
                 purpose=t("lead_withdrawn_purpose", quote=purpose_q) if purpose else "",
                 when=_when(c["date"], a["date"]), quote=_quote(c["quote"]), link=c["link"])
    name = (a["company"] and a["company"].rstrip("*").strip()) or (a["opening"] and _quote(a["opening"])) \
        or t("lead_no_name")
    return t("lead", what=what, service=service, name=name, others=t("and_others") if a["multi"] else "",
             purpose=t("lead_purpose", quote=purpose_q) if purpose else "", link=_link(a))


def award_line(a: dict) -> str:
    s = t("award_line", who=who(a), agency=agency(a["agency"]), amount=money(a["amount"]), what=_what(a),
          link=_link(a))
    seen = set()
    for c in a.get("corrections", []):
        if not c["withdrawn"] and c["quote"] not in seen:
            seen.add(c["quote"])
            s += t("correction", day=day(c["date"]), quote=_quote(c["quote"]))
    return s


def bullets(f: dict) -> list[tuple[str, list[str]]]:
    """(section heading, lines). Sections with nothing in them are left out. Each award is in one section only.
    The lead is under its own heading and isn't repeated here."""
    out = []
    lead_a = f["lead"]
    if f["largest"]:
        out.append((t("heading_largest"), [award_line(a) for a in f["largest"]]))
    wd = [a for a in f["withdrawn"] if a is not lead_a]
    if wd:
        lines = []
        for a in wd:
            c = next(c for c in a["corrections"] if c["withdrawn"])
            lines.append(t("withdrawn_line", who=who(a), agency=agency(a["agency"]), amount=money(a["amount"]),
                           what=_what(a), link=_link(a), day=day(c["date"]), quote=_quote(c["quote"]),
                           correction=c["link"]))
        out.append((t("heading_withdrawn"), lines))
    if f["new_names"]:
        since = dt.date.fromisoformat(f["archive_start"]).year if f["archive_start"] else None
        lines = [t("new_name_line", who=who(a, place=True), agency=agency(a["agency"]), amount=money(a["amount"]),
                   what=_what(a, phrase=False), link=_link(a)) for a in f["new_names"]]
        out.append((t("heading_new_names", since=since), lines))
    if f["moves"]:
        lines = []
        for m in f["moves"]:
            s = t("move_line", agency=agency(m["agency"]), total=money(m["week_total"]), median=money(m["prior_median"]))
            if m["largest"] and m["week_total"] > m["prior_median"]:
                s += t("move_largest", amount=money(m["largest"]["amount"]))
            lines.append(s)
        out.append((t("heading_moves"), lines))
    if f["flagged"]:
        lines = []
        for a in f["flagged"]:
            fl = "; ".join(_quote(q) for _, q in a["flags"])
            lines.append(t("flagged_line", who=who(a), agency=agency(a["agency"]), amount=money(a["amount"]), flags=fl,
                           link=_link(a)))
        out.append((t("heading_flagged"), lines))
    return out


def note(f: dict) -> str | None:
    """What isn't comparable this week, when something isn't."""
    parts = []
    if f["missing_weekdays"]:
        parts.append(t("missing_days", days=", ".join(
            f"{WEEKDAY[dt.date.fromisoformat(d).weekday()]}, {day(d)}" for d in f["missing_weekdays"])))
    return " ".join(parts) or None


def body(f: dict) -> str:
    parts = [f"**{t('heading_top')}**\n\n" + lead(f)]
    for head, lines in bullets(f):
        parts.append(f"**{head}**\n\n" + "\n".join(f"- {x}" for x in lines))
    n = note(f)
    if n:
        parts.append(n)
    parts.append(footer(how_url(SLUG), REPO, claude=False))   # code only: no Claude text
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
    sources = [norm(x) for x in _quote_sources(f)]
    for q in QUOTE_RE.findall(text):
        for piece in (p.strip(" ,") for p in q.split("…")):
            if piece and not any(piece in s for s in sources):
                problems.append(f"quote not in source: {piece!r}")
    allowed = {money(x) for x in _money_values(f)}
    for m in re.finditer(r"\$[\d.,]+ (?:million|billion)", QUOTE_RE.sub("", text)):
        if m.group() not in allowed:
            problems.append(f"dollar figure not computed: {m.group()}")
    paras = text.split("\n\n")
    lead_text = QUOTE_RE.sub("", paras[1] if paras[0] == f"**{t('heading_top')}**" and len(paras) > 1 else paras[0])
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
