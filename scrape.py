#!/usr/bin/env python3
"""
Scrape DoD daily contract-award announcements from war.gov and publish them
to HuggingFace as they accumulate, one shard per SHARD_SIZE rows.

war.gov sits behind an Akamai edge that 403s plain HTTP clients -- including
curl sending full browser headers -- but passes real, non-headless browser
traffic. So this drives an actual (visible) Chrome window via Playwright
rather than requests/curl.

Each daily article (e.g. "Contracts for July 7, 2026") is a series of <p>
tags under div.body: some are bare agency headers ("AIR FORCE", "ARMY", ...),
the rest are individual contract-award announcements. This scrapes at that
per-award granularity: one row per award paragraph, tagged with its agency,
the article's date and URL, and its position in the article.

    python3 scrape.py                     # crawl from most recent, back 2 years
    python3 scrape.py --days-back 90      # smaller window
    python3 scrape.py --dry-run           # scrape + shard locally, skip HF upload
    python3 scrape.py --max-articles 50   # smoke test
"""

import argparse
import json
import random
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

from config import REPO_ID
from hf_read import download_files, read_parquet_files
from dedupe import is_repost, row_key
from fields import extract_company_place
from health import RunStats, problems
from hf_retry import hf_retry

load_dotenv()
import os

BASE = "https://www.war.gov"
LIST_URL = f"{BASE}/News/Contracts/"
# Shards are read over HTTP, two round trips per file, so many small files make
# the dataset slow to open (87 files of 500 rows took ~37 s in the browser
# explorer). 20,000 rows is ~8 MB per file today, so the whole archive is three
# files. At a few thousand rows a year, the next new file is years away.
# The newest shard is re-uploaded on each run that adds rows, so it is
# kept to a size that is cheap to re-send. scripts/compact_shards.py converts
# an existing dataset with smaller shards to this size.
SHARD_SIZE = 20_000

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
SEEN_PATH = DATA_DIR / "seen_articles.json"
# Articles this run listed inside its window but could not download, written every run and uploaded to the dataset
# repo beside data/ (STATE_IN_REPO). The weekly email (digest/run.py) reads it: an article that keeps failing would
# otherwise just age out of the --days-back window, leaving a day missing with nothing red anywhere.
FAILED_PATH = DATA_DIR / "failed_articles.json"
STATE_IN_REPO = "state/failed_articles.json"

COLUMNS = ["date", "agency", "text", "link", "article_title", "row_index", "scraped_at"]

MONTH_RE = re.compile(r"contracts-for-([a-z]+)-(\d{1,2})-(\d{4})", re.I)
ARTICLE_ID_RE = re.compile(r"/Article/(\d+)/")

# Legend paragraphs at the end of an article ("*Small business **Mandatory
# source"), not real awards: one or more `*`-prefixed labels and nothing else.
FOOTNOTE_RE = re.compile(r"^\s*(\*+\s*[A-Za-z0-9][A-Za-z0-9 ,.()\-]*\s*)+$")


def is_footnote(text):
    return bool(FOOTNOTE_RE.match(text))


