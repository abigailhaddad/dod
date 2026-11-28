"""Save each sent edition as posts/dod/<week>.md for the Federal Data Stories site
(data-stories.abigailhaddad.com, repo abigailhaddad/data-stories), which reads this folder.

Only real sends are saved: not dry runs, drafts or examples. The body is exactly what was emailed.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

TOPIC = "DoD contract announcements"
SLUG = "dod"
SENT = {"about_to_send", "in_flight", "sent", "scheduled", "imported"}


def write_post(root: Path, week: str, subject: str, body: str, sent_at: str | None = None) -> Path:
    sent_at = sent_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = root / "posts" / SLUG / f"{week}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    front = "\n".join(["---", f"topic: {json.dumps(TOPIC, ensure_ascii=False)}", f"slug: {SLUG}", f"week: {week}",
                       f"subject: {json.dumps(subject, ensure_ascii=False)}", f"sent_at: {sent_at}", "---"])
    path.write_text(front + "\n" + body.rstrip("\n") + "\n", encoding="utf-8")
    return path


def posted_weeks(root: Path) -> list[str]:
    return sorted(p.stem for p in (root / "posts" / SLUG).glob("*.md"))


def was_sent(result: dict) -> bool:
    """topic-mail's result for a send: true when Buttondown has it sent or scheduled (or it already was)."""
    return (result.get("status") in SENT) or str(result.get("action", "")).startswith("skipped: already sent")
