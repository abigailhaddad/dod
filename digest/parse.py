"""Reading one award paragraph: its first dollar figure and what the text calls it, the phrase that figure came
from, corrections and withdrawals, sole-source and undefinitized wording, and a name key for "seen before?".

Everything here works on the paragraph text exactly as war.gov published it. Nothing is inferred about a company
beyond the words in the text.
"""
from __future__ import annotations

import datetime as dt
import re

# A leading tag marks a row that corrects or updates an earlier announcement rather than announcing an award.
# war.gov's own spellings include CORECTION, CORRECTON and UDPATE.
TAG_RE = re.compile(r"^\W*(correction|corection|correcton|update|udpate|note)\s*:", re.I)

# $1,234,567 / $1,234,567.89 / $45 million / $1.2 billion. A trailing sentence period is not a decimal.
AMOUNT_RE = re.compile(r"\$\s?(\d{1,3}(?:,\s?\d{3})+|\d+)(\.\d+)?(?:\s+(million|billion)\b)?")

# Words that start the clause a headline figure belongs to, searched for backwards from the figure.
VERB_RE = re.compile(
    r"\b(?:awarded|compete for each order of|brings? the (?:total )?cumulative (?:face )?value(?: of the contract)? to"
    r"|in the amount of|added as an awardee)\b", re.I)
# After the figure the phrase runs on until one of these (or STOP_WORDS words).
STOP_RE = re.compile(r"\s(?:for|to|under|against|that|which|in support|on behalf|exercising)\s"
                     r"|\swith (?:a|an|one|two|three|four|five|six)\s|;|\.\s|\.$", re.I)
STOP_WORDS = 12
PAREN_RE = re.compile(r"\s*\([^()]{0,120}\)")

MULTI_RE = re.compile(r"multiple[- ]award|will compete for each order|\bcombined\b|have been awarded|"
                      r"are awarded|were awarded|are being awarded", re.I)

# Competition and pricing wording worth pointing out when the text states it.
FLAGS = (
    ("sole-source", re.compile(r"sole[- ]source", re.I)),
    ("not competed", re.compile(r"not competitively procured|(?:was|were) not competed"
                                r"|other than full and open competition|only one responsible source", re.I)),
    ("undefinitized", re.compile(r"undefinitized", re.I)),
    ("letter contract", re.compile(r"letter contract", re.I)),
)

# A correction that says the award never happened. "not awarded on that date" / "will be awarded" are date fixes.
WITHDRAWN_RE = re.compile(r"not (?:been )?awarded|erroneously published|incorrectly announced|rescinded", re.I)
NOT_WITHDRAWN_RE = re.compile(r"not (?:been )?awarded on that date|will be awarded|correct award date", re.I)

CONTRACT_NO_RE = re.compile(r"\b[A-Z0-9]{5,6}-?\d{2}-?[A-Z]-?[A-Z0-9]{4,5}\b")

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
SUFFIXES = {"inc", "llc", "corp", "corporation", "co", "company", "ltd", "lp", "l", "p", "jv", "the", "incorporated",
            "llp", "pllc", "plc", "pc", "limited", "a"}


def is_tagged(text: str) -> bool:
    return bool(TAG_RE.match(text or ""))


def amounts(text: str) -> list[tuple[float, int, int]]:
    """Every dollar figure in the text: (dollars, start, end)."""
    out = []
    for m in AMOUNT_RE.finditer(text or ""):
        whole = float(re.sub(r"[,\s]", "", m.group(1)))  # "$10,127, 935" is a war.gov typo for $10,127,935
        frac = m.group(2)
        unit = m.group(3)
        if unit:
            v = (whole + (float(frac) if frac else 0.0)) * (1e6 if unit.lower() == "million" else 1e9)
        else:
            # cents only: "$33,718,966.88"; "$95,000.000" (a typo) reads as $95,000
            v = whole + (float(frac) if frac and len(frac) == 3 else 0.0)
        out.append((v, m.start(), m.end()))
    return out


def _phrase(text: str, start: int, end: int) -> tuple[str, int]:
    """The words the first figure sits in, quoted from the text: from the award verb (or up to ~12 words before)
    through the figure and the words after it, up to 'for', 'to', a sentence end or STOP_WORDS words.
    Parentheticals (contract numbers) become ' … '. Returns (phrase, where it ends in the text)."""
    left = None
    sent = max([x for x in sentence_ends(text) if x <= start], default=0)  # never reach back past a sentence end
    for m in VERB_RE.finditer(text, max(sent, start - 300), start):
        left = m.start()
    if left is None and sent > 0 and start - sent <= 120:
        left = sent + len(text[sent:]) - len(text[sent:].lstrip())
    if left is None:
        words = list(re.finditer(r"\S+", text[max(0, start - 90):start]))
        left = max(0, start - 90) + (words[1].start() if len(words) > 1 else 0)
    # Parentheticals after the figure are skipped over, not stopped at: "fixed-price incentive (firm-target)
    # modification" keeps the word "modification".
    pos, right = end, len(text)
    while True:
        stop = STOP_RE.search(text, pos)
        par = text.find("(", pos)
        if par != -1 and (stop is None or par < stop.start()):
            close = text.find(")", par)
            if close == -1 or close - par > 120:
                right = par
                break
            pos = close + 1
            continue
        right = stop.start() if stop else len(text)
        break
    words = list(re.finditer(r"\S+", PAREN_RE.sub(" ", text[end:right])))
    if len(words) > STOP_WORDS:  # count words without the parentheticals, then cut the original at that word
        kept, n = end, 0
        for m in re.finditer(r"\([^()]{0,120}\)|\S+", text[end:right]):
            if not m.group().startswith("("):
                n += 1
            kept = end + m.end()
            if n >= STOP_WORDS:
                break
        right = kept
    raw = PAREN_RE.sub(" … ", text[left:right])
    raw = re.sub(r"\s+", " ", raw).strip().rstrip(",").strip()
    while True:
        new = re.sub(r"(?:\s…)+$", "", raw).strip().rstrip(",").strip()
        new = re.sub(r"\s+(?:and|or|with|a|an|the)$", "", new)
        if new == raw:
            break
        raw = new
    return raw, right