# A minority of paragraphs across the archive carry the agency name as plain
# centered text with no bold/italic markup at all ("<p style="text-align:
# center;">DEFENSE LOGISTICS AGENCY</p>"), so there's no DOM signal to catch
# them by. Instead, treat any short, digit-free, dollar-free paragraph whose
# text matches a name we already know is an agency as a header too. Seeded
# with the standard branches/agencies so a fresh run doesn't depend on
# stumbling on a properly-formatted instance first; grows as bold-formatted
# headers are found during the scrape.
KNOWN_AGENCIES_PATH = DATA_DIR / "known_agencies.json"
SEED_AGENCIES = {
    "ARMY", "NAVY", "AIR FORCE", "MARINE CORPS", "SPACE FORCE", "COAST GUARD",
    "DEFENSE LOGISTICS AGENCY", "MISSILE DEFENSE AGENCY", "DEFENSE HEALTH AGENCY",
    "U.S. SPECIAL OPERATIONS COMMAND", "U.S. TRANSPORTATION COMMAND",
    "UNITED STATES TRANSPORTATION COMMAND", "WASHINGTON HEADQUARTERS SERVICES",
    "DEFENSE ADVANCED RESEARCH PROJECTS AGENCY", "DEFENSE FINANCE AND ACCOUNTING SERVICE",
    "DEFENSE COUNTERINTELLIGENCE AND SECURITY AGENCY", "DEFENSE INFORMATION SYSTEMS AGENCY",
    "DEFENSE THREAT REDUCTION AGENCY", "DEFENSE MICROELECTRONICS ACTIVITY",
    "CHIEF DIGITAL AND ARTIFICIAL INTELLIGENCE OFFICE", "DEFENSE HUMAN RESOURCES ACTIVITY",
    "DEPARTMENT OF WAR EDUCATION ACTIVITY", "DEPARTMENT OF DEFENSE EDUCATION ACTIVITY",
    "DEFENSE CONTRACT MANAGEMENT AGENCY", "NATIONAL GEOSPATIAL-INTELLIGENCE AGENCY",
    "NATIONAL SECURITY AGENCY", "DEFENSE COMMISSARY AGENCY",
    "DEFENSE POW/MIA ACCOUNTING AGENCY", "UNIFORMED SERVICES UNIVERSITY",
}


def load_known_agencies():
    if KNOWN_AGENCIES_PATH.exists():
        return set(json.loads(KNOWN_AGENCIES_PATH.read_text())) | SEED_AGENCIES
    return set(SEED_AGENCIES)


def save_known_agencies(agencies):
    DATA_DIR.mkdir(exist_ok=True)
    KNOWN_AGENCIES_PATH.write_text(json.dumps(sorted(agencies)))


def looks_like_bare_header(text):
    return bool(text) and len(text) <= 70 and "$" not in text and not re.search(r"\d", text)


def polite_sleep(base=1.1, jitter=0.9):
    time.sleep(base + random.random() * jitter)


def parse_date_from_url(url):
    m = MONTH_RE.search(url)
    if not m:
        return None
    month, day, year = m.groups()
    # war.gov slugs use full names ("july"), standard abbreviations ("jul"),
    # and non-standard ones strptime doesn't know ("sept") -- try the raw
    # token against %B/%b, then its first three letters against %b.
    for cand in (month, month[:3]):
        for fmt in ("%B", "%b"):
            try:
                return datetime.strptime(f"{cand} {day} {year}", f"{fmt} %d %Y").date()
            except ValueError:
                continue
    return None


def _hf_shard_files():
    from huggingface_hub import HfApi

    from huggingface_hub.errors import RepositoryNotFoundError

    api = HfApi(token=os.environ.get("HF_TOKEN"))
    try:
        return sorted(
            f for f in api.list_repo_files(REPO_ID, repo_type="dataset")
            if f.startswith("data/shard-")
        )
    except RepositoryNotFoundError:
        # HF answers 401 (missing/bad token) with RepositoryNotFoundError too.
        # Only call it a first run if we hold a token that whoami accepts;
        # otherwise raise rather than return [] (see below).
        if not os.environ.get("HF_TOKEN"):
            raise
        api.whoami()  # raises HfHubHTTPError on an invalid/expired token
        # First run: the repo is created later by ensure_repo_and_card().
        # Any other error (429, 5xx, network) must propagate: returning []
        # makes load_resume_state() start at shard 0 and push_shard() would
        # then overwrite data/shard-00000.parquet on the Hub.
        return []


def load_seen():
    seen = set()
    if SEEN_PATH.exists():
        seen |= set(json.loads(SEEN_PATH.read_text()))
    # Belt-and-suspenders: derive "already pushed" links directly from local
    # shard files too, in case a prior run died before its last save_seen().
    for f in DATA_DIR.glob("shard-*.parquet"):
        try:
            seen |= set(pd.read_parquet(f, columns=["link"])["link"].unique())
        except Exception:
            pass
    # A fresh checkout (CI: data/ isn't committed) has no local state at all
    # -- fall back to the published dataset itself so a cron run there
    # doesn't treat everything as new and push duplicate shards.
    if not seen:
        # One snapshot_download for every shard, then read from disk. No try/except: a shard we failed to
        # read would leave its links out of `seen` and the articles would be re-scraped and duplicated
        # (read_parquet_files raises for a shard that did not come down).
        shards = _hf_shard_files()
        for df in read_parquet_files(REPO_ID, shards, columns=["link"]):
            seen |= set(df["link"].unique())
    return seen


