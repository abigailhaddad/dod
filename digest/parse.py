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


def _kind(phrase: str, amount_text: str, context: str, sentence: str = "", before: str = "") -> str:
    """What the text calls the figure, in plain words, from the phrase it came from. `context` is the text from
    the first 'awarded' before the figure to the end of the phrase, for the kind of action. `before` is the
    figure's own sentence up to the figure and `sentence` the whole sentence: the phrase can start after the
    words that say what the figure is ("The maximum combined dollar value, including ..., for all nine contracts
    is $4,000,000,000"), so "combined", "cumulative", "maximum", "ceiling" and "multiple-award" are looked for
    there too."""
    i = phrase.find(amount_text)
    pre, post = phrase[:i].lower(), phrase[i + len(amount_text):].lower()
    pre = before.lower() + " " + pre
    if re.search(r"multiple[- ]award", sentence, re.I) and not re.search(r"combined|cumulative", pre):
        pre += " combined"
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


def _own_figure(text: str, s: int, e: int) -> dict | None:
    """When the figure is one company's own, in a parenthetical with its contract number, and the sentence lists
    several such figures ("ADS, Virginia Beach, Virginia (SPE5B1-27-D-0003, $524,000,000); Culmen International LLC,
    Alexandria, Virginia (SPE5B1-27-D-0001, $125,000,000); ... have each been awarded"): the company's words through
    the closing parenthesis as the phrase, how many figures the sentence lists and their sum. None otherwise. The
    phrase used to be the bare figure, and the item read as one award shared by every company listed."""
    open_, close = text.rfind("(", 0, s), text.find(")", e)
    if open_ < 0 or close < 0 or ")" in text[open_:s] or close - open_ > 120 \
            or not CONTRACT_NO_RE.search(text[open_:close]):
        return None
    ends = sentence_ends(text)
    begin = max([x for x in ends if x <= s], default=0)
    finish = min([x for x in ends if x >= e], default=len(text))
    figs = [m for m in re.finditer(r"\([^()]{0,120}\)", text[begin:finish])
            if CONTRACT_NO_RE.search(m.group()) and amounts(m.group())]
    if len(figs) < 2:
        return None
    seg = max(text.rfind(";", begin, open_) + 1, begin)
    while text[seg:seg + 1].isspace():
        seg += 1
    if text[seg:seg + 4] == "and ":
        seg += 4
    return {"phrase": text[seg:close + 1], "end": close + 1, "listed": len(figs),
            "listed_total": sum(amounts(m.group())[0][0] for m in figs)}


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
    ends = sentence_ends(text)
    begin = max([x for x in ends if x <= s], default=0)
    finish = min([x for x in ends if x >= e], default=len(text))
    own = _own_figure(text, s, e)
    if own:
        return {"amount": v, "amount_text": amt, "phrase": own["phrase"], "end": own["end"],
                "kind": "announced value of this company's contract", "listed": own["listed"],
                "listed_total": own["listed_total"]}
    kind = _kind(phrase, amt, context, text[begin:finish], text[begin:s])
    return {"amount": v, "amount_text": amt, "phrase": phrase, "end": right, "kind": kind}


def purpose(text: str, after: int, max_words: int = 12) -> str | None:
    """'for <what>' right after the headline phrase and in the same sentence, quoted from the text, or None.
    It runs to a semicolon or 'at', 'in', 'with', 'under' or 'through' (not counting what is inside parentheses),
    else to the sentence end. Parentheticals (contract numbers) become ' … ', as in the phrase; past max_words it is
    cut and ends with ' …'."""
    stop = min([x for x in sentence_ends(text) if x > after], default=len(text))
    m = re.compile(r"\sfor\s").search(text, after, min(after + 220, stop))
    if not m:
        return None
    rest = text[m.end():stop].rstrip().rstrip(".")
    masked = PAREN_RE.sub(lambda p: " " * len(p.group()), rest)  # same positions, parentheticals blanked
    end = re.search(r";|\(|\s(?:at|in|with|under|through)\s", masked)
    seg = rest[:end.start()] if end else rest
    words = PAREN_RE.sub(" … ", seg).split()
    words, cut = _trim_words(words, max_words)
    while words:
        w = words[-1].rstrip(",")
        if not w or w == "…" or w.lower() in _FUNCTION:
            words.pop()
        else:
            words[-1] = w
            break
    return " ".join(words) + (" …" if cut else "") if words else None