def _kind(phrase: str, amount_text: str, context: str) -> str:
    """What the text calls the figure, in plain words, from the phrase it came from. `context` is the text from
    the first 'awarded' before the figure to the end of the phrase, for the kind of action."""
    i = phrase.find(amount_text)
    pre, post = phrase[:i].lower(), phrase[i + len(amount_text):].lower()
    allw = re.sub(r"for each order of", "", context.lower())
    pre, post = pre.replace("fixed-ceiling", ""), post.replace("fixed-ceiling", "")  # a contract type, not a value
    if re.search(r"cumulative (?:face )?value(?: of the contract)? to\s*$", pre):
        what = "cumulative value after this action"
    elif re.search(r"not[- ]to[- ]exceed|ceiling|maximum", pre) or "ceiling" in post:
        what = "combined ceiling" if re.search(r"combined|cumulative", pre) else "ceiling"
    elif "combined" in pre or "cumulative" in pre:
        what = "combined value"
    elif "estimated" in pre:
        what = "estimated value"
    else:
        what = "value"
    if "undefinitized" in allw:
        action = "an undefinitized action"
    elif "modification" in allw:
        action = "a modification"
    elif re.search(r"\border\b", allw):
        action = "an order"
    else:
        action = "a contract"
    return f"announced {what} of {action}" if not what.startswith("cumulative") else what


def headline(text: str) -> dict | None:
    """The first dollar figure in the paragraph (war.gov's lead figure for the award), what it is, and the
    phrase it came from. None when the paragraph has no dollar figure."""
    a = amounts(text)
    if not a:
        return None
    v, s, e = a[0]
    phrase, right = _phrase(text, s, e)
    amt = text[s:e]
    if amt not in phrase:  # should not happen; keep the figure itself as the quote
        phrase, right = amt, e
    first = re.compile(r"\bawarded\b|\bcompete\b", re.I).search(text, max(0, s - 300), s)
    context = text[first.start() if first else max(0, s - 300):right]
    return {"amount": v, "amount_text": amt, "phrase": phrase, "end": right, "kind": _kind(phrase, amt, context)}


def purpose(text: str, after: int, max_words: int = 12) -> str | None:
    """'for <what>' right after the headline phrase, quoted from the text, or None."""
    m = re.compile(r"\sfor\s").search(text, after, after + 220)
    if not m:
        return None
    rest = text[m.end():]
    end = re.search(r"\.\s|\.$|,|;|\(|\s(?:at|in|with|under|through)\s", rest)
    seg = rest[:end.start()] if end else rest
    words = seg.split()
    if not words or len(words) > max_words:
        return None
    return " ".join(words)


def is_multi(text: str, company: str | None) -> bool:
    head = text[:1500]
    verb = re.search(r"awarded|will compete", head)
    pre = head[:verb.start()] if verb else head
    return bool(MULTI_RE.search(head)) or pre.count(";") >= 1


def flags(text: str) -> list[tuple[str, str]]:
    """(flag, quoted sentence fragment) for each competition/pricing flag the text states."""
    out = []
    for name, rx in FLAGS:
        m = rx.search(text)
        if m:
            out.append((name, sentence_around(text, m.start(), m.end(), max_words=16)))
    return out


ABBREV = {"inc", "co", "corp", "ltd", "llc", "no", "nos", "st", "ft", "mt", "jr", "sr", "dr", "mr", "ms", "vs",
          "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "gen", "col", "lt",
          "capt", "cmdr", "adm", "sgt", "maj", "approx", "est", "dept", "div", "bros", "intl", "assn", "u.s", "l.p",
          "d.c", "s.a", "n.a", "u.k", "e.g", "i.e", "etc"}
_END_RE = re.compile(r"\.(?=\s+[A-Z0-9(\"“$]|\s*$)")