def save_seen(seen):
    DATA_DIR.mkdir(exist_ok=True)
    SEEN_PATH.write_text(json.dumps(sorted(seen)))


def load_resume_state():
    """(shard_num, buffer) to start from -- continuing the last shard if it's
    still under SHARD_SIZE rather than minting a near-empty file for it, so a
    low-volume day doesn't fragment the dataset into hundreds of tiny shards.
    Checks local shard files first (the normal case on a machine that already
    has data/), then falls back to the published dataset (CI's fresh checkout)."""
    local = sorted(DATA_DIR.glob("shard-*.parquet"))
    if local:
        last_num = int(local[-1].stem.split("-")[1])
        df = pd.read_parquet(local[-1])
    else:
        hf_shards = _hf_shard_files()
        if not hf_shards:
            return 0, []
        last_num = int(Path(hf_shards[-1]).stem.split("-")[1])
        df, = read_parquet_files(REPO_ID, [hf_shards[-1]])
    if len(df) < SHARD_SIZE:
        return last_num, df[COLUMNS].to_dict("records")
    return last_num + 1, []


# war.gov re-posts an existing day under a new URL within a day or two (see
# dedupe.py). A row counts as "recently published" if its article date is
# within RECENT_DAYS of the newest article date we hold. The window is by
# article date, not by shard, so it does not change with SHARD_SIZE.
RECENT_DAYS = 45
# The newest shard can be nearly empty right after a rollover, so also read
# this many shards before it. At current volumes one earlier shard already
# covers far more than RECENT_DAYS; the second is a margin.
RECENT_PRIOR_SHARDS = 2


def recent_row_keys(dated_texts, days=RECENT_DAYS):
    """row_keys of rows whose article date is within `days` of the newest
    article date among `dated_texts` ((date_iso_or_None, text) pairs). Rows
    with no date are kept, so a parse gap can't shrink the window."""
    pairs = list(dated_texts)
    dates = [d for d, _ in pairs if d]
    if not dates:
        return {row_key(t) for _, t in pairs}
    newest = date.fromisoformat(max(dates))
    cutoff = (newest - timedelta(days=days)).isoformat()
    return {row_key(t) for d, t in pairs if not d or d >= cutoff}


def load_recent_keys(buffer, shard_num):
    """row_keys of recently published rows, to catch war.gov re-posting an
    existing article under a new URL (see dedupe.py). `buffer` is the
    in-progress shard; the rest comes from the shards just before it."""
    pairs = [(r["date"], r["text"]) for r in buffer]
    names = [f"shard-{n:05d}.parquet" for n in range(max(0, shard_num - RECENT_PRIOR_SHARDS), shard_num)]
    # Shards not on disk come down together, in one call; a failure there skips them, as a failed read did.
    try:
        remote = download_files(REPO_ID, [f"data/{n}" for n in names if not (DATA_DIR / n).exists()])
    except Exception:
        remote = {}
    for name in names:
        local = DATA_DIR / name
        try:
            df = pd.read_parquet(local if local.exists() else remote[f"data/{name}"], columns=["date", "text"])
        except Exception:
            continue
        pairs += list(zip(df["date"].where(df["date"].notna(), None), df["text"]))
    return recent_row_keys(pairs)


def get_listing(page, page_num):
    url = LIST_URL if page_num == 1 else f"{LIST_URL}?Page={page_num}"
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    links = page.eval_on_selector_all(
        "main a[href*='/News/Contracts/Contract/Article/']",
        "els => els.map(e => ({href: e.href, text: e.textContent.trim()}))",
    )
    out, seen_href = [], set()
    for l in links:
        if l["href"] not in seen_href:
            seen_href.add(l["href"])
            out.append(l)
    return out