# When there's no 'for ...' after the figure, what the award buys is often said another way: "contract to mature
# ... technology" right after the figure, or a next sentence "This contract provides stevedoring ...", "This order
# is for ...", "This modification exercises an option for ...". Quoted the same way as purpose(), from its first word.
_TO_RE = re.compile(r"\sto\s+(?!(?:a|an|the|be|date|each|include|exceed|any|all|its|their|this|that|previously|exercise|"
                    r"[A-Z0-9$(])\b)(?=[a-z])")
_THIS_RE = re.compile(r"(?:This|The)\s+(?:(?:contract )?(?:modification|action)|contract|order|task order|delivery order"
                      r"|award|effort|agreement)\s+(?:(?:is|was) for|provides(?: for)?|will provide(?: for)?"
                      r"|(?:is|was) to|exercises (?:an )?options? (?:for|to)|adds scope (?:for|to)|procures|supports)\s")
_THIS2_RE = re.compile(r"(?:The purpose of this (?:contract|order|award|effort) is|Work to be performed (?:includes|is)"
                       r"|Under this (?:new )?(?:award|contract|order), the (?:performer|contractor) "
                       r"(?:will|is required to)|This task order contract provides(?: for)?)\s")
# "... contract for the Gore Place Repair project. The amount of this action is $19,642,700" (Army Corps style)
_AMOUNT_SENTENCE_RE = re.compile(r"(?:The )?(?:amount|value) of this (?:action|award|order|modification) is\s", re.I)
# A period before a capitalized word ends the clause even after a one-letter word ("Section V. Bids were ...").
_CLAUSE_END_RE = re.compile(r"\.\s+(?=[A-Z][a-z])")


def _clause(text: str, start: int, stop: int, max_words: int) -> str | None:
    """text[start:stop] cut like purpose(): to a semicolon, a parenthesis or 'at|in|with|under|through', at most
    max_words words (then ' …'), never ending on a function word."""
    rest = text[start:stop].rstrip().rstrip(".")
    for m in _CLAUSE_END_RE.finditer(rest):
        w = re.search(r"([A-Za-z.]+)$", rest[:m.start()])
        if not (w and w.group(1).lower().strip(".") in ABBREV):
            rest = rest[:m.start()]
            break
    if "$" in rest:   # a clause naming another dollar figure is about the money, not what is bought
        return None
    masked = PAREN_RE.sub(lambda p: " " * len(p.group()), rest)
    end = re.search(r";|\(|\s(?:at|in|with|under|through)\s", masked)
    seg = rest[:end.start()] if end else rest
    words = PAREN_RE.sub(" … ", seg).split()
    words, cut = _trim_words(words, max_words)
    while words:
        w = words[-1].rstrip(",")
        if not w or w == "…" or w.lower() in _FUNCTION:
            words.pop()
        else:
            words[-1] = w
            break
    return " ".join(words) + (" …" if cut else "") if words else None


def purpose_clause(text: str, after: int, max_words: int = 12) -> tuple[str, str] | None:
    """(form, quoted words) for what the award buys: ('for', words after 'for') from purpose(); else ('to', 'to
    mature ...') when the figure's phrase is followed by 'to <verb>' in the same sentence; else ('this', 'This
    contract provides ...') when the next sentence starts that way; else, when the figure's sentence is only "The
    amount of this action is $...", ('for', ...) from 'awarded ... for ...' in the sentence before. None when none of
    these is there."""
    p = purpose(text, after, max_words)
    if p and len(p.replace("…", " ").split()) >= 2:
        return "for", p
    other = _other_clause(text, after, max_words)
    return other or (("for", p) if p else None)


