#!/usr/bin/env python3
"""One-off repair (2026-11): split dataset rows that hold several award paragraphs.

Until 2026-11 the scraper read each <p> under div.body as one row. Some <p>s
hold several award paragraphs separated only by <br>s (the Sept. 30, 2026 Air
Force section is a single <p> with 19 awards), so those awards were run
together in one row. scrape.py now cuts blocks at their <br>s (see
block_units); this script applies the same cut to rows already published.

Two steps:

    # 1. Needs each article's div.body HTML saved as <dir>/<article id>.html
    #    (fetched from war.gov with a real Chrome; war.gov 403s plain HTTP).
    #    Runs scrape.PARAS_JS + scrape.rows_from_paras on it and writes the
    #    split points as character offsets into the published text.
    python3 scripts/split_merged_rows.py map --html DIR --revision SHA --scraper-fixed-at ISO_TIME

    # 2. Reads the dataset (current revision unless --revision), applies the
    #    map, checks it, writes ./split_out/shard-*.parquet. --upload makes ONE
    #    HF commit pinned to the revision it read (fails if anything was
    #    pushed since). Run by .github/workflows/split_merged_rows.yml.
    python3 scripts/split_merged_rows.py apply [--revision SHA] [--upload]

The map (scripts/split_merged_rows_map.json) is committed so the repair can
be re-run and reviewed without war.gov. Each entry names one published row
by (link, row_index, sha1 of its text) and lists the pieces of that text that
become rows, the agency of each, and the stretches dropped (an agency header
or the "*Small business" legend that was inside the row). apply refuses to
run if any named row's text is not exactly what the map was built from.

row_index is renumbered 0..n-1 within each article afterwards, so rows after
a split in the same article get a higher row_index than before.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import REPO_ID  # noqa: E402
from hf_read import read_parquet_files  # noqa: E402
from fields import extract_company_place  # noqa: E402

MAP_PATH = ROOT / "scripts" / "split_merged_rows_map.json"


def sha1(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def read_dataset(revision):
    from huggingface_hub import HfApi

    names = sorted(
        f for f in HfApi().list_repo_files(REPO_ID, repo_type="dataset", revision=revision)
        if f.startswith("data/shard-")
    )
    # One snapshot_download pinned to the revision, then read from disk (hf_read.py).
    frames = read_parquet_files(REPO_ID, names, revision=revision)
    return names, pd.concat(frames, ignore_index=True)


# ---------------------------------------------------------------- map


def article_paras(html_dir):
    """{article id: PARAS_JS output} for every saved <id>.html, run in a
    local Chrome with page scripts off (the HTML is only read, not run)."""
    from playwright.sync_api import sync_playwright

    import scrape

    out = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, channel="chrome")
        page = browser.new_context(java_script_enabled=False).new_page()
        for f in sorted(Path(html_dir).glob("*.html")):
            page.set_content('<div class="body">' + f.read_text() + "</div>")
            out[f.stem] = page.evaluate(scrape.PARAS_JS)
        browser.close()
    return out


def locate(text, units):
    """Character spans of `units` (consecutive pieces of `text`, in order,
    each separated by whitespace or a dropped piece). None if they don't fit."""
    spans, pos = [], 0
    for u in units:
        i = text.find(u, pos)
        if i < 0:
            return None
        spans.append((i, i + len(u)))
        pos = i + len(u)
    return spans