class ArticleUnavailable(Exception):
    """war.gov's own CMS module errored rendering this article (seen in the
    wild: 'ArticleCS - Article View is currently unavailable'). Distinct from
    a genuinely-empty article so callers can retry instead of treating an
    empty row list as done."""


# Runs in the article page; returns div.body's blocks as
# [{text, lines, isHeader, isNote}]. tests/ run it on saved HTML too.
PARAS_JS = """() => {
    // Paragraph markup drifts across the archive: modern articles
    // wrap every award in its own <p>; some 2019-era articles wrap
    // each award in a <div> instead, or wrap only the headers in a
    // <div> and leave the award text as bare text nodes separated
    // by <br> with no wrapping element at all; some 2017-era
    // articles (raw Word-paste HTML, complete with MSO conditional
    // comments and <style> blocks) wrap the ENTIRE article body in
    // one extra <div>, itself containing normal <p> tags. A single
    // fixed selector can't cover all of that, so this walks
    // div.body's child nodes and reconstructs blocks by splitting
    // on <br>, on <p> boundaries (always a leaf block), and on
    // <div> boundaries -- but a <div> is only treated as a leaf
    // block if it has no nested <p>/<div> of its own; if it does,
    // it's a transparent wrapper and gets walked the same way as
    // div.body itself. <style>/<script> content and comments are
    // skipped outright so raw CSS/JS source never leaks in as text.
    const body = document.querySelector('div.body');
    if (!body) return [];

    // A <br> inside a block is kept as MARK so the Python side can
    // see where the page broke a line (some <p>s hold several award
    // paragraphs separated only by <br>s). `text` is the block with
    // each MARK read as a space, exactly as before; `lines` is the
    // block cut at its MARKs.
    const MARK = '\\uE000';
    function plain(s) { return s.split(MARK).join(' ').replace(/\\s+/g, ' ').trim(); }
    function lines(s) { return s.split(MARK).map(x => x.replace(/\\s+/g, ' ').trim()).filter(x => x); }

    function collectInline(node) {
        // Recursively flattens an element's text plus whatever of
        // it is nested under strong/b (bold) or em/i (italic).
        let text = '', bold = '', em = '';
        for (const child of node.childNodes) {
            if (child.nodeType === Node.TEXT_NODE) {
                text += child.textContent;
            } else if (child.nodeType !== 1) {
                continue; // comments, etc.
            } else if (child.tagName === 'STYLE' || child.tagName === 'SCRIPT') {
                continue;
            } else if (child.tagName === 'BR') {
                text += MARK;
            } else {
                const sub = collectInline(child);
                text += sub.text;
                bold += (child.tagName === 'STRONG' || child.tagName === 'B') ? sub.text : sub.bold;
                em += (child.tagName === 'EM' || child.tagName === 'I') ? sub.text : sub.em;
            }
        }
        return {text, bold, em};
    }

    function asBlock(node) {
        const r = collectInline(node);
        const text = plain(r.text);
        if (!text) return null;
        return {
            text,
            lines: lines(r.text),
            boldText: plain(r.bold),
            emText: plain(r.em),
        };
    }

    const blocks = [];

    function walk(container) {
        let bufText = '', bufBold = '', bufEm = '';
        function pushBuf() {
            const t = plain(bufText);
            if (t) blocks.push({
                text: t,
                lines: lines(bufText),
                boldText: plain(bufBold),
                emText: plain(bufEm),
            });
            bufText = ''; bufBold = ''; bufEm = '';
        }

        for (const node of container.childNodes) {
            if (node.nodeType === Node.TEXT_NODE) {
                bufText += node.textContent;
            } else if (node.nodeType !== 1) {
                continue; // comments, etc.
            } else if (node.tagName === 'STYLE' || node.tagName === 'SCRIPT') {
                continue;
            } else if (node.tagName === 'BR') {
                pushBuf();
            } else if (node.tagName === 'P') {
                pushBuf();
                const b = asBlock(node);
                if (b) blocks.push(b);
            } else if (node.tagName === 'DIV') {
                pushBuf();
                if (node.querySelector('p, div')) {
                    walk(node); // transparent wrapper
                } else {
                    const b = asBlock(node);
                    if (b) blocks.push(b);
                }
            } else {
                const r = collectInline(node);
                bufText += r.text;
                bufBold += (node.tagName === 'STRONG' || node.tagName === 'B') ? r.text : r.bold;
                bufEm += (node.tagName === 'EM' || node.tagName === 'I') ? r.text : r.em;
            }
        }
        pushBuf();
    }

    walk(body);

    return blocks.map(b => ({
        text: b.text,
        lines: b.lines,
        isHeader: b.boldText.length > 0 && b.boldText === b.text,
        isNote: b.emText.length > 0 && b.emText === b.text,
    }));
}"""