def _other_clause(text: str, after: int, max_words: int) -> tuple[str, str] | None:
    ends = sentence_ends(text)
    stop = min([x for x in ends if x > after], default=len(text))
    begin = max([x for x in ends if x < after], default=0)
    if _AMOUNT_SENTENCE_RE.match(text[begin:].lstrip()) and begin > 0:
        prev = max([x for x in ends if x < begin], default=0)
        aw = re.compile(r"\bawarded\b").search(text, prev, begin)
        f = aw and re.compile(r"\sfor\s").search(text, aw.end(), begin)
        if f:
            c = _clause(text, f.end(), begin, max_words)
            if c and len(c.split()) >= 2:
                return "for", c
        to = aw and _TO_RE.search(text, aw.end(), begin)
        if to:
            c = _clause(text, to.start() + 1, begin, max_words + 1)
            if c and len(c.split()) >= 3:
                return "to", c
    m = _TO_RE.match(text, after) if text[after:after + 1] == " " else None
    if m:
        c = _clause(text, after + 1, stop, max_words + 1)
        if c and len(c.split()) >= 3:
            return "to", c
    nxt = text[stop:].lstrip()
    m = _THIS_RE.match(nxt) or _THIS2_RE.match(nxt)
    if m and stop < len(text):
        s = len(text) - len(nxt)
        end2 = min([x for x in sentence_ends(text) if x > s], default=len(text))
        c = _clause(text, s, end2, max_words + 3)
        if c and len(c.split()) > len(m.group().split()):
            return "this", c
    return None


TRAIL = 8   # a cut this many words or fewer before the clause or sentence end runs on to it instead


def _trim_words(words: list[str], max_words: int) -> tuple[list[str], bool]:
    """(words, cut) for a quoted clause of at most max_words words (" … " for a parenthetical doesn't count). When
    the clause ends within TRAIL more words it is kept whole; otherwise it is cut and, if a comma falls in the back
    half of what is kept, cut after that comma, so it never stops inside a list item ("concept formulation | and
    development")."""
    count = sum(w != "…" for w in words)
    if count <= max_words + TRAIL:
        return words, False
    kept, n = [], 0
    for w in words:
        n += w != "…"
        if n > max_words:
            break
        kept.append(w)
    for j in range(len(kept) - 1, len(kept) // 2, -1):
        if kept[j - 1].endswith((",", ";")):
            kept = kept[:j]
            break
    return kept, True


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
    lo, hi = cut_bounds(words, lo, lo + max_words)
    kept = " ".join(words[lo:hi])
    return ("… " if lo > 0 else "") + (kept.rstrip(",;:") + " …" if hi < len(words) else kept)


# A statutory or regulatory citation is never split by a cut: "under the authority of 10 U.S. …" (Nov 20, 2026, Crowley
# Government Services) lost the section. "10 U.S. Code 3204(a)(1)", "10 U.S.C. § 2304(c)(1)", "Federal Acquisition
# Regulation 6.302-1(a)(2)(iii)", "FAR 52.217-8", "48 CFR 6.302-1", "Public Law 117-58", "section 3204(c)(1)".
_SUB = r"(?: ?\([A-Za-z0-9]{1,4}\))*"        # "(c)(1)", also written "3204 (c)(1)"
CITATION_RE = re.compile(
    r"\b\d+\s+U\.\s?S\.\s?(?:C\.|Code)\s*(?:§+\s*)?\d[\w.\-]*?" + _SUB + r"(?![\w(])"
    r"|\b(?:(?:Revolutionary )?Federal Acquisition Regulation(?: Overhaul)?|FAR|DFARS|Defense Federal Acquisition "
    r"Regulation Supplement)(?:\s+\((?:FAR|DFARS)\))?\s+(?:(?:Part|Subpart|Section|clause)\s+)?\d+(?:\.\d+)*(?:-\d+)?" + _SUB +
    r"|\b\d+\s+C\.?F\.?R\.?\s+(?:[Pp]art\s+)?\d+(?:\.\d+)*(?:-\d+)?" + _SUB +
    r"|\b(?:Public Law|Pub\. L\.|P\.L\.)\s+\d+-\d+"
    r"|(?:\b[Ss]ection|§+)\s*\d+[A-Za-z]?(?:\.\d+)*(?:-\d+)?" + _SUB)
CITATION_EXTEND = 6     # a cut inside a citation runs on to its end when that adds at most this many words
CITATION_TRAIL = 3      # a cut this many words or fewer after a citation's end moves back to the citation's end
SENTENCE_TRAIL = 8      # a cut this many words or fewer before the sentence's end runs on to the end instead
# A cut never ends on a word that needs the next one ("No.", "U.S.") or on a function word ("of", "under").
_DANGLING = {"no.", "nos.", "u.s.", "sec.", "§", "§§", "pub.", "p.l."}
_FUNCTION = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "under", "with",
             "pursuant", "per", "via", "within", "into", "onto", "through", "throughout", "during", "between", "among",
             "against", "toward", "towards", "across", "over", "upon", "without", "including", "following",
             "supporting", "regarding", "concerning", "involving", "such", "than", "that", "which", "who", "is", "are",
             "was", "were", "be", "been", "will"}