def map_article(stored, paras, known):
    """Map entries for one article. `stored` is its published rows in
    row_index order. Returns (entries, status) where status is "exact" when
    the live page reproduces every published row's text, else "drift"."""
    import scrape

    link, title = stored.link.iloc[0], stored.article_title.iloc[0]
    flat = [dict(p, lines=[p["text"]]) for p in paras]  # the pre-2026-11 reading
    old = scrape.rows_from_paras(flat, link, title, set(known))
    new = scrape.rows_from_paras(paras, link, title, set(known))
    texts = list(stored.text)
    exact = [r["text"] for r in old] == texts

    # Which published row each new row came from: walk the paragraphs one at a
    # time, the same order rows_from_paras does.
    per_para = []
    for p in paras:
        o = scrape.rows_from_paras([dict(p, lines=[p["text"]])], link, title, set(known))
        n = scrape.rows_from_paras([p], link, title, set(known))
        per_para.append((o, n))

    entries = []
    if exact:
        assert sum(len(n) for _, n in per_para) == len(new)
        k = 0  # index into `new`
        row = 0  # index into published rows
        for o, n in per_para:
            if not o:
                k += len(n)
                continue
            assert len(o) == 1 and o[0]["text"] == texts[row]
            pieces = new[k:k + len(n)]
            k += len(n)
            entry = make_entry(stored.iloc[row], [p["text"] for p in pieces], [p["agency"] for p in pieces])
            if entry:
                entries.append(entry)
            row += 1
        return entries, "exact"

    # The page changed since it was scraped. Split only rows whose text still
    # appears verbatim as one block, and keep the published agency for the
    # first piece (an agency header inside the row still applies to the
    # pieces after it).
    by_text = {}
    for o, n in per_para:
        if len(o) == 1:
            by_text.setdefault(o[0]["text"], []).append(n)
    for i in range(len(stored)):
        r = stored.iloc[i]
        cands = by_text.get(r.text, [])
        if len(cands) != 1 or len(cands[0]) < 1:
            continue
        n = cands[0]
        units = scrape.block_units(
            next(p for p in paras if p["text"] == r.text).get("lines") or [r.text], set(known))
        agency, agencies, kept = r.agency, [], []
        for kind, t in units:
            if kind == "header":
                agency = t
            elif kind == "text":
                kept.append(t)
                agencies.append(agency)
        entry = make_entry(r, kept, agencies)
        if entry:
            entries.append(entry)
    return entries, "drift"


def make_entry(row, piece_texts, agencies):
    """A map entry for one published row, or None if it stays as it is."""
    text = row.text
    same = lambda x, y: x == y or (pd.isna(x) and pd.isna(y))
    if piece_texts == [text] and len(agencies) == 1 and same(agencies[0], row.agency):
        return None
    spans = locate(text, piece_texts)
    if spans is None:
        raise ValueError(f"pieces don't fit the text of {row.link} row {row.row_index}")
    dropped, pos = [], 0
    for s, e in spans + [(len(text), len(text))]:
        gap = text[pos:s]
        if gap.strip():
            dropped.append([pos + len(gap) - len(gap.lstrip()), s - (len(gap) - len(gap.rstrip()))])
        pos = e
    return {
        "link": row.link,
        "row_index": int(row.row_index),
        "date": row.date,
        "text_sha1": sha1(text),
        "agency": None if pd.isna(row.agency) else row.agency,
        "pieces": [[s, e, None if pd.isna(a) else a] for (s, e), a in zip(spans, agencies)],
        "dropped": dropped,
    }


