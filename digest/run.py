"""Build (and optionally send) this topic's weekly email (topic name and wording: text.yaml).

    python -m digest.run --mode dry-run --out out/                  # last full Monday-Sunday week, files only
    python -m digest.run --week 2026-11-16 --mode draft --example --preview-to you@example.org

--week is the Monday the week starts (default: the last full week before today, US Eastern). --mode dry-run writes
out/ only; draft saves a checked Buttondown draft; send sends to the topic's subscribers. A send is refused for an
--example, for any week but the last full one, and for a week already in posts/dod/. If the dataset wasn't updated
in the past MAX_AGE_HOURS hours, or has no announcements dated after the week, or the scrape still can't download an
article dated in the week (unresolved(), from the scrape's state/failed_articles.json), a send becomes a draft, the
log says why, and the run exits 3 (topic_mail.HELD_EXIT) so the scheduled run goes red. A dry run or draft only logs
the same warnings. If any check in render.check() fails, nothing is saved or sent.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from topic_mail import HELD_EXIT, posts, quiet_exit

from . import data, facts, render
from .methods import SLUG
from .text import TOPIC, t

MAX_AGE_HOURS = 48
EASTERN = ZoneInfo("America/New_York")


def log(x) -> None:
    print(json.dumps(x, default=str), file=sys.stderr)


def freshness(f: dict, meta: dict, now: dt.datetime | None = None) -> list[str]:
    problems = []
    age = data.age_hours(meta["last_modified"], now) if meta.get("last_modified") else None
    if age is None or age > MAX_AGE_HOURS:
        problems.append(f"dataset last updated {meta.get('last_modified')} ({age and round(age)} hours ago, "
                        f"over {MAX_AGE_HOURS})")
    if f["data_through"] <= f["week_end"]:
        problems.append(f"no announcements dated after the week (data through {f['data_through']})")
    return problems


def unresolved(f: dict, record: dict | None, now: dt.datetime | None = None) -> list[str]:
    """Reasons the week may be missing announcements the scrape knows about but couldn't download. `record` is
    scrape.py's failed_articles.json at the same dataset revision: what its latest run listed in its window and
    could not download. Without this, an article that keeps failing just ages out of the daily scrape's window
    and the email goes out with that day missing.

    Also a reason: no record at all, a record older than MAX_AGE_HOURS (the scrape hasn't finished a run since),
    a latest run whose window didn't reach back to the week's Monday, or whose listing stopped early."""
    if record is None:
        return [f"no record of the scrape's failed downloads ({data.FAILED_FILE}), so it can't be told whether "
                "any article in the week failed to download"]
    out = []
    age = data.age_hours(record["checked_at"], now)
    if age > MAX_AGE_HOURS:
        out.append(f"the scrape's failed-download record is from {record['checked_at']} ({round(age)} hours ago, "
                   f"over {MAX_AGE_HOURS})")
    if record["window_start"] > f["week"]:
        out.append(f"the latest scrape only looked back to {record['window_start']}, after the week's start "
                   f"{f['week']}")
    if not record.get("listing_complete", False):
        out.append("the latest scrape's article listing stopped early, so some articles were never checked")
    for a in record.get("failed", []):
        if a.get("date") is None or f["week"] <= a["date"] <= f["week_end"]:
            out.append(f"article dated {a.get('date') or 'unknown'} still can't be downloaded "
                       f"({a.get('kind')}): {a['url']}")
    return out


def _strip(f: dict) -> dict:
    """Facts for out/*.json without each award's full text (it's in the dataset)."""
    def s(a):
        return {k: v for k, v in a.items() if k != "text"} if isinstance(a, dict) else a
    out = dict(f)
    for k in ("largest", "withdrawn", "new_names", "flagged"):
        out[k] = [s(a) for a in f[k]]
    out["lead"] = s(f["lead"])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dod-digest")
    ap.add_argument("--week", help="Monday the week starts (default: last full week)")
    ap.add_argument("--mode", choices=["dry-run", "draft", "send"], default="dry-run")
    ap.add_argument("--out", type=Path, default=Path("out"))
    ap.add_argument("--cache", type=Path, default=Path("data/hf-cache"))
    ap.add_argument("--local", type=Path, help="read parquet files from this folder instead of Hugging Face")
    ap.add_argument("--root", type=Path, default=Path("."), help="repo root holding posts/")
    ap.add_argument("--preview-to", action="append", default=[])
    ap.add_argument("--example", action="store_true",
                    help="label the draft as an example (subject and edition), so it never counts as the real one")
    a = ap.parse_args(argv)
    if a.preview_to and a.mode != "draft":
        ap.error("--preview-to needs --mode draft (a test copy of a draft, never a send)")
    if a.example and a.mode == "send":
        ap.error("--example never sends; use --mode draft")
    today = dt.datetime.now(EASTERN).date()
    newest = facts.last_full_week(today)
    week = dt.date.fromisoformat(a.week) if a.week else newest
    if week.weekday() != 0:
        ap.error("--week must be a Monday")
    if week > newest:
        ap.error(f"week {week} hasn't ended yet")
    posted = posts.posted_weeks(a.root, SLUG)
    if a.mode == "send" and (week != newest or week.isoformat() in posted):
        ap.error(f"refusing to send {week}: only the newest full week ({newest}), not yet posted, is ever sent")

    if a.local:
        df, meta = data.load_local(a.local), {"local": str(a.local), "failed_articles": data.load_local_failed(a.local)}
    else:
        df, meta = data.snapshot(a.cache)
    log({"week": week, "data": meta})
    f = facts.compute(df, week, meta)
    subj, text = render.subject(f), render.body(f)
    problems = render.check(f, subj, text)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / f"{week}_facts.json").write_text(json.dumps(_strip(f), indent=1, default=str))
    (a.out / f"{week}_dod.md").write_text(subj + "\n\n" + text)
    log({"file": str(a.out / f"{week}_dod.md"), "awards": f["awards_in_week"], "withdrawn": len(f["withdrawn"]),
         "new_names": f["new_names_total"], "near_names": f["near_names"], "moves": len(f["moves_all"]),
         "missing_weekdays": f["missing_weekdays"], "problems": problems})
    if problems:
        log({"NOT SAVED OR SENT": problems})
        return 1
    if f["lead"] is None:
        # An empty week looks the same as a scrape that stopped: the freshness check runs before it counts as quiet.
        problems = freshness(f, meta) + unresolved(f, meta.get("failed_articles"))
        log({"nothing_to_send": "no awards in the week", "problems": problems})
        return quiet_exit(problems, "DoD weekly email")
    held = False   # a held send saves a draft and then fails the run, so someone notices
    missing = unresolved(f, meta.get("failed_articles"))
    if missing:
        log({"UNRESOLVED DOWNLOADS": missing})
    if a.mode == "send":
        fp = freshness(f, meta) + missing
        if fp:
            log({"NOT SENDING, saving a draft instead": fp})
            a.mode = "draft"
            held = True
    if a.mode != "dry-run":
        from topic_mail import send
        subject = (t("example_prefix") if a.example else "") + subj
        edition = week.isoformat() + ("-example" if a.example else "")
        r = send(TOPIC, subject[:250], text, edition=edition, mode=a.mode, preview_to=a.preview_to or None)
        log({"topic": TOPIC, "edition": edition, **{x: r.get(x) for x in ("action", "id", "status")}})
        if a.mode == "send" and not a.example and posts.was_sent(r):
            sent_subject, sent_body, sent_at = posts.sent_copy(r, subj, text)   # what Buttondown has, on a rerun
            p = posts.write_post(a.root, TOPIC, SLUG, week.isoformat(), sent_subject, sent_body, sent_at=sent_at)
            log({"post": str(p)})
    if held:
        log({"HELD": "the scheduled send was saved as a draft because the data is stale or incomplete (reasons above); "
                     "failing the run"})
        return HELD_EXIT
    return 0


if __name__ == "__main__":
    sys.exit(main())