def scrape_article(page, url, title, known_agencies):
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    body_text = page.evaluate("() => document.body.innerText")
    if "currently unavailable" in body_text or "an error has occurred" in body_text.lower():
        raise ArticleUnavailable(url)
    paras = page.evaluate(PARAS_JS)
    if not paras:
        # Nothing under div.body at all -- almost certainly a fetch that
        # raced the page still rendering, not a genuinely contentless
        # article (every real article has at least one paragraph). Treat
        # as a failure so the caller retries it instead of silently
        # recording 0 rows and marking it done forever.
        raise RuntimeError(f"no paragraphs found in div.body for {url}")
    return rows_from_paras(paras, url, title, known_agencies)


def rows_from_paras(paras, url, title, known_agencies):
    """Dataset rows from an article's blocks (PARAS_JS output)."""
    art_date = parse_date_from_url(url)
    rows = []
    agency = None
    idx = 0
    now = datetime.now(timezone.utc).isoformat()
    for p in paras:
        text = p["text"]
        if p["isHeader"]:
            agency = text
            known_agencies.add(text.strip().upper())
            continue
        if looks_like_bare_header(text) and text.strip().upper() in known_agencies:
            agency = text
            continue
        if not text or p["isNote"] or is_footnote(text):
            continue
        for kind, unit in block_units(p.get("lines") or [text], known_agencies):
            if kind == "header":
                agency = unit
                continue
            if kind == "footnote":
                continue
            rows.append(
                {
                    "date": art_date.isoformat() if art_date else None,
                    "agency": agency,
                    "text": unit,
                    "link": url,
                    "article_title": title,
                    "row_index": idx,
                    "scraped_at": now,
                }
            )
            idx += 1
    return rows


# Some <p>s hold several award paragraphs separated only by <br>s (the
# Sept. 30, 2026 Air Force section is one <p> with 19 awards in it), and
# occasionally an agency header or the "*Small business" legend too. Before
# 2026-11 the scraper read each such <p> as one row. block_units() cuts a
# block at its <br>s (PARAS_JS's `lines`) and decides what each line is:
#   header   -- a short known agency name ("ARMY"): changes the agency
#   footnote -- a "*Small business" legend line: dropped, as everywhere else
#   text     -- an award paragraph, or the continuation of the one before it
# A line continues the previous paragraph unless that paragraph ends a
# sentence AND the line itself opens an award: a CORRECTION/UPDATE/NOTE tag,
# or an award verb ("awarded", "will share", ...) together with a "Company,
# City, State" opening or a dollar figure. A line whose first sentence is
# "... is the contracting activity" never opens one.
# So "Awarded Sept. 15, 2017" or "The information contained in the
# announcement is unclassified." on their own line stay with their award.
_TAG_OPEN_RE = re.compile(r"^\W*(correction|corection|correcton|update|udpate|note|modification)\s*:", re.I)
_AMOUNT_RE = re.compile(r"\$\s?\d")
_AWARD_VERB_RE = re.compile(r"\b(awarded|compete|share|added as an? awardee|been added to)\b", re.I)
_CONTRACTING_RE = re.compile(r"^[^.]{0,250}\bis the contracting (activity|authority|office)\b", re.I)
# Not ";" or ":": a list of awardees, one per line, ends each line with ";".
_SENTENCE_END_RE = re.compile(r"[.)\]\"\u201d'\u2019]\s*$")