def cmd_map(args):
    import scrape

    _, df = read_dataset(args.revision)
    df["aid"] = df.link.str.extract(r"/Article/(\d+)/")[0]
    paras = article_paras(args.html) if args.html else {}
    for f in args.paras_json or []:  # PARAS_JS output saved earlier, {article id: paras}
        for k, v in json.loads(Path(f).read_text()).items():
            paras.setdefault(k, v)
    known = scrape.load_known_agencies()
    entries, status = [], {"exact": 0, "drift": 0}
    drift = []
    for aid, g in df.groupby("aid", sort=False):
        if aid not in paras:
            continue
        e, s = map_article(g.sort_values("row_index"), paras[aid], known)
        entries += e
        status[s] += 1
        if s == "drift":
            drift.append(g.link.iloc[0])
    missing = sorted(set(df.aid) - set(paras))
    out = {
        "built_from_revision": args.revision,
        "articles_in_dataset": int(df.aid.nunique()),
        "articles_checked": status["exact"] + status["drift"],
        "articles_exact": status["exact"],
        "articles_drifted": drift,
        "articles_not_fetched": [df[df.aid == a].link.iloc[0] for a in missing],
        "article_ids_checked": sorted(set(df.aid) & set(paras)),
        # In the dataset when the map was built but not fetched (war.gov now
        # 404s it, or scraped after the fix): left exactly as published.
        "article_ids_not_fetched": missing,
        # Rows scraped from this time on come from the fixed scraper.
        "scraper_fixed_at": args.scraper_fixed_at,
        "entries": entries,
    }
    MAP_PATH.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(entries)} rows to change; {status} articles; {len(missing)} not fetched -> {MAP_PATH}", file=sys.stderr)


# ---------------------------------------------------------------- apply


def apply_map(df, entries):
    """New rows (same columns, same row order, split rows in place of the
    originals, row_index renumbered per article) and a list of problems."""
    problems = []
    by_key = {(e["link"], e["row_index"]): e for e in entries}
    if len(by_key) != len(entries):
        problems.append("map names the same row twice")
    seen = set()
    out = []
    for r in df.to_dict("records"):
        e = by_key.get((r["link"], r["row_index"]))
        if e is None:
            out.append(r)
            continue
        seen.add((r["link"], r["row_index"]))
        if sha1(r["text"]) != e["text_sha1"]:
            problems.append(f"text changed since the map was built: {r['link']} row {r['row_index']}")
            out.append(r)
            continue
        for s, end, agency in e["pieces"]:
            out.append(dict(r, text=r["text"][s:end], agency=agency))
    missing = set(by_key) - seen
    if missing:
        problems.append(f"{len(missing)} map rows not in the dataset, e.g. {sorted(missing)[:2]}")
    new = pd.DataFrame(out, columns=df.columns)
    # Renumber within each article, keeping the order rows already have.
    new["row_index"] = new.groupby("link", sort=False).cumcount().astype(df["row_index"].dtype)
    company, place = zip(*new["text"].map(extract_company_place)) if len(new) else ((), ())
    new["company"], new["place"] = company, place
    return new, problems


def check(old, new, entries):
    """Problems with the result (empty = fine), plus counts for the report."""
    problems = []
    by_key = {(e["link"], e["row_index"]): e for e in entries}

    # Per article: the text after, run together, is the text before with only
    # the map's dropped stretches removed and whitespace at the cut points.
    def squash(s):
        return "".join(s.split())

    before = {}
    for r in old.to_dict("records"):
        t = r["text"]
        e = by_key.get((r["link"], r["row_index"]))
        if e:
            for s, end in reversed(e["dropped"]):
                t = t[:s] + t[end:]
        before.setdefault(r["link"], []).append(t)
    after = {}
    for r in new.to_dict("records"):
        after.setdefault(r["link"], []).append(r["text"])
    bad = [l for l in before if squash("".join(before[l])) != squash("".join(after.get(l, [])))]
    if bad:
        problems.append(f"text differs in {len(bad)} articles, e.g. {bad[:2]}")
    if set(before) != set(after):
        problems.append("set of articles differs")
    # Untouched rows are unchanged apart from row_index and recomputed company/place.
    if new.duplicated(["link", "row_index"]).any():
        problems.append("duplicate (link, row_index)")
    for l, g in new.groupby("link"):
        if list(g.row_index) != list(range(len(g))):
            problems.append(f"row_index not 0..n-1 in {l}")
            break
    if list(new.columns) != list(old.columns):
        problems.append("columns differ")
    n_pieces = sum(len(e["pieces"]) for e in entries)
    expect = len(old) - len(entries) + n_pieces
    if len(new) != expect:
        problems.append(f"row count {len(new)} != {expect}")
    return problems


