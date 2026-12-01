"""scrape.main() exits non-zero on a broken run and returns on a quiet one.
Playwright, Hugging Face and the filesystem state are all stubbed; no network."""

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scrape


class FakeBrowser:
    def new_page(self):
        return object()

    def close(self):
        pass


class FakePW:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    class chromium:
        @staticmethod
        def launch(headless=False):
            return FakeBrowser()


def url(d):
    return f"https://www.war.gov/News/Contracts/Contract/Article/1/contracts-for-{d.strftime('%b-%-d-%Y').lower()}/"


@pytest.fixture
def saved(monkeypatch):
    """The failed-download records scrape.main() saved."""
    out = []
    monkeypatch.setattr(scrape, "save_failed", lambda record, dry: out.append(record))
    return out


@pytest.fixture
def run(monkeypatch, saved):
    def _run(listing, seen=(), article=None, more=None):
        monkeypatch.setattr(sys, "argv", ["scrape.py", "--days-back", "10", "--dry-run"])
        monkeypatch.setattr(scrape, "sync_playwright", lambda: FakePW())
        monkeypatch.setattr(scrape, "load_seen", lambda: set(seen))
        monkeypatch.setattr(scrape, "load_known_agencies", lambda: set())
        monkeypatch.setattr(scrape, "load_resume_state", lambda: (0, []))
        monkeypatch.setattr(scrape, "load_recent_keys", lambda b, n: set())
        monkeypatch.setattr(scrape, "ensure_repo_and_card", lambda dry: None)
        monkeypatch.setattr(scrape, "save_seen", lambda s: None)
        monkeypatch.setattr(scrape, "save_known_agencies", lambda a: None)
        monkeypatch.setattr(scrape, "push_shard", lambda *a, **k: None)
        monkeypatch.setattr(scrape, "polite_sleep", lambda *a, **k: None)
        # page 2 opens with an article older than the --days-back 10 cutoff, so the listing ends at the cutoff
        pages = {1: listing, 2: [{"href": url(date.today() - timedelta(days=30)), "text": "Contracts"}]}
        pages.update(more or {})
        monkeypatch.setattr(scrape, "get_listing", lambda page, n: pages.get(n, []))
        if article:
            monkeypatch.setattr(scrape, "scrape_article", article)
        scrape.main()

    return _run


def today_listing():
    t = date.today()
    return [{"href": url(t), "text": "Contracts"}]


def test_all_seen_quiet_day_returns_normally(run):
    listing = today_listing()
    run(listing, seen={listing[0]["href"]})  # nothing new, no exception


def test_unparseable_new_article_exits_nonzero(run):
    def boom(*a, **k):
        raise RuntimeError("no paragraphs found in div.body")

    with pytest.raises(SystemExit) as e:
        run(today_listing(), article=boom)
    assert e.value.code == 1


def test_empty_first_listing_page_exits_nonzero(run):
    with pytest.raises(SystemExit) as e:
        run([])
    assert e.value.code == 1


def test_new_article_with_rows_returns_normally(run):
    row = {"text": "ACME, Austin, Texas, was awarded $1 contract."}
    run(today_listing(), article=lambda *a, **k: [row])


def test_unavailable_article_is_recorded(run, saved):
    """An article war.gov says is unavailable is written to the failed-download record (date and URL), which the
    weekly email reads; before, it was only counted and then aged out of the window unnoticed."""
    def unavailable(page, href, *a, **k):
        raise scrape.ArticleUnavailable(href)

    listing = today_listing()
    run(listing, seen=(), article=unavailable)   # unavailable alone doesn't fail the run
    assert len(saved) == 1
    rec = saved[0]
    assert rec["listing_complete"] is True
    assert rec["failed"] == [{"date": date.today().isoformat(), "url": listing[0]["href"], "kind": "unavailable",
                              "error": listing[0]["href"]}]


def test_record_saved_even_when_run_fails_and_empty_when_all_ok(run, saved):
    def boom(*a, **k):
        raise RuntimeError("no paragraphs found in div.body")

    with pytest.raises(SystemExit):
        run(today_listing(), article=boom)
    assert [f["kind"] for f in saved[-1]["failed"]] == ["error"]
    run(today_listing(), article=lambda *a, **k: [{"text": "ACME, Austin, Texas, was awarded $1 contract."}])
    assert saved[-1]["failed"] == []


def test_failed_record_shape():
    from datetime import datetime, timezone
    rec = scrape.failed_record([], date(2026, 11, 20), False, now=datetime(2026, 11, 30, 21, tzinfo=timezone.utc))
    assert rec == {"checked_at": "2026-11-30T21:00:00+00:00", "window_start": "2026-11-20",
                   "listing_complete": False, "failed": []}


def test_empty_later_listing_page_before_cutoff_exits_nonzero(run, saved):
    """source-complete (2026-12-01): an empty page 2 used to end the listing quietly ("no items, stopping"), so the
    run went green with the articles past it never checked. Before the cutoff date that is a failed page."""
    with pytest.raises(SystemExit) as e:
        run(today_listing(), seen={today_listing()[0]["href"]}, more={2: []})
    assert e.value.code == 1
    assert saved[-1]["listing_complete"] is False


def test_listing_that_reaches_the_cutoff_is_complete(run, saved):
    run(today_listing(), seen={today_listing()[0]["href"]})
    assert saved[-1]["listing_complete"] is True