def opens_award(line):
    if _TAG_OPEN_RE.match(line):
        return True
    # "Naval Facilities Engineering Systems Command Southeast, Jacksonville,
    # Florida, is the contracting activity." on its own line looks like a
    # "Company, City, State" opening but ends the award before it.
    if _CONTRACTING_RE.match(line):
        return False
    if not _AWARD_VERB_RE.search(line):
        return False
    return bool(extract_company_place(line)[0] or _AMOUNT_RE.search(line))


def is_legend_line(line):
    """The legend at the end of an article, as one line of a block: "*Small
    business", but also "* *Women-owned small business" or "***Small Business
    Administration Certified 8(a) ..." that FOOTNOTE_RE doesn't take."""
    return is_footnote(line) or bool(len(line) < 250 and _LEGEND_RE.match(line))


_LEGEND_RE = re.compile(r"^\s*\*[*\s]*[^$]*\b(business|businesses|source|contractor)\b[^$.]*$", re.I)


def block_units(lines, known_agencies):
    """[(kind, text)] for one block's <br>-separated lines; see above. A
    block with no <br> comes back as one "text" unit, unchanged."""
    if len(lines) <= 1:
        return [("text", lines[0])] if lines else []
    units = []
    for line in lines:
        if looks_like_bare_header(line) and line.strip().upper() in known_agencies:
            units.append(["header", line])
        elif is_legend_line(line):
            units.append(["footnote", line])
        elif (units and units[-1][0] == "text"
              and not (_SENTENCE_END_RE.search(units[-1][1]) and opens_award(line))):
            units[-1][1] += " " + line
        else:
            units.append(["text", line])
    return [tuple(u) for u in units]


def push_shard(rows, shard_num, dry_run):
    DATA_DIR.mkdir(exist_ok=True)
    df = pd.DataFrame(rows, columns=COLUMNS)
    shard_path = DATA_DIR / f"shard-{shard_num:05d}.parquet"
    df.to_parquet(shard_path, index=False)
    print(f"[shard {shard_num:05d}] wrote {len(df)} rows -> {shard_path}", file=sys.stderr)
    if dry_run:
        return
    from huggingface_hub import HfApi

    api = HfApi(token=os.environ.get("HF_TOKEN"))
    hf_retry(
        api.upload_file,
        path_or_fileobj=str(shard_path),
        path_in_repo=f"data/shard-{shard_num:05d}.parquet",
        repo_id=REPO_ID,
        repo_type="dataset",
    )
    print(f"[shard {shard_num:05d}] pushed to {REPO_ID}", file=sys.stderr)


def failed_record(failed, cutoff, listing_complete, now=None):
    """What this run could not download: {checked_at, window_start, listing_complete, failed: [{date, url, kind,
    error}]}. window_start is the oldest article date the run looked at; listing_complete is False when a listing
    page gave up, so articles past it were never checked. The list is what is STILL unresolved: articles that were
    downloaded on an earlier run are in `seen` and never retried, so they never appear here."""
    now = now or datetime.now(timezone.utc)
    return {
        "checked_at": now.isoformat(timespec="seconds"),
        "window_start": cutoff.isoformat(),
        "listing_complete": listing_complete,
        "failed": failed,
    }


def save_failed(record, dry_run):
    """Write the record locally and (unless dry_run) to the dataset repo at STATE_IN_REPO."""
    DATA_DIR.mkdir(exist_ok=True)
    FAILED_PATH.write_text(json.dumps(record, indent=1))
    if dry_run:
        return
    from huggingface_hub import HfApi

    api = HfApi(token=os.environ.get("HF_TOKEN"))
    hf_retry(
        api.upload_file,
        path_or_fileobj=str(FAILED_PATH),
        path_in_repo=STATE_IN_REPO,
        repo_id=REPO_ID,
        repo_type="dataset",
    )


def ensure_repo_and_card(dry_run):
    if dry_run:
        return
    from huggingface_hub import HfApi

    api = HfApi(token=os.environ.get("HF_TOKEN"))
    api.create_repo(repo_id=REPO_ID, repo_type="dataset", exist_ok=True)
    card = CARD_TEMPLATE.format(updated=date.today().isoformat())
    hf_retry(
        api.upload_file,
        path_or_fileobj=card.encode(),
        path_in_repo="README.md",
        repo_id=REPO_ID,
        repo_type="dataset",
    )