def cmd_apply(args):
    import scrape
    sys.path.insert(0, str(ROOT / "scripts"))
    from compact_shards import plan

    from huggingface_hub import HfApi

    m = json.loads(MAP_PATH.read_text())
    entries = m["entries"]
    revision = args.revision or HfApi().dataset_info(REPO_ID).sha
    names, old = read_dataset(revision)
    print(f"read {len(old):,} rows from {len(names)} shards at {revision} "
          f"(map built from {m['built_from_revision']})", file=sys.stderr)
    new, problems = apply_map(old, entries)
    # Articles published after the map was built must have come from the
    # fixed scraper (it splits as it goes), not the old one.
    ids = old.link.str.extract(r"/Article/(\d+)/")[0]
    later = old[~ids.isin(set(m["article_ids_checked"]) | set(m["article_ids_not_fetched"]))]
    old_code = later[later.scraped_at < m["scraper_fixed_at"]]
    if len(old_code):
        problems.append(f"{old_code.link.nunique()} articles neither in the map nor scraped after "
                        f"{m['scraper_fixed_at']}: {sorted(old_code.link.unique())[:3]}")
    problems += check(old, new, entries)
    splits = [e for e in entries if len(e["pieces"]) > 1]
    print(f"{len(splits)} rows split into {sum(len(e['pieces']) for e in splits)}; "
          f"{len(entries) - len(splits)} rows only lose a header/legend or change agency; "
          f"{len(old):,} -> {len(new):,} rows", file=sys.stderr)
    if problems:
        for p in problems:
            print(f"CHECK FAILED: {p}", file=sys.stderr)
        sys.exit(1)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    new_names = []
    for name, frame in plan(new, scrape.SHARD_SIZE):
        frame.to_parquet(out / name, index=False)
        new_names.append(name)
    reread = pd.concat([pd.read_parquet(out / n) for n in new_names], ignore_index=True)
    if not reread.equals(new.reset_index(drop=True)):
        sys.exit("CHECK FAILED: shards as written differ from the result")
    print(f"checked; wrote {new_names} to {out}", file=sys.stderr)
    if not args.upload:
        print("dry run: nothing uploaded (add --upload to commit)", file=sys.stderr)
        return

    from datetime import date

    from huggingface_hub import CommitOperationAdd, CommitOperationDelete, HfApi

    ops = [CommitOperationAdd(path_in_repo=f"data/{n}", path_or_fileobj=str(out / n)) for n in new_names]
    ops += [CommitOperationDelete(path_in_repo=n) for n in names if n.split("/", 1)[1] not in new_names]
    ops.append(CommitOperationAdd(path_in_repo="README.md",
                                  path_or_fileobj=scrape.CARD_TEMPLATE.format(updated=date.today().isoformat()).encode()))
    info = HfApi().create_commit(
        repo_id=REPO_ID, repo_type="dataset", operations=ops, parent_commit=revision,
        commit_message=f"Split {len(splits)} rows holding several award paragraphs into "
                       f"{sum(len(e['pieces']) for e in splits)} rows; renumber row_index",
    )
    print(f"committed {info.oid}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("map")
    a.add_argument("--html", help="folder of <article id>.html (div.body innerHTML)")
    a.add_argument("--paras-json", action="append", help="saved {article id: PARAS_JS output}; may repeat")
    a.add_argument("--revision", required=True)
    a.add_argument("--scraper-fixed-at", required=True,
                   help="UTC ISO time from which the published scraper splits blocks (the fix's merge time)")
    b = sub.add_parser("apply")
    b.add_argument("--revision", help="dataset commit to read and commit on top of (default: current)")
    b.add_argument("--out", default="split_out")
    b.add_argument("--upload", action="store_true")
    args = ap.parse_args()
    {"map": cmd_map, "apply": cmd_apply}[args.cmd](args)


if __name__ == "__main__":
    main()
