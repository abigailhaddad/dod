"""The email, in Markdown, from facts.compute(). Every number comes from the facts dict, and every quoted phrase
is checked against the paragraph it came from (check()).
"""
from __future__ import annotations

import datetime as dt
import re

from topic_mail import footer, how_url

from . import parse
from .methods import SLUG
from .rounding import round_money_parts
from .text import REPO, TEXT, TOPIC, t

WEEKDAY = TEXT["weekdays"]
MONTH = TEXT["months"]
ACRONYMS = {"U.S.", "DARPA"}
LINE_PURPOSE_WORDS = 2   # an award line quotes 'for ...' when it has at least this many words (the lead: 3)


def money(x: float) -> str:
    """$16.1 billion, $1.5 billion (from $1.53 billion), $333 million (from $332.5 million), $9.8 million: under
    $10 million one decimal, $10 million to under $1 billion whole millions, then billions with one decimal
    (rounding.round_money_parts). The exact figure is in the quote beside it."""
    if abs(x) >= 1e6:
        sign, n, unit = round_money_parts(x)
        return sign + t("billions" if unit == "B" else "millions", x=n)
    return f"${x:,.0f}"


def day(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{MONTH[d.month - 1][:3]}. {d.day}" if d.month != 5 else f"{MONTH[4]} {d.day}"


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


_SUFFIX_END = re.compile(r"\b(?:Corp|Co|Inc|LLC|L\.P|LP|Ltd|Corporation|Company|Incorporated)\.?\*{0,2}$")


def company_name(c: str) -> str:
    """war.gov's name as written, except two full company names separated by a comma ("Lockheed Martin Corp.,
    Lockheed Martin Aeronautics Co.") are joined with 'and', so the list doesn't run into what follows it. Names
    like "Rockwell Collins Inc., Government Systems" or "Weeks Marine, Inc." stay as they are."""
    c = re.sub(r"\*(?=[,\s]|$)", "", c).strip()   # war.gov's small-business mark, also mid-name ("Inc.,* doing business as"); in bold it breaks the Markdown
    parts = [p.strip() for p in c.split(", ")]
    if len(parts) == 2 and all(_SUFFIX_END.search(p) and len(p.split()) >= 2 for p in parts) \
            and parts[1][:1].isupper():
        return " and ".join(p.rstrip("*").strip() for p in parts)
    return c


def who(a: dict, place: bool = False) -> str:
    if a["company"]:
        name = f"**{company_name(a['company'])}**" + (f" ({a['place']})" if place and a["place"] else "")
    elif a["opening"]:
        name = t("name_unextracted", opening=a["opening"])
    else:
        name = t("company_unextracted")
    return name + (t("and_others") if a["multi"] else "")


# Most inboxes show 60-70 characters of a subject on a phone (the same cap as federal-ja-documents, 2026-11-29).
SUBJECT_MAX_CHARS = 70
# Words a subject cut short should not end on.
_DANGLING = frozenset({"a", "an", "and", "or", "of", "the", "for", "on", "in", "to", "at", "by", "with", "under",
                       "after", "from", "as", "its", "their", "while", "amid", "up"})


def cut_at_word(s: str, n: int) -> str:
    """s cut at a word boundary to at most n characters, with no ellipsis and no small word or punctuation left
    dangling at the cut."""
    s = " ".join(s.split())
    if len(s) <= n:
        return s
    words = s[:n + 1].split()
    if s[n] != " ":   # the last word runs past n
        words.pop()
    while words and (words[-1].lower().strip(",;:") in _DANGLING or words[-1] in {"—", "-", "–", "&"}):
        words.pop()
    return " ".join(words).rstrip(",;:—–-")


def subject_options(f: dict) -> list[str]:
    """Short lines about the top item, longest first, from the facts the top item shows (lead()): its dollar
    figure (money()), award or ceiling, combined or not, service, and the company when the text names one."""
    a = f["lead"]
    if a is None:
        return []
    kw = dict(amount=money(a["amount"]), combined=_combined(a),
              noun=t("noun_ceiling") if "ceiling" in a["kind"] else t("noun_award"), service=agency(a["agency"]),
              name=company_name(a["company"]) if a["company"] else "",
              others=t("and_others") if a["multi"] else "")
    forms = TEXT["subject_options_withdrawn"] if a["withdrawn"] else TEXT["subject_options"]
    return [x.format(**kw) for x in forms if kw["name"] or "{name}" not in x]


def subject(f: dict) -> str:
    """'<topic>: <the top item, short>'. No date. The first option that fits
    SUBJECT_MAX_CHARS; otherwise the shortest, cut at a word."""
    opts = subject_options(f)
    if not opts:
        return t("subject", topic=TOPIC, top=t("subject_none"))
    for o in opts:
        s = t("subject", topic=TOPIC, top=o)
        if len(s) <= SUBJECT_MAX_CHARS:
            return s
    return cut_at_word(t("subject", topic=TOPIC, top=opts[-1]), SUBJECT_MAX_CHARS)


def _quote(s: str) -> str:
    return f"“{parse.tidy_citation(s)}”"


def _link(a: dict) -> str:
    return t("announcement_link", day=day(a["date"]), link=a["link"])


def _when(iso: str) -> str:
    """Always the date with its weekday ("Monday, Nov. 23"): a bare weekday can fall outside the email's week."""
    return f"{WEEKDAY[dt.date.fromisoformat(iso).weekday()]}, {day(iso)}"


def _purpose(a: dict, min_words: int) -> tuple[str, str] | None:
    """(form, quoted words) for what the award buys (parse.purpose_clause), when it has at least min_words words."""
    p = a.get("purpose")
    if not p or len(p.replace("…", " ").split()) < min_words:
        return None
    form = a.get("purpose_form") or "for"
    return form, _quote(t("purpose", purpose=p) if form == "for" else p)


def plain_kind(kind: str) -> str:
    """parse's words for a figure in plain English (text.yaml kind_plain, in order): "announced combined ceiling of
    a contract" -> "announced combined maximum value of a contract", "an undefinitized action" -> "an action started
    before its terms or price were agreed (undefinitized)" (Dec 21, 2026 review: ceiling and undefinitized lose a
    reader). parse and the saved facts keep their own words; only the email's text changes."""
    for old, new in TEXT["kind_plain"].items():
        kind = kind.replace(old, new)
    return kind


def _kind_words(a: dict) -> str:
    """What the figure is, plus, for one company's own figure among several listed, how many and their sum."""
    if a.get("listed"):
        return plain_kind(a["kind"]) + t("listed", n=a["listed"], total=money(a["listed_total"]))
    return plain_kind(a["kind"])


def _combined(a: dict) -> str:
    """'combined ' for a figure shared by several awardees; not for one company's own figure (a.listed)."""
    return t("combined") if a["multi"] and not a.get("listed") else ""


def _what(a: dict, phrase: bool = True) -> str:
    """What the figure is, then what is being bought, quoted ('for ...', 'to ...' or 'This contract provides ...')
    when the text says so next to the figure; otherwise the quoted phrase the figure came from (phrase=True) or a
    plain statement that the text doesn't say (phrase=False)."""
    p = _purpose(a, LINE_PURPOSE_WORDS) or (None if phrase else _purpose(a, 1))  # "for trousers" beats nothing
    if p:
        return t("what_purpose_this" if p[0] == "this" else "what_purpose", kind=_kind_words(a), purpose=p[1])
    return t("what_phrase", kind=_kind_words(a), phrase=_quote(a["phrase"])) if phrase else t("what_unstated", kind=_kind_words(a))


def lead(f: dict) -> str:
    a = f["lead"]
    if a is None:
        return t("lead_none")
    p = _purpose(a, 3)
    purpose, purpose_q = (p[1], p[1]) if p else (None, None)
    what = t("lead_amount", amount=money(a["amount"]), combined=_combined(a),
             noun=t("noun_ceiling") if "ceiling" in a["kind"] else t("noun_award"))
    service = agency(a["agency"])
    if a["withdrawn"]:
        c = next(c for c in a["corrections"] if c["withdrawn"])
        return t("lead_withdrawn", what=what, service=service,
                 purpose=t("lead_withdrawn_purpose", quote=purpose_q) if p and p[0] != "this" else "",
                 when=_when(c["date"]), quote=_quote(c["quote"]), link=c["link"])
    name = (a["company"] and company_name(a["company"])) or (a["opening"] and _quote(a["opening"])) \
        or t("lead_no_name")
    return t("lead", what=what, service=service, name=name, others=t("and_others") if a["multi"] else "",
             purpose=t("lead_purpose_this" if p and p[0] == "this" else "lead_purpose", quote=purpose_q)
             if purpose else "", link=_link(a))


def award_line(a: dict) -> str:
    s = t("award_line", who=who(a), agency=agency(a["agency"]), amount=money(a["amount"]), what=_what(a),
          link=_link(a))
    seen = set()
    for c in a.get("corrections", []):
        if not c["withdrawn"] and c["quote"] not in seen:
            seen.add(c["quote"])
            s += t("correction", day=day(c["date"]), quote=_quote(c["quote"]))
    return s


def more_line(f: dict, section: str) -> str | None:
    """'5 of 9 shown; 4 more not listed.' under a section whose cap left items out (facts' "cut"), else None.
    The count shown is the section's own lines (for the largest awards, plus the top item when it wasn't withdrawn);
    the total adds what was cut. Items an earlier section already shows aren't counted in either."""
    more = f.get("cut", {}).get(section, 0)
    if not more:
        return None
    if section == "largest":
        lead_live = bool(f["lead"]) and not f["lead"]["withdrawn"]
        shown = len(f["largest"]) + lead_live
        return t("more_largest" if lead_live else "more_largest_withdrawn", shown=shown, total=shown + more, more=more)
    shown = len(f[section])
    return t("more_shown", shown=shown, total=shown + more, more=more)


def bullets(f: dict) -> list[tuple[str, list[str], str | None]]:
    """(section heading, lines, facts key for more_line()). Sections with nothing in them are left out. Each award is in one section only.
    The lead is under its own heading and isn't repeated here."""
    out = []
    lead_a = f["lead"]
    if f["largest"]:
        out.append((t("heading_largest"), [award_line(a) for a in f["largest"]], "largest"))
    wd = [a for a in f["withdrawn"] if a is not lead_a]
    if wd:
        lines = []
        for a in wd:
            c = next(c for c in a["corrections"] if c["withdrawn"])
            lines.append(t("withdrawn_line", who=who(a), agency=agency(a["agency"]), amount=money(a["amount"]),
                           what=_what(a), link=_link(a), day=day(c["date"]), quote=_quote(c["quote"]),
                           correction=c["link"]))
        out.append((t("heading_withdrawn"), lines, None))
    if f["new_names"]:
        since = dt.date.fromisoformat(f["archive_start"]).year if f["archive_start"] else None
        lines = [t("new_name_line", who=who(a, place=True), agency=agency(a["agency"]), amount=money(a["amount"]),
                   what=_what(a, phrase=False), link=_link(a)) for a in f["new_names"]]
        out.append((t("heading_new_names", since=since), lines, "new_names"))
    if f["moves"]:
        lines = []
        for m in f["moves"]:
            s = t("move_line", agency=agency(m["agency"]), total=money(m["week_total"]), median=money(m["prior_median"]))
            if m["largest"] and m["week_total"] > m["prior_median"]:
                s += t("move_largest", amount=money(m["largest"]["amount"]))
            lines.append(s)
        out.append((t("heading_moves"), lines, "moves"))
    if f["flagged"]:
        lines = []
        for a in f["flagged"]:
            fl = "; ".join(_quote(q) for _, q in a["flags"])
            lines.append(t("flagged_line", who=who(a), agency=agency(a["agency"]), amount=money(a["amount"]), flags=fl,
                           link=_link(a)))
        out.append((t("heading_flagged"), lines, "flagged"))
    return out


def note(f: dict) -> str | None:
    """What isn't comparable this week, when something isn't."""
    parts = []
    if f["missing_weekdays"]:
        parts.append(t("missing_days", days=", ".join(
            f"{WEEKDAY[dt.date.fromisoformat(d).weekday()]}, {day(d)}" for d in f["missing_weekdays"])))
    n = len(f["no_amount"])   # announcements dated in the week that have no dollar figure to rank or total
    if n:
        parts.append(t("no_amount_one") if n == 1 else t("no_amount_many", n=n))
    return " ".join(parts) or None


def body(f: dict) -> str:
    parts = [f"**{t('heading_top')}**\n\n" + lead(f)]
    for head, lines, section in bullets(f):
        parts.append(f"**{head}**\n\n" + "\n".join(f"- {x}" for x in lines))
        more = more_line(f, section) if section else None
        if more:
            parts.append(more)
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
    that isn't one of the computed ones, more than one number in the lead outside quotes, a count in the
    subject or a heading, a date in the subject, a number in the subject that the top item doesn't show, or a
    subject over SUBJECT_MAX_CHARS."""
    problems = []
    norm = lambda s: parse.tidy_citation(re.sub(r"\s+", " ", s))   # the display's citation tidying, both sides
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
    problems += subject_problems(subj, lead_para(text))
    return problems


MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|December"
          "|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec")
DATE_RE = re.compile(rf"\b(?:{MONTHS})\.? \d{{1,2}}\b|\b[Ww]eek (?:of|ending)\b")


def lead_para(text: str) -> str:
    """The top item's paragraph as the email shows it."""
    paras = text.split("\n\n")
    return paras[1] if paras[0] == f"**{t('heading_top')}**" and len(paras) > 1 else paras[0]


def subject_problems(subj: str, top: str) -> list[str]:
    """No date; at most SUBJECT_MAX_CHARS; every number (dollar figures as written) in the top item's text."""
    out = []
    if any(m.group() not in top for m in DATE_RE.finditer(subj)):   # unless the top item shows it
        out.append(f"date in subject: {subj!r}")
    if len(subj) > SUBJECT_MAX_CHARS:
        out.append(f"subject longer than {SUBJECT_MAX_CHARS} characters ({len(subj)}): {subj!r}")
    for n in NUM_RE.findall(subj):
        if n.rstrip(".,") not in top:
            out.append(f"number in subject not in the top item: {n!r}")
    return out


def _money_values(f: dict) -> list[float]:
    vals = []
    for a in ([f["lead"]] if f["lead"] else []) + f["largest"] + f["withdrawn"] + f["new_names"] + f["flagged"]:
        vals.append(a["amount"])
        if a.get("listed_total"):   # the sum of the figures the announcement lists, one per company (parse._own_figure)
            vals.append(a["listed_total"])
    for m in f["moves"]:
        vals += [m["week_total"], m["prior_median"]] + ([m["largest"]["amount"]] if m["largest"] else [])
    return vals