CARD_TEMPLATE = """---
license: other
license_name: us-govt-public-domain
language:
  - en
tags:
  - government
  - defense
  - procurement
  - contracts
pretty_name: DoD Daily Contract Announcements
size_categories:
  - 10K<n<100K
configs:
  - config_name: default
    data_files: data/*.parquet
---

# DoD daily contract announcements

Scraped from [war.gov/News/Contracts](https://www.war.gov/News/Contracts/),
one row per contract award (not per day).

| column | |
|---|---|
| `date` | announcement date (ISO 8601), from the article URL |
| `agency` | branch/agency header the award was listed under (`ARMY`, `NAVY`, `AIR FORCE`, `DEFENSE LOGISTICS AGENCY`, ...), as published -- typos and casing are the source's own, not normalized |
| `company` | best-effort extraction of the awardee's name from the start of `text` (~95% match rate; `None` when not confidently found) |
| `place` | best-effort "City, State" extraction paired with `company` (`None` under the same conditions) |
| `text` | full free-text paragraph for that award, as published |
| `link` | URL of the source article (one per day, not per award) |
| `article_title` | title of the source article, e.g. "Contracts for July 7, 2026" |
| `row_index` | position of this award within its article (0-based); see "Changes" below |
| `scraped_at` | UTC timestamp this row was scraped |

`company`/`place` are a derived convenience, not scraped fact: a regex
anchored on US state names splits each paragraph's opening "Company, City,
State, was awarded..." clause. They're `None` rather than a guess for
multi-awardee paragraphs whose first-listed company is foreign, a small
number of source-side formatting irregularities, and rows that are
themselves a garbled fragment rather than a real award opening. Dollar
amount, contract number, etc. are still only inside `text` as free text.

Covers the full archive, July 2014 through present -- a handful of
individual days (fewer than ten, out of ~3,000) are missing where war.gov's
own server errors on that article or has taken it down entirely.

## Changes

**2026-11-28: rows that held several awards were split.** Some war.gov
articles put several award paragraphs in one HTML paragraph, separated only
by line breaks (the Sept. 30, 2026 Air Force section is one such paragraph
with 19 awards). Until this date the scraper read each of those as a single
row, so the awards after the first were hidden inside it. Using war.gov's
own line breaks, 373 such rows became 1,289 rows, and `company`/`place`
were recomputed for every row. "*Small business" legend lines and agency
headers that sat inside such rows were taken out of the text, as they are
everywhere else; 4 rows that held only the legend were removed, and a header
now sets `agency` for the awards after it. No other text changed. In total
the dataset went from 43,740 to 44,652 rows. A few rows still hold more
than one award where war.gov's own page runs them together with no break.

Because rows were added, **`row_index` changed for rows that come after a
split row in the same article**: it is still the 0-based position within
the article, but a (`link`, `row_index`) pair from before this date can
point to a different award now. Use a Hub revision from before 2026-11-28
to reproduce older results. Details: `scripts/split_merged_rows.py` and
`scripts/split_merged_rows_map.json` in https://github.com/abigailhaddad/dod.

U.S. government works are in the public domain. Not an official Department of
War product.

Last updated: {updated}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days-back", type=int, default=730, help="how far back to scrape (default: 2 years)")
    ap.add_argument("--max-articles", type=int, default=None, help="stop after this many new articles (smoke testing)")
    ap.add_argument("--dry-run", action="store_true", help="scrape and shard locally, skip HF upload")
    args = ap.parse_args()

    cutoff = date.today() - timedelta(days=args.days_back)
    seen = load_seen()
    known_agencies = load_known_agencies()
    shard_num, buffer = load_resume_state()
    recent_keys = load_recent_keys(buffer, shard_num)
    new_count = 0
    stats = RunStats()
    failed = []   # [{date, url, kind, error}] for articles in the window that could not be downloaded

    ensure_repo_and_card(args.dry_run)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        page = browser.new_page()

        page_num = 1
        stop = False
        while not stop:
            for attempt in range(5):
                try:
                    arts = get_listing(page, page_num)
                    break
                except Exception as e:
                    print(f"[list] page {page_num} FAILED (attempt {attempt + 1}/5): {e}", file=sys.stderr)
                    time.sleep(10)
            else:
                print(f"[list] page {page_num}: giving up after 5 attempts, stopping", file=sys.stderr)
                stats.listing_gave_up = True
                break
            if not arts:
                # war.gov's listing runs back years, so an empty page before the cutoff date is a page that failed
                # to render or was blocked, not the end of the list: the articles past it were never checked.
                print(f"[list] page {page_num}: no items before reaching the cutoff {cutoff}, stopping", file=sys.stderr)
                if page_num > 1:
                    stats.listing_ended_early = True
                break
            if page_num == 1:
                stats.page1_count = len(arts)
                dates = [d for d in (parse_date_from_url(a["href"]) for a in arts) if d]
                stats.newest_listed = max(dates) if dates else None
            print(f"[list] page {page_num}: {len(arts)} articles", file=sys.stderr)

            for a in arts:
                d = parse_date_from_url(a["href"])
                if d and d < cutoff:
                    print(f"[list] hit cutoff date {cutoff} at {a['href']}", file=sys.stderr)
                    stop = True
                    break
                if a["href"] in seen:
                    continue

                polite_sleep()
                try:
                    rows = scrape_article(page, a["href"], a["text"], known_agencies)
                except ArticleUnavailable as e:
                    print(f"[article] FAILED {a['href']}: {e}", file=sys.stderr)
                    stats.unavailable += 1
                    failed.append({"date": d and d.isoformat(), "url": a["href"], "kind": "unavailable",
                                   "error": str(e)[:300]})
                    continue
                except Exception as e:
                    print(f"[article] FAILED {a['href']}: {e}", file=sys.stderr)
                    stats.parse_failures += 1
                    failed.append({"date": d and d.isoformat(), "url": a["href"], "kind": "error",
                                   "error": str(e)[:300]})
                    continue

                if is_repost(rows, recent_keys):
                    print(f"[article] SKIP {a['href']}: {len(rows)} rows, mostly already published (re-post)", file=sys.stderr)
                    seen.add(a["href"])
                    save_seen(seen)
                    stats.ok += 1
                    continue

                buffer.extend(rows)
                recent_keys |= {row_key(r["text"]) for r in rows}
                seen.add(a["href"])
                new_count += 1
                stats.ok += 1
                print(f"[article] {a['href']} -> {len(rows)} rows (buffer={len(buffer)})", file=sys.stderr)
                save_seen(seen)  # cheap; keeps a crash from re-scraping already-seen articles
                save_known_agencies(known_agencies)

                if len(buffer) >= SHARD_SIZE:
                    push_shard(buffer, shard_num, args.dry_run)
                    shard_num += 1
                    buffer = []

                if args.max_articles and new_count >= args.max_articles:
                    stop = True
                    break

            save_seen(seen)
            page_num += 1
            polite_sleep()

        browser.close()

    if buffer and new_count:
        push_shard(buffer, shard_num, args.dry_run)
        save_seen(seen)

    print(f"Done. {new_count} new articles scraped this run.", file=sys.stderr)

    # Before the health check, so a run that then exits 1 still records what it couldn't download.
    capped = bool(args.max_articles and new_count >= args.max_articles)   # stopped early on purpose
    save_failed(failed_record(failed, cutoff, not (stats.listing_gave_up or stats.listing_ended_early or capped)),
                args.dry_run)
    for f in failed:
        print(f"[still unavailable] {f['date']} {f['url']} ({f['kind']})", file=sys.stderr)

    # Shards are already pushed above, so what did succeed is kept. Exit
    # non-zero so the Action goes red and the later steps don't run on a
    # run that looks wrong. A quiet day (everything already seen) is not a problem.
    found = problems(stats)
    if found:
        for reason in found:
            print(f"[health] PROBLEM: {reason}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