def sentence_ends(text: str) -> list[int]:
    """Positions just after each sentence-ending period, skipping abbreviations (Inc., Nov., U.S., D.C.) and
    initials."""
    out = []
    for m in _END_RE.finditer(text):
        w = re.search(r"([A-Za-z.]+)$", text[:m.start()])
        word = w.group(1).lower().strip(".") if w else ""
        if word in ABBREV or re.fullmatch(r"(?:[a-z]\.)*[a-z]", word):
            continue
        out.append(m.end())
    return out


def sentence_around(text: str, s: int, e: int, max_words: int = 22) -> str:
    """The sentence holding text[s:e], cut to max_words around the match (cut ends are marked with …)."""
    ends = sentence_ends(text)
    left = max([x for x in ends if x <= s], default=0)
    right = min([x for x in ends if x >= e], default=len(text))
    seg = re.sub(r"\s+", " ", text[left:right]).strip()
    words = seg.split()
    if len(words) <= max_words:
        return seg
    k = len(re.sub(r"\s+", " ", text[left:s]).split())
    lo = max(0, min(k - 4, len(words) - max_words))
    hi = lo + max_words
    return ("… " if lo > 0 else "") + " ".join(words[lo:hi]) + (" …" if hi < len(words) else "")


def contract_numbers(text: str) -> set[str]:
    return {re.sub(r"-", "", m.group()) for m in CONTRACT_NO_RE.finditer(text or "")}


def date_patterns(d: dt.date) -> re.Pattern:
    """How a correction writes an announcement date: 'Nov. 20, 2026', 'November 20', 'Sept. 9', 'Mar. 28'."""
    full = MONTHS[d.month - 1]
    alts = {full, full[:3] + r"\.?"}
    if full == "September":
        alts.add(r"Sept\.?")
    alt = "|".join(sorted(alts, key=len, reverse=True))
    return re.compile(rf"\b(?:{alt})\s+{d.day}\b")


def correction_matches(corr: str, award_text: str, award_date: dt.date, company: str | None,
                       amount_text: str | None) -> bool:
    """A correction refers to an award if it names the award's date and also its first dollar figure, one of
    its contract numbers, or its company name."""
    if not date_patterns(award_date).search(corr):
        return False
    if amount_text and amount_text.rstrip(".,") in corr:
        return True
    if contract_numbers(award_text) & contract_numbers(corr):
        return True
    k = name_key(company)
    return bool(k) and f" {k} " in f" {norm_text(corr)} "


def is_withdrawal(corr: str) -> bool:
    return bool(WITHDRAWN_RE.search(corr)) and not NOT_WITHDRAWN_RE.search(corr)


def norm_text(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[’'`]", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def name_key(company: str | None) -> str | None:
    """A company name reduced for matching: lower case, punctuation and corporate suffixes dropped.
    None when what's left is too short to search for safely."""
    if not company:
        return None
    w = norm_text(re.sub(r"\([^)]*\)", " ", company)).split()
    while w and w[-1] in SUFFIXES:
        w.pop()
    while w and w[0] == "the":
        w.pop(0)
    k = " ".join(w)
    return k if len(k) >= 4 else None


PART_SPLIT_RE = re.compile(r",?\s+(?:doing business as|d/b/a|dba|managed by|comprised of|a division of|a subsidiary of"
                           r"|operating as|formerly)\s+|\s+[–—-]\s+|,", re.I)
GENERIC = {"large business", "small business", "a jv", "joint venture"}


def name_keys(company: str | None) -> list[str]:
    """Keys for each part of a compound name: 'US Foods Inc., doing business as US Foods - San Francisco' gives
    'us foods' and 'us foods san francisco'... A name counts as new only if no part was seen before."""
    if not company:
        return []
    parts = PART_SPLIT_RE.split(re.sub(r"\([^)]*\)", " ", company))
    keys = []
    for p in parts:
        k = name_key(p)
        if k and k not in GENERIC and k not in keys:
            keys.append(k)
    return keys


def word_prefixes(key: str) -> list[str]:
    """'huntington ingalls industries mission technologies' -> 'huntington', 'huntington ingalls', ..."""
    w = key.split()
    return [" ".join(w[:i]) for i in range(1, len(w))]



# A few rows hold several award paragraphs run together (the page's markup didn't separate them). Each award
# paragraph ends with "... is the contracting activity (ID)." and sometimes "(Awarded Sept. 30, 2026)".
_SPLIT_RE = re.compile(r"contracting activity[^.]{0,100}\.(?:\s*\((?:awarded|award date)[^)]{0,40}\)\.?)?\s+(?=[A-Z])",
                       re.I)


def split_awards(text: str) -> list[str]:
    """The award paragraphs in one row: usually just [text]. A piece is split off only if it has its own dollar
    figure and award verb; otherwise it stays with the paragraph before it."""
    pieces, start = [], 0
    for m in _SPLIT_RE.finditer(text or ""):
        pieces.append(text[start:m.end()].strip())
        start = m.end()
    pieces.append((text or "")[start:].strip())
    out = []
    for p in pieces:
        if not p:
            continue
        if out and not (AMOUNT_RE.search(p) and re.search(r"\bawarded\b|\bcompete\b", p, re.I)):
            out[-1] = out[-1] + " " + p
        else:
            out.append(p)
    return out or [text]