def cut_bounds(words: list[str], lo: int, hi: int) -> tuple[int, int]:
    """The words[lo:hi] window, its end moved to a natural stop: to the sentence's end when that is at most
    SENTENCE_TRAIL words on; else off any citation it would split (on to the citation's end, up to CITATION_EXTEND
    more words, or before it), back to a citation that ends 1-3 words before the cut, or back to the last comma,
    semicolon or citation end in the window's back half. The start moves back to a citation's start. Then the end
    drops a dangling abbreviation or function word. The result is still one run of the sentence's own words."""
    hi = min(hi, len(words))
    if 0 < len(words) - hi <= SENTENCE_TRAIL:   # the sentence ends within a few words: run on to its end
        hi = len(words)
    starts, pos = [], 0
    for w in words:
        starts.append(pos)
        pos += len(w) + 1
    seg = " ".join(words)
    word_at = lambda c: max(i for i, st in enumerate(starts) if st <= c)  # noqa: E731
    for m in CITATION_RE.finditer(seg):
        a, b = word_at(m.start()), word_at(m.end() - 1)          # first and last word the citation touches
        if hi < len(words) and a < hi <= b:
            hi = b + 1 if b + 1 - hi <= CITATION_EXTEND else a
        if lo > 0 and a < lo <= b:
            lo = a
    if hi < len(words):  # a cut 1-3 words past a citation ends at the citation: "3204(a) (4), International …"
        for m in CITATION_RE.finditer(seg):
            b = word_at(m.end() - 1)
            if lo <= b and 1 <= hi - (b + 1) <= CITATION_TRAIL:
                hi = b + 1
    if hi < len(words):  # otherwise back to the last clause break (a comma, semicolon or citation end) in the back half
        cit_ends = {word_at(m.end() - 1) for m in CITATION_RE.finditer(seg)}
        for j in range(hi, lo + max(3, (hi - lo) // 2), -1):
            if words[j - 1].endswith((",", ";", ":")) or (j - 1) in cit_ends:
                hi = j
                break
    if hi < len(words):
        while hi > lo + 1 and (words[hi - 1].lower().rstrip(",;:") in _FUNCTION
                               or words[hi - 1].lower().rstrip(",;:") in _DANGLING):
            hi -= 1
    return lo, hi


_SPACED_SUB = re.compile(r"(\d[\w.\-]* ?(?:\([A-Za-z0-9]{1,4}\))+)\s+(?=\([A-Za-z0-9]{1,4}\))")


def tidy_citation(s: str) -> str:
    """A space war.gov typed between a citation's subsections removed: "3204(a) (4)" -> "3204(a)(4)". Used for
    display and, the same way, on both sides of the word-for-word quote check."""
    prev = None
    while prev != s:
        prev, s = s, _SPACED_SUB.sub(r"\1", s)
    return s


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
