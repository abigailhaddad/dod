"""The weekly email (digest/): dollar parsing, corrections, new names, the checks, and the methods page. No network."""
import datetime as dt
import sys
from pathlib import Path

import pandas as pd
import pytest
from topic_mail import checks, how_url, posts

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from digest import facts, methods, parse, render  # noqa: E402
from digest.text import REPO, TOPIC  # noqa: E402

# Real paragraphs from war.gov, trimmed after the parts these tests read.
LETTER = ("Lockheed Martin Corp., Titusville, Florida, is awarded an un-priced letter contract modification "
          "(N0003026C0100P00002) with a not to exceed amount of $1,533,124,563 for TRIDENT II (D5) missile production "
          "and deployed systems support. This contract is being awarded to the contractor on a sole source basis under "
          "10 U.S. Code 3204(a)(1) and was previously synopsized.")
MULTI = ("Aerocore Technologies LLC, Brownsburg, Indiana (FA8626-27-D-B001); Amentum Services Inc., Chantilly, Virginia "
         "(FA8626-27-D-B004); and Zulu Pods Inc., Amherst, Massachusetts (FA8626-27-D-B002), have been awarded a "
         "cumulative, maximum ceiling $16,100,000,000 indefinite-delivery/indefinite-quantity contract for advanced "
         "propulsion enterprise work. This contract provides for research.")
CORR = ("CORRECTION: The $16,100,000,000 indefinite-delivery/indefinite-quantity, multiple award contract announced on "
        "Nov. 20, 2026, to fifty-eight awardees for advanced propulsion enterprise work was erroneously published. "
        "The contracts were not awarded.")
CUMUL = ("V2X Systems LLC, Colorado Springs, Colorado, is awarded a firm-fixed-price modification to a previously awarded "
         "contract (N6247020D0010). This award brings the cumulative value to $219,092,027. This modification provides "
         "for the exercise of option six.")
MOD = ("Lockheed Martin Corp., Lockheed Martin Aeronautics Co., Fort Worth, Texas, is awarded a $330,602,692 fixed-price "
       "incentive (firm-target) modification (P00012) to a previously awarded contract (N0001924C0010). This "
       "modification was not competitively procured.")
DATE_FIX = ("CORRECTION: The contract announced on Aug. 26, 2024, for BAE Systems Technology Solutions & Services Inc., "
            "Rockville, Maryland (FA8251-24-D-0011), was not awarded on that date. The correct award date is Sept. 10, 2024.")


def test_amounts():
    assert [a[0] for a in parse.amounts("$1,234,567 and $33,718,966.88. and $45 million and $1.2 billion")] == \
        [1234567, 33718966.88, 45e6, 1.2e9]
    assert parse.amounts("$95,000.000")[0][0] == 95000  # war.gov typo
    assert parse.amounts("a $10,127, 935 contract")[0][0] == 10127935  # war.gov typo


@pytest.mark.parametrize("text,amount,kind,phrase", [
    (LETTER, 1533124563, "announced ceiling of a modification",
     "awarded an un-priced letter contract modification … with a not to exceed amount of $1,533,124,563"),
    (MULTI, 16.1e9, "announced combined ceiling of a contract",
     "awarded a cumulative, maximum ceiling $16,100,000,000 indefinite-delivery/indefinite-quantity contract"),
    (CUMUL, 219092027, "cumulative value after this action", "brings the cumulative value to $219,092,027"),
    (MOD, 330602692, "announced value of a modification", "awarded a $330,602,692 fixed-price incentive … modification"),
])
def test_headline(text, amount, kind, phrase):
    h = parse.headline(text)
    assert (h["amount"], h["kind"], h["phrase"]) == (amount, kind, phrase)


def test_fixed_ceiling_is_a_type_not_a_ceiling():
    t = "Huntington Ingalls Inc., Pascagoula, Mississippi, is awarded a $5,099,973,132 fixed-ceiling incentive contract for ships."
    assert parse.headline(t)["kind"] == "announced value of a contract"


def test_multi_flags_purpose():
    assert parse.is_multi(MULTI, "Aerocore Technologies LLC") and not parse.is_multi(LETTER, "Lockheed Martin Corp.")
    assert [f[0] for f in parse.flags(LETTER)] == ["sole-source", "letter contract"]
    assert parse.flags(MOD) == [("not competed", "This modification was not competitively procured.")]
    h = parse.headline(MULTI)
    assert parse.purpose(MULTI, h["end"]) == "advanced propulsion enterprise work"


def test_purpose_skips_parentheses_stays_in_its_sentence_and_cuts_long_ones():
    h = parse.headline(LETTER)
    assert parse.purpose(LETTER, h["end"]) == "TRIDENT II … missile production and deployed systems support"
    # CUMUL's figure ends its sentence; the 'for' in the next sentence is not this award's purpose
    assert parse.purpose(CUMUL, parse.headline(CUMUL)["end"]) is None
    long = ("Huntington Ingalls Inc., Newport News, Virginia, is awarded a $20,138,612 modification to a previously "
            "awarded contract (N0002420C2114) for reactor plant planning yard support for nuclear-powered submarines and "
            "support yard for the Navy's moored training ships. Work will be performed in Virginia.")
    # the clause ends 6 words past the 12-word limit, so it is kept whole rather than cut mid-phrase
    assert parse.purpose(long, parse.headline(long)["end"]) == \
        "reactor plant planning yard support for nuclear-powered submarines and support yard for the Navy's moored " \
        "training ships"


def test_award_line_quotes_purpose_or_falls_back_to_phrase():
    rows = [("2026-11-20", "NAVY", "Lockheed Martin Corp.", LETTER), ("2026-11-19", "NAVY", "V2X Systems LLC", CUMUL),
            ("2026-11-19", "NAVY", "Lockheed Martin Corp.", MOD)]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    by = {a["amount"]: a for a in [f["lead"]] + f["largest"]}
    assert "“for TRIDENT II … missile production" in render.award_line(by[1533124563])
    # no 'for ...' after the figure, but the next sentence says what it is ("This modification provides for ...")
    assert render.award_line(by[219092027]).startswith("**V2X Systems LLC**, Navy: $219 million, cumulative value "
                                                       "after this action: “This modification provides for the exercise "
                                                       "of option six”.")
    # nothing about what it buys: the line keeps the quoted phrase, and the award is never dropped
    assert render.award_line(by[330602692]).startswith("**Lockheed Martin Corp.**, Navy: $331 million, announced value "
                                                       "of a modification (“awarded a $330,602,692 fixed-price incentive "
                                                       "… modification”)")
    assert len(f["largest"]) == 2
    subj, body = render.subject(f), render.body(f)
    assert render.check(f, subj, body) == []


def test_sentences_skip_abbreviations():
    s = parse.sentence_around(CORR, CORR.index("erroneously"), CORR.index("erroneously") + 5, max_words=40)
    assert s.startswith("CORRECTION: The $16,100,000,000") and s.endswith("erroneously published.")


def test_corrections():
    assert parse.is_tagged(CORR) and parse.is_tagged("Correction: x") and parse.is_tagged("UDPATE: x")
    assert parse.correction_matches(CORR, MULTI, dt.date(2026, 11, 20), "Aerocore Technologies LLC", "$16,100,000,000")
    assert not parse.correction_matches(CORR, MULTI, dt.date(2026, 11, 19), "Aerocore Technologies LLC", "$16,100,000,000")
    assert parse.is_withdrawal(CORR) and not parse.is_withdrawal(DATE_FIX)


def test_name_key():
    assert parse.name_key("The Boeing Co.") == "boeing"
    assert parse.name_key("Mehrs Global LLC") == "mehrs global"
    assert parse.name_key("AB Inc.") is None  # too short to search for


def _df(rows):
    return pd.DataFrame([{"date": d, "agency": ag, "company": c, "place": "Somewhere, Ohio", "text": t,
                          "link": f"https://www.war.gov/x/{d}/", "article_title": "", "row_index": i}
                         for i, (d, ag, c, t) in enumerate(rows)])


def test_compute_withdrawn_leads_and_is_left_out():
    rows = [("2026-11-20", "AIR FORCE", "Aerocore Technologies LLC", MULTI),
            ("2026-11-20", "NAVY", "Lockheed Martin Corp.", LETTER),
            ("2026-11-23", "AIR FORCE", None, CORR),
            ("2026-01-05", "NAVY", "Lockheed Martin Corp.", LETTER.replace("Nov", "Jan"))]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    assert f["lead"]["company"] == "Aerocore Technologies LLC" and f["lead"]["withdrawn"]
    assert [a["company"] for a in f["largest"]] == ["Lockheed Martin Corp."]
    assert f["week_total_live"] == 1533124563
    assert f["awards_in_week"] == 2 and f["tagged_in_week"] == 0  # the correction is dated after the week
    # Lockheed appears in an earlier paragraph; Aerocore is withdrawn, so neither is a new name
    assert f["new_names"] == []
    subj, body = render.subject(f), render.body(f)
    assert render.check(f, subj, body) == []
    assert body.startswith("**Top item**\n\nThe week's largest announcement, a $16.1 billion combined maximum from the "
                           "Air Force")
    # the withdrawn lead is not repeated under "Withdrawn after announcement", which has nothing else this week
    assert body.count("$16.1 billion") == 1 and "Withdrawn after announcement" not in body
    # Lockheed is a largest award and sole-source: it is listed once, under the largest awards, with what it buys
    assert body.count("- **Lockheed") == 1 and f["flagged"] == []
    assert ("**Lockheed Martin Corp.**, Navy: $1.5 billion, announced maximum value of a modification, “for TRIDENT II … "
            "missile production and deployed systems support”.") in body
    assert "“The contracts were not awarded.”" in body
    # the correction's date is always given; a bare "Monday" would be a day outside the email's week
    assert "withdrawn in a correction posted Monday, Nov. 23: “The contracts were not awarded.”" in body
    assert subj == f"{TOPIC}: $16.1 billion combined maximum withdrawn"
    # The footer is one line, last: the methods page, then the code. Code only, so no Claude.
    assert not checks.footer_problems(body, how_url("dod"), REPO, claude=False)


def test_new_name_and_near_spelling():
    rows = [("2026-11-19", "NAVY", "Mehrs Global LLC", "Mehrs Global LLC, Winter Springs, Florida, was awarded a "
             "$26,975,174 firm-fixed-price contract for stevedoring."),
            ("2026-11-19", "NAVY", "Mesotech Internation Inc.", "Mesotech Internation Inc., Rancho Cordova, "
             "California, has been awarded a $26,545,182 contract for support."),
            ("2025-01-06", "NAVY", "Mesotech International Inc.", "Mesotech International Inc., Rancho Cordova, "
             "California, has been awarded a $9,000,000 contract for support.")]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    assert f["new_names_total"] == 1
    # Mehrs is new but is the week's largest award, so it is shown as the lead and not again under new names
    assert f["lead"]["company"] == "Mehrs Global LLC" and f["new_names"] == []
    rows += [(f"2026-11-1{7 + i % 3}", "ARMY", "Big Co Inc.", f"Big Co Inc., Ohio, was awarded a ${9 - i}0,000,000 "
              "contract for things.") for i in range(5)] + [("2025-02-03", "ARMY", "Big Co Inc.", "Big Co Inc. was "
                                                             "awarded a $1,000,000 contract for things.")]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    assert [a["company"] for a in f["new_names"]] == ["Mehrs Global LLC"]
    assert f["near_names"] == [{"company": "Mesotech Internation Inc.", "near": "mesotech international"}]


def test_check_catches_made_up_quote_and_figures():
    rows = [("2026-11-20", "NAVY", "Lockheed Martin Corp.", LETTER)]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    subj, body = render.subject(f), render.body(f)
    assert render.check(f, subj, body) == []
    bad = body.replace("missile production", "missile repair")
    assert any("quote not in source" in p for p in render.check(f, subj, bad))
    assert any("not computed" in p for p in render.check(f, subj, body + "\n$9.9 billion more"))
    assert any("more than one number" in p for p in render.check(f, subj, "Up 5 from 3.\n\n" + body))


def test_money():
    # 2026-11-30: $10 million or more rounds to the nearest million; under $10 million one decimal. 2026-12-01: billions
    # one decimal. Half-up on the decimal value, so $1.05 billion is $1.1 billion (float rounding gives $1 billion).
    assert [render.money(x) for x in (16.1e9, 1533124563, 332.5e6, 9822883, 985e6)] == \
        ["$16.1 billion", "$1.5 billion", "$333 million", "$9.8 million", "$985 million"]
    cases = {9.94e6: "$9.9 million", 9.95e6: "$10 million", 10e6: "$10 million", 10.4e6: "$10 million",
             10.5e6: "$11 million", 5e6: "$5 million", 4.7e6: "$4.7 million", 135.6e6: "$136 million",
             315.7e6: "$316 million", 999.4e6: "$999 million", 999.5e6: "$1 billion", 999.6e6: "$1 billion",
             1.05e9: "$1.1 billion", 1.005e9: "$1 billion", 1.04e9: "$1 billion", 1.2e9: "$1.2 billion",
             264.8e9: "$264.8 billion", 63.55e9: "$63.6 billion", 2.2e9: "$2.2 billion", 40e9: "$40 billion", 1e6: "$1 million",
             -845.2e6: "-$845 million", 999_999: "$999,999", 47_470: "$47,470"}
    assert {x: render.money(x) for x in cases} == cases


def test_check_takes_rounded_figures_and_rejects_others():
    # a computed $330,602,692 shows as $331 million; the old one-decimal form or a wrong rounding stops the email,
    # and a figure inside a quote stays as war.gov wrote it
    rows = [("2026-11-20", "NAVY", "Lockheed Martin Corp.", LETTER), ("2026-11-19", "NAVY", "Lockheed Martin Corp.", MOD)]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    subj, body = render.subject(f), render.body(f)
    assert "$331 million" in body and "$330.6 million" not in body
    assert render.check(f, subj, body) == []
    for wrong in ("$330.6 million", "$330 million", "$0.33 billion"):
        assert any(f"not computed: {wrong}" in p for p in render.check(f, subj, body + f"\n{wrong} more")), wrong
    assert not any("not computed" in p for p in render.check(f, subj, body + "\n“a $330.6 million award”"))
    # 2026-12-01: billions take one decimal; the $1,533,124,563 ceiling is $1.5 billion, and the old two-decimal form
    # stops the email
    rows = [("2026-11-20", "NAVY", "Lockheed Martin Corp.", LETTER)]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    subj, body = render.subject(f), render.body(f)
    assert "$1.5 billion" in body and "$1.53 billion" not in body and render.check(f, subj, body) == []
    for wrong in ("$1.53 billion", "$1.6 billion"):
        assert any(f"not computed: {wrong}" in p for p in render.check(f, subj, body + f"\n{wrong} more")), wrong


def test_last_full_week():
    assert facts.last_full_week(dt.date(2026, 12, 3)) == dt.date(2026, 11, 23)   # a Thursday send
    assert facts.last_full_week(dt.date(2026, 11, 30)) == dt.date(2026, 11, 23)


def test_methods_file_matches_module():
    assert (ROOT / "methods" / "dod.md").read_text() == methods.text()


def test_posts():
    """Committed posts meet the hub's contract, and a post written the way run.py writes one does too."""
    assert not checks.post_problems(ROOT, {"dod": TOPIC})


def test_post_written_like_run(tmp_path):
    p = posts.write_post(tmp_path, TOPIC, methods.SLUG, "2026-11-16", f"{TOPIC}: week of November 16–22, 2026",
                         "Body\n", sent_at="2026-11-19T14:05:00Z")
    assert p == tmp_path / "posts" / "dod" / "2026-11-16.md"
    assert not checks.post_problems(tmp_path, {"dod": TOPIC})
    assert posts.posted_weeks(tmp_path, methods.SLUG) == ["2026-11-16"]




# ── the methods page hard-codes nothing that can drift ──────────────────
# methods/dod.md links to the code that holds the rules instead of repeating them: no model ids, no dollar amounts, no
# numbers, and no term, label or pattern copied from the rules code (topic_mail.checks).
METHODS_RULES = [ROOT / f for f in ("digest/parse.py", "digest/facts.py", "digest/render.py", "digest/run.py", "fields.py")]


def test_methods_hard_codes_nothing():
    assert not checks.methods_problems(ROOT / "methods" / "dod.md", forbidden=checks.rule_strings(METHODS_RULES))


def _record(failed=(), hours_ago=2, window_start="2026-11-01", listing_complete=True):
    """A scrape failed_articles.json record checked `hours_ago` hours ago."""
    now = dt.datetime.now(dt.timezone.utc)
    return {"checked_at": (now - dt.timedelta(hours=hours_ago)).isoformat(timespec="seconds"),
            "window_start": window_start, "listing_complete": listing_complete, "failed": list(failed)}


ART = "https://www.war.gov/News/Contracts/Contract/Article/9/contracts-for-nov-20-2026/"


def _fake_run(monkeypatch, stale, record=None):
    """digest.run.main with the dataset, facts and email replaced by stand-ins; returns the run module and the
    modes topic-mail was called with. `record` is the scrape's failed-download record (default: a clean one)."""
    import types
    from digest import run
    f = {"lead": {"company": "X"}, "largest": [], "withdrawn": [], "new_names": [], "flagged": [], "awards_in_week": 1,
         "new_names_total": 0, "near_names": [], "moves_all": [], "missing_weekdays": [],
         "week": "2026-11-16", "week_end": "2026-11-22"}
    meta = {"failed_articles": _record() if record is None else record}
    monkeypatch.setattr(run.data, "snapshot", lambda cache: (None, meta))
    monkeypatch.setattr(run.facts, "compute", lambda df, week, meta: f)
    monkeypatch.setattr(run.render, "subject", lambda f: "S")
    monkeypatch.setattr(run.render, "body", lambda f: "B")
    monkeypatch.setattr(run.render, "check", lambda f, s, b: [])
    monkeypatch.setattr(run, "freshness", lambda f, meta: ["stale"] if stale else [])
    monkeypatch.setattr(run.posts, "was_sent", lambda r: False)
    modes = []
    tm = types.ModuleType("topic_mail")
    tm.send = lambda topic, subject, body, edition, mode, preview_to: modes.append(mode) or {"action": "draft"}
    monkeypatch.setitem(sys.modules, "topic_mail", tm)
    return run, modes


def test_held_send_saves_draft_and_fails(monkeypatch, tmp_path, capsys):
    """A send turned into a draft because the data is stale still saves the draft, then exits 3 so the scheduled
    run goes red and the notify job opens an issue."""
    run, modes = _fake_run(monkeypatch, stale=True)
    assert run.main(["--mode", "send", "--out", str(tmp_path / "out"), "--root", str(tmp_path)]) == 3
    assert modes == ["draft"]
    assert "HELD" in capsys.readouterr().err


def test_draft_dry_run_and_fresh_send_stay_green(monkeypatch, tmp_path):
    run, modes = _fake_run(monkeypatch, stale=True)
    assert run.main(["--mode", "draft", "--out", str(tmp_path / "out"), "--root", str(tmp_path)]) == 0
    assert run.main(["--mode", "dry-run", "--out", str(tmp_path / "out"), "--root", str(tmp_path)]) == 0
    assert modes == ["draft"]
    run, modes = _fake_run(monkeypatch, stale=False)
    assert run.main(["--mode", "send", "--out", str(tmp_path / "out"), "--root", str(tmp_path)]) == 0
    assert modes == ["send"]


def test_empty_week_is_quiet_only_when_the_data_is_fresh(monkeypatch, tmp_path):
    """A week with no awards used to exit 0 before any freshness check; stale data now fails the run."""
    run, modes = _fake_run(monkeypatch, stale=True)
    monkeypatch.setattr(run.facts, "compute", lambda df, week, meta: {
        "lead": None, "largest": [], "withdrawn": [], "new_names": [], "flagged": [], "awards_in_week": 0,
        "new_names_total": 0, "near_names": [], "moves_all": [], "missing_weekdays": [],
        "week": "2026-11-16", "week_end": "2026-11-22"})
    args = ["--mode", "send", "--out", str(tmp_path / "out"), "--root", str(tmp_path)]
    assert run.main(args) == 3
    monkeypatch.setattr(run, "freshness", lambda f, meta: [])
    assert run.main(args) == 0
    assert modes == []


def test_sent_post_uses_the_sent_copy_on_a_rerun(monkeypatch, tmp_path):
    run, modes = _fake_run(monkeypatch, stale=False)
    got = {}
    monkeypatch.setattr(run.posts, "was_sent", lambda r: True)
    monkeypatch.setattr(run.posts, "sent_copy", lambda r, s, b: ("Sent subject", "Sent body", "2026-12-03T14:00:00Z"))
    monkeypatch.setattr(run.posts, "write_post", lambda root, tag, slug, week, s, b, **kw: got.update(s=s, b=b, kw=kw)
                        or tmp_path / "p.md")
    assert run.main(["--mode", "send", "--out", str(tmp_path / "out"), "--root", str(tmp_path)]) == 0
    assert got["s"] == "Sent subject" and got["b"] == "Sent body" and got["kw"] == {"sent_at": "2026-12-03T14:00:00Z"}


WEEK = {"week": "2026-11-16", "week_end": "2026-11-22"}


def test_unresolved_names_failed_articles_in_the_week_only():
    """An article the scrape still can't download, dated inside the week, is a reason (with its date and URL);
    one dated outside the week is not."""
    from digest import run
    inside = {"date": "2026-11-20", "url": ART, "kind": "unavailable", "error": "x"}
    outside = {"date": "2026-11-24", "url": ART.replace("nov-20", "nov-24"), "kind": "error", "error": "x"}
    reasons = run.unresolved(WEEK, _record([inside, outside]))
    assert len(reasons) == 1 and "2026-11-20" in reasons[0] and ART in reasons[0]
    assert run.unresolved(WEEK, _record([outside])) == []
    assert run.unresolved(WEEK, _record()) == []
    assert len(run.unresolved(WEEK, _record([{"date": None, "url": ART, "kind": "error"}]))) == 1


def test_unresolved_when_the_record_cannot_vouch_for_the_week():
    from digest import run
    assert run.unresolved(WEEK, None)                                     # no record at all
    assert run.unresolved(WEEK, _record(hours_ago=run.MAX_AGE_HOURS + 1))   # scrape hasn't finished a run since
    assert run.unresolved(WEEK, _record(window_start="2026-11-18"))       # window didn't reach the Monday
    assert run.unresolved(WEEK, _record(listing_complete=False))          # listing stopped early


def test_failed_download_in_week_holds_send(monkeypatch, tmp_path, capsys):
    """Fresh data but an article in the week still failing: the send becomes a draft, the run exits 3 and the log
    names the article. A draft or dry run with the same record stays green and only warns."""
    rec = _record([{"date": "2026-11-20", "url": ART, "kind": "unavailable", "error": "x"}])
    run, modes = _fake_run(monkeypatch, stale=False, record=rec)
    assert run.main(["--mode", "send", "--out", str(tmp_path / "out"), "--root", str(tmp_path)]) == 3
    assert modes == ["draft"]
    err = capsys.readouterr().err
    assert "HELD" in err and ART in err and "2026-11-20" in err
    run, modes = _fake_run(monkeypatch, stale=False, record=rec)
    assert run.main(["--mode", "draft", "--out", str(tmp_path / "out"), "--root", str(tmp_path)]) == 0
    assert run.main(["--mode", "dry-run", "--out", str(tmp_path / "out"), "--root", str(tmp_path)]) == 0
    assert modes == ["draft"]
    err = capsys.readouterr().err
    assert "UNRESOLVED DOWNLOADS" in err and ART in err and "HELD" not in err


def test_weekly_workflow_uses_topic_mail():
    """The send step and the failure notice come from topic-mail at the pinned commit: the send-mode action (a held
    send exits 3 and fails the step) and the notify workflow, which opens an issue when the run fails or is
    cancelled, but only for scheduled runs and real dispatches, never for example or dry-run dispatches."""
    import yaml
    pin = sha = "afd5ffc1268f0646b2521dcafe2fdf4045a1b34c"
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "weekly_email.yml").read_text())
    step = next(s for s in wf["jobs"]["email"]["steps"] if s.get("name") == "Build the week")
    assert step["uses"] == f"abigailhaddad/topic-mail/.github/actions/send-mode@{sha}"
    assert step["env"] == {"WEEK": "${{ inputs.week }}"} and "${{" not in step["with"]["run"]
    assert step["with"]["send-enabled"] == "${{ vars.SEND_ENABLED }}"
    job = wf["jobs"]["notify"]
    assert job["needs"] == "email" and job["if"] == "always()"
    assert job["uses"] == f"abigailhaddad/topic-mail/.github/workflows/notify.yml@{sha}"
    assert job["permissions"] == {"issues": "write"}
    assert job["with"] == {"result": "${{ needs.email.result }}", "title": "DoD weekly email run failed",
                           "example": "${{ inputs.example == true }}", "mode": "${{ inputs.mode || '' }}",
                           "scheduled": "${{ inputs.scheduled == true }}"}
    assert wf["permissions"] == {"contents": "write"}   # the email job keeps its permission
    assert f"topic-mail@{pin}" in (ROOT / "requirements-digest.txt").read_text()


def test_a_scheduled_dispatch_acts_as_the_scheduled_run():
    """The newsletter-cron Worker (abigailhaddad/topic-mail cron-trigger/) starts the Thursday email with a dispatch,
    scheduled: true, because GitHub's schedule fired hours late or not at all. send-mode gives it the scheduled run's
    arguments and notify treats it as a real run. The daily scrape has no inputs: a dispatch is already identical."""
    import yaml
    text = (ROOT / ".github" / "workflows" / "weekly_email.yml").read_text()
    wf = yaml.safe_load(text)
    assert wf[True]["workflow_dispatch"]["inputs"]["scheduled"] == {
        "description": "Act as the scheduled run (used by the newsletter-cron Worker)", "type": "boolean", "default": False}
    step = next(s for s in wf["jobs"]["email"]["steps"] if s.get("name") == "Build the week")
    assert step["with"]["scheduled"] == "${{ inputs.scheduled }}"
    assert "event_name" not in text and "github.event.schedule" not in text
    daily = (ROOT / ".github" / "workflows" / "daily.yml").read_text()
    assert yaml.safe_load(daily)[True]["workflow_dispatch"] == {}
    assert "event_name" not in daily and "github.event.schedule" not in daily and "inputs." not in daily
    # only the Worker schedules: no GitHub schedule on either workflow
    assert set(wf[True]) == {"workflow_dispatch"} and set(yaml.safe_load(daily)[True]) == {"workflow_dispatch"}


# A quote is never cut inside a statutory or regulatory citation (posted Nov 16 edition: "... under the authority of
# 10 U.S. …", Crowley Government Services, Nov 20, 2026).
CROWLEY = ("This contract was not competitively procured, the contract was prepared under the authority of 10 U.S. Code "
           "3204(a)(1), as implemented by Revolutionary Federal Acquisition Regulation Overhaul 6.103-1, Only One "
           "Responsible Source and No Other Supplies or Services Will Satisfy Agency Requirements. Military Sealift "
           "Command, Norfolk, Virginia, is the contracting activity.")


def test_flag_quote_runs_to_the_end_of_a_citation():
    assert parse.flags(CROWLEY) == [("not competed", "This contract was not competitively procured, the contract was "
                                     "prepared under the authority of 10 U.S. Code 3204(a)(1) …")]


def test_cut_bounds_citations_both_ends_and_dangling_words():
    tail = " and more words follow here and then a great many further words keep going on and on to the end"
    w = ("a b c d e f g h i j k under 10 U.S. Code 3204 (c)(1)" + tail).split()
    assert parse.cut_bounds(w, 0, 14) == (0, 17)                     # "10 U.S." -> "... 3204 (c)(1)"
    w2 = ("as stated in Federal Acquisition Regulation 6.302-1(a)(2)(iii) and the rest of it goes on for a good many "
          "more words past any window").split()
    assert parse.cut_bounds(w2, 0, 4) == (0, 7)                      # "in Federal" -> "... 6.302-1(a)(2)(iii)"
    assert parse.cut_bounds(w2, 5, 12)[0] == 3                       # a start inside the citation moves to its start
    w3 = ("prepared under the authority of the statute and then much more that keeps on going for a good many "
          "words").split()
    assert parse.cut_bounds(w3, 0, 5) == (0, 4)                      # "...the authority of" -> "...the authority"
    w4 = "see contract No. N00024 for details and more words here and a good many more after that".split()
    assert parse.cut_bounds(w4, 0, 3) == (0, 2)                      # never ends on "No."
    long = ("prepared under " + "Federal Acquisition Regulation 6.302-1(a)(2)(iii) " + " ".join(["x"] * 12)).split()
    assert parse.cut_bounds(long, 0, 3)[1] == 6                      # citation of 4 words: extended
    assert parse.sentence_around(CROWLEY, 0, 10, max_words=16).endswith("3204(a)(1) …")


# Edition of Nov 16, 2026: "... 10 U.S. Code 3204(a) (4), International …" ran past the citation into the next word.
RAYTHEON = ("Raytheon Co., Tucson, Arizona, is awarded a $120,336,322 firm-fixed-price contract modification (P00002) to a "
            "previously awarded contract (N0002426C5403). The contract being modified was not competitively procured in "
            "accordance with 10 U.S. Code 3204(a) (4), International Agreement. Portfolio Acquisition Executive (PAE) "
            "Munitions, Washington, D.C., is the contracting activity.")


def test_cut_one_to_three_words_past_a_citation_ends_at_the_citation():
    # the sentence ends two words later, so the quote runs to its end (and the display tidies the citation)
    assert parse.flags(RAYTHEON) == [("not competed", "… contract being modified was not competitively procured in "
                                      "accordance with 10 U.S. Code 3204(a) (4), International Agreement.")]
    assert render._quote(parse.flags(RAYTHEON)[0][1]).endswith("3204(a)(4), International Agreement.”")
    w = ("not procured under 10 U.S. Code 3204(a)(1) and was previously synopsized here today and then many more words "
         "go on past the end of any sensible window").split()
    assert parse.cut_bounds(w, 0, 8) == (0, 7)       # "... 3204(a)(1) and" -> "... 3204(a)(1)"
    assert parse.cut_bounds(w, 0, 10) == (0, 7)      # three words past: still back to the citation
    assert parse.cut_bounds(w, 0, 11) == (0, 7)      # four words past: back to the citation end, the last clause break


# Edition of Nov 16, 2026: these lines ended at "announced value of a contract" with nothing about what was bought.
MEHRS = ("Mehrs Global LLC, Winter Springs, Florida (HTC71127DE117), was awarded a $26,975,174 firm-fixed-price, "
         "indefinite-delivery/indefinite-quantity contract. This contract provides stevedoring and related terminal "
         "services at the Ports Authority Guam and Naval Base Guam, Guam. The base period of performance is from Dec. 1, "
         "2026, through Nov. 30, 2031.")
FIREHAWK = ("Firehawk Aerospace Inc.,* Addison, Texas, was awarded a $14,549,604 firm-fixed-price contract to mature "
            "thermoplastic-based base bleed propulsion technology. Bids were solicited via the internet with one received.")
CORPS = ("Gore Builders LLC, Gore, Oklahoma, was awarded a firm-fixed-price contract for the Tenkiller Ferry Spillway Gate "
         "Repair project. The amount of this action is $19,642,700. Bids were solicited via the internet with two received.")
APRON = ("Acme Paving Inc., Minot, North Dakota, was awarded a $22,299,207 firm-fixed-price contract to repair Mass "
         "Parking Apron Section V. Bids were solicited via the internet with six received.")
NOTHING = ("Bigger Widgets Inc., Ohio, was awarded a $50,000,000 modification (P00015) to a previously awarded contract "
           "(N0001923D0011). This modification increases the contract ceiling. Work will be performed in Ohio.")


@pytest.mark.parametrize("text,want", [
    (MEHRS, ("this", "This contract provides stevedoring and related terminal services")),
    (FIREHAWK, ("to", "to mature thermoplastic-based base bleed propulsion technology")),
    (CORPS, ("for", "the Tenkiller Ferry Spillway Gate Repair project")),
    (APRON, ("to", "to repair Mass Parking Apron Section V")),       # "V." ends the clause, not "the internet"
    (MULTI, ("for", "advanced propulsion enterprise work")),
    (NOTHING, None),
    ("Heidrick and Struggles International Inc. has been awarded a contract with a ceiling of $75,000,000. The purpose "
     "of this contract is to find the best private sector leaders. Work will be performed in Virginia.",
     ("this", "The purpose of this contract is to find the best private sector leaders")),
])
def test_purpose_clause(text, want):
    assert parse.purpose_clause(text, parse.headline(text)["end"]) == want


def test_new_name_lines_say_what_is_bought_or_that_the_text_does_not():
    rows = [("2026-11-19", "U.S. TRANSPORTATION COMMAND", "Mehrs Global LLC", MEHRS),
            ("2026-11-20", "ARMY", "Firehawk Aerospace Inc.", FIREHAWK),
            ("2026-11-20", "NAVY", "Bigger Widgets Inc.", NOTHING)] + \
           [("2026-11-18", "ARMY", f"Larger Firm {'ABCDE'[i]} Inc.", f"Larger Firm {'ABCDE'[i]} Inc., Ohio, was awarded a "
             f"${9 - i}00,000,000 contract for things and stuff.") for i in range(5)]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    lines = {a["company"]: render.t("new_name_line", who="", agency="", amount="", link="",
                                    what=render._what(a, phrase=False)) for a in f["new_names"]}
    assert "announced value of a contract: “This contract provides stevedoring and related terminal services”" \
        in lines["Mehrs Global LLC"]
    assert "announced value of a contract, “to mature thermoplastic-based base bleed propulsion technology”" \
        in lines["Firehawk Aerospace Inc."]
    assert "announced value of a modification; the announcement doesn't say what it buys next to the figure" \
        in lines["Bigger Widgets Inc."]
    trousers = dict(f["new_names"][0], purpose="trousers", purpose_form="for")   # one word is still what it buys
    assert render._what(trousers, phrase=False).endswith(", “for trousers”")
    subj, body = render.subject(f), render.body(f)
    assert render.check(f, subj, body) == []


def test_two_company_names_are_joined_with_and():
    assert render.company_name("Lockheed Martin Corp., Lockheed Martin Aeronautics Co.") == \
        "Lockheed Martin Corp. and Lockheed Martin Aeronautics Co."
    assert render.company_name("L3 Harris Technologies Inc., Interstate Electronics Corp.") == \
        "L3 Harris Technologies Inc. and Interstate Electronics Corp."
    for same in ("Rockwell Collins Inc., Government Systems", "Weeks Marine, Inc.", "Schuyler Line Navigation Co., LLC",
                 "Foster-Miller Inc., doing business as QinetiQ North America",
                 "RTX Corp., Pratt & Whitney, and Pratt & Whitney Military Engines",
                 "Boeing Defense, Space & Security, a division of The Boeing Co."):
        assert render.company_name(same) == same
    assert render.who({"company": "Lockheed Martin Corp., Lockheed Martin Aeronautics Co.", "multi": False,
                       "opening": None, "place": None}) == "**Lockheed Martin Corp. and Lockheed Martin Aeronautics Co.**"


def test_moves_heading_and_line_in_plain_words():
    assert render.t("heading_moves") == "Biggest moves by service or agency"
    line = render.t("move_line", agency="Defense Logistics Agency", total="$1 billion", median="$2 billion")
    assert "first-listed" not in line and "the first dollar figure in each award, added up" in line


# Example edition of Nov 16, 2026 (rebuilt): quotes stopped mid-phrase.
DRAPER = ("No funds will expire at the end of the current fiscal year. This contract is awarded as a sole-source "
          "acquisition pursuant to 10 U.S. Code 2304(c)(1) and was previously synopsized on the System for Award "
          "Management (SAM.gov) online portal. Portfolio Acquisition Executive Strategic Systems Programs, Washington, "
          "D.C., is the contracting activity.")
RESEN = ("3ReSen LLC, Mechanicsville, Virginia (N6600127D0010), and Zolon TTS LLC, Manassas, Virginia (N6600127D0056), "
         "are awarded a combined $34,300,000 cost-plus-fixed-fee, multiple-award contract for operational exercise "
         "design and construction, operations and requirements analysis, concept formulation and development, "
         "feasibility demonstrations, and operational and technical support. This includes efforts to analyze.")


def test_quotes_end_at_a_sentence_or_clause_end_not_mid_phrase():
    q = parse.flags(DRAPER)[0][1]    # the sentence end is 9 words on: back to the citation, dropping "and was ..."
    assert q == "… is awarded as a sole-source acquisition pursuant to 10 U.S. Code 2304(c)(1) …"
    p = parse.purpose(RESEN, parse.headline(RESEN)["end"])
    assert p == ("operational exercise design and construction, operations and requirements analysis, concept "
                 "formulation and development, feasibility demonstrations, and operational and technical support")
    # far from the end: back to the last comma, never inside a list item
    long = RESEN.replace("technical support.", "technical support of many kinds across a great many sites and "
                         "commands and offices worldwide.")
    assert parse.purpose(long, parse.headline(long)["end"]) == \
        "operational exercise design and construction, operations and requirements analysis …"
    # a far sentence end backs off to the last comma or citation end in the window's back half
    w = ("the agency used 10 U.S. Code 3204(a)(1) and was previously synopsized on the System for Award Management "
         "online portal for the period of performance listed in the contract").split()
    assert parse.cut_bounds(w, 0, 11) == (0, 7)      # "... 3204(a)(1)", not "... and was previously synopsized"


def test_quotes_never_end_on_a_dangling_preposition_or_participle():
    w = ("alteration and related demolition of existing infrastructure within the installation boundary and then a "
         "great many more words").split()
    lo, hi = parse.cut_bounds(w, 0, 7)
    assert w[hi - 1] == "infrastructure"


def test_displayed_citation_subsections_have_no_space_and_still_pass_the_check():
    assert parse.tidy_citation("10 U.S. Code 3204(a) (4), International") == "10 U.S. Code 3204(a)(4), International"
    assert parse.tidy_citation("FAR 6.302-1(a) (2) (iii)") == "FAR 6.302-1(a)(2)(iii)"
    assert parse.tidy_citation("10 U.S. Code 3204 (a) (3) (Industrial Mobilization)") == \
        "10 U.S. Code 3204 (a)(3) (Industrial Mobilization)"
    assert parse.tidy_citation("Navy (Japan) (FMS) and 3204 (a)(1)") == "Navy (Japan) (FMS) and 3204 (a)(1)"
    rows = [("2026-11-19", "NAVY", "Raytheon Co.", RAYTHEON.replace("$120,336,322", "$120,336,322") +
             " This contract was a sole-source acquisition.")]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    body = render.body(f)
    assert render.check(f, render.subject(f), body) == []


# ---- the subject (2026-11-30): topic name + the top item, short; no date ----

def test_subject_names_the_top_award_and_no_date():
    rows = [("2026-11-20", "NAVY", "Lockheed Martin Corp.", LETTER)]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    subj, body = render.subject(f), render.body(f)
    assert subj == f"{TOPIC}: $1.5 billion maximum from the Navy"   # with the company it would be 87 characters
    assert len(subj) <= render.SUBJECT_MAX_CHARS
    assert "2026" not in subj and "Nov" not in subj and "week" not in subj
    assert render.check(f, subj, body) == []


def test_subject_drops_parts_to_fit_never_a_ragged_cut():
    rows = [("2026-11-20", "NAVY", "V2X Inc.", LETTER.replace("Lockheed Martin Corp.", "V2X Inc."))]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    assert render.subject(f) == f"{TOPIC}: $1.5 billion maximum to V2X Inc."
    rows = [("2026-11-20", "DEFENSE LOGISTICS AGENCY", "A Very Long Company Name Holdings International LLC", LETTER)]
    f = facts.compute(_df(rows), dt.date(2026, 11, 16))
    subj = render.subject(f)
    assert subj == f"{TOPIC}: $1.5 billion maximum"   # whole parts dropped, never a name cut in half
    assert "…" not in subj and len(subj) <= render.SUBJECT_MAX_CHARS


def test_cut_at_word_no_ellipsis_no_dangling_word():
    assert render.cut_at_word("one two three", 13) == "one two three"
    assert render.cut_at_word("one two three", 9) == "one two"        # never "one two th"
    assert render.cut_at_word("one two three", 7) == "one two"        # cut falls on the space
    assert render.cut_at_word("award to the Navy for ships", 16) == "award"   # not "award to the"
    assert render.cut_at_word("$5 million, from the Navy", 12) == "$5 million"
    assert "…" not in render.cut_at_word("a b c d e f g h i j", 5)


def test_subject_without_a_top_item():
    f = {"lead": None}
    assert render.subject(f) == f"{TOPIC}: no contract awards announced this week"


def test_subject_checks():
    top = "The largest award announced this week: $1.5 billion ceiling from the Navy ([Nov. 20 announcement](x))."
    ok = f"{TOPIC}: $1.5 billion ceiling from the Navy"
    assert render.subject_problems(ok, top) == []
    assert any("date in subject" in p for p in render.subject_problems(f"{TOPIC}: week of Nov. 20", top))
    assert any("date in subject" in p for p in render.subject_problems(f"{TOPIC}: November 16–22, 2026", top))
    assert any("not in the top item" in p for p in render.subject_problems(f"{TOPIC}: $2.5 billion ceiling", top))
    assert any("not in the top item" in p for p in render.subject_problems(f"{TOPIC}: 7 ceilings", top))
    assert any("longer than" in p for p in render.subject_problems(ok + " and a great deal more words here", top))
    # words that only start like a month ("Marine 2", "Decision 5") are not dates; a year passes only if the top
    # item shows it
    assert render.subject_problems(f"{TOPIC}: Marine 2 Decision 5", "Marine 2 Decision 5") == []
    assert any("not in the top item" in p for p in render.subject_problems(f"{TOPIC}: 2026 award", top))


def _awards(n: int) -> list[tuple]:
    """n sole-source Navy awards this week to companies no earlier paragraph names, largest first."""
    return [("2026-11-18", "NAVY", f"Zyx{chr(97 + i)} Widgets LLC", f"Zyx{chr(97 + i)} Widgets LLC, Norfolk, Virginia, "
             f"is awarded a ${100 - i},000,000 contract for spare parts. This contract was not competitively procured.")
            for i in range(n)] + [("2025-01-06", "ARMY", "Old Co Inc.", "Old Co Inc. was awarded a $1,000,000 "
                                   "contract for things.")]


def test_capped_sections_say_how_many_were_left_out():
    # 16 awards: the top item and 4 largest, then 5 of the 11 other new names, then 5 of the 6 left sole-source.
    f = facts.compute(_df(_awards(16)), dt.date(2026, 11, 16))
    assert f["cut"] == {"largest": 11, "new_names": 6, "moves": 0, "flagged": 1}
    body = render.body(f)
    assert render.check(f, render.subject(f), body) == []
    assert "5 of 16 awards with a dollar figure this week, counting the top item; 11 smaller not in this list." in body
    assert "5 of 11 shown; 6 more not listed." in body
    assert "5 of 6 shown; 1 more not listed." in body
    # every section whose cap cut something has its note right under its list, and the numbers add up
    for sec, n in f["cut"].items():
        if n:
            assert render.more_line(f, sec) in body and f" {n} " in render.more_line(f, sec)


def test_no_cut_note_when_everything_fits():
    f = facts.compute(_df(_awards(3)), dt.date(2026, 11, 16))
    assert f["cut"] == {"largest": 0, "new_names": 0, "moves": 0, "flagged": 0}
    body = render.body(f)
    assert "shown;" not in body and "not in this list" not in body
    assert all(render.more_line(f, s) is None for s in f["cut"])


def test_cut_note_for_moves_and_a_withdrawn_top_item():
    f = {"lead": {"withdrawn": True}, "largest": [{}] * 4, "moves": [{}] * 2,
         "cut": {"largest": 7, "moves": 3, "new_names": 0, "flagged": 0}}
    assert render.more_line(f, "moves") == "2 of 5 shown; 3 more not listed."
    assert render.more_line(f, "largest") == ("4 of 11 awards with a dollar figure this week that weren't withdrawn; "
                                              "7 smaller not in this list.")


# The real Walsh Federal paragraph (war.gov, Nov. 30, 2026), trimmed after the figure's sentence. The phrase around the
# figure starts after "maximum combined", so the label has to come from the sentence.
WALSH = ("Walsh Federal LLC, Chicago, Illinois (N6247027D0004); The Whiting-Turner Contracting Co., Towson, Maryland "
         "(N6247027D0005); Consigli Construction Co. Inc., Milford, Massachusetts (N6247027D0006); ECC Atlantic "
         "Construction LLC, Burlingame, California (N6247027D0007); Alberici Constructors Inc., St. Louis, Missouri "
         "(N6247027D0008); Methuen-MEB-Traylor JV, Plaistow, New Hampshire (N6247027D0009); Skanska MACC JV, East "
         "Elmhurst, New York (N6247027D0010); CMS-Michels Civil Constructors JV LLC, Brownsville, Wisconsin "
         "(N6247027D0011); and MACC Atlantic Constructors, Omaha, Nebraska (N6247027D0012), are each awarded an "
         "indefinite-delivery/indefinite-quantity, multiple award design-build/design-bid-build contract. This contract "
         "provides for new construction, renovation, alteration, and repair for large general, industrial, and "
         "waterfront construction projects in support of the Shipyard Infrastructure Optimization Program. The maximum "
         "combined dollar value, including the base period of three years and two one-year option periods, for all nine "
         "contracts is $4,000,000,000. MACC Atlantic Constructors is being awarded the seed project, task order "
         "N6247027F0016, at $29,084,159 for B60 Nuclear Containments Production Facility at Portsmouth Naval Shipyard, "
         "Kittery, Maine.")


def test_kind_reads_the_sentence_around_the_figure_not_only_the_phrase():
    h = parse.headline(WALSH)
    assert h["amount"] == 4e9
    assert h["kind"] == "announced combined ceiling of a contract"
    # "multiple-award" in the figure's sentence, with no "combined" before it
    t = "Acme Inc., Reston, Virginia, and Beta LLC, Reston, Virginia, were awarded a $900,000,000 multiple-award contract for tents."
    assert parse.headline(t)["kind"] == "announced combined value of a contract"
    # a single award is unchanged
    assert parse.headline(MOD)["kind"] == "announced value of a modification"


def test_awards_without_a_dollar_figure_are_counted_in_the_email():
    week = dt.date(2026, 11, 30)
    none = "Bath Iron Works Corp., Bath, Maine, is awarded a cost-only modification to a previously awarded contract (N00024-20-C-2300) for ship support."
    rows = [("2026-11-30", "NAVY", "Walsh Federal LLC", WALSH), ("2026-12-01", "NAVY", "Bath Iron Works Corp.", none)]
    f = facts.compute(_df(rows), week)
    assert len(f["no_amount"]) == 1
    assert "1 announcement this week gave no dollar figure" in render.body(f)
    rows.append(("2026-12-02", "NAVY", "Bath Iron Works Corp.", none.replace("2300", "2301")))
    f = facts.compute(_df(rows), week)
    assert "2 announcements this week gave no dollar figure" in render.body(f)
    f = facts.compute(_df(rows[:1]), week)
    assert "no dollar figure" not in render.body(f)


ADS = ("Atlantic Diving Supply Inc.,* doing business as ADS, Virginia Beach, Virginia (SPE5B1-27-D-0003, $524,000,000); "
       "Culmen International LLC,* Alexandria, Virginia (SPE5B1-27-D-0001, $125,000,000); and Culmen International "
       "LLC,* Alexandria, Virginia (SPE5B1-27-D-0002, $116,000,000), have each been awarded a firm-fixed-price, "
       "indefinite-delivery/indefinite-quantity contract under solicitation SPE5B1-25-R-0002 for facilities "
       "maintenance, repair and operations supplies. This was a competitive acquisition with 22 responses received.")


def test_one_companys_own_figure_among_several_is_labeled_as_its_own():
    """war.gov, Dec. 1, 2026 (DLA): the first figure is ADS's own contract, one of three listed. It used to be quoted
    as the bare "$524,000,000" and read as a combined award to "ADS and others"."""
    h = parse.headline(ADS)
    assert h["amount"] == 524_000_000 and h["listed"] == 3 and h["listed_total"] == 765_000_000
    assert h["kind"] == "announced value of this company's contract"
    assert h["phrase"] == ("Atlantic Diving Supply Inc.,* doing business as ADS, Virginia Beach, Virginia "
                           "(SPE5B1-27-D-0003, $524,000,000)")
    assert h["phrase"] in ADS
    a = {"kind": h["kind"], "listed": 3, "listed_total": 765_000_000.0, "multi": True}
    assert render._kind_words(a).endswith("one of 3 contracts the announcement lists, $765 million in all")
    assert render._combined(a) == "" and render._combined({**a, "listed": None}) != ""


def test_a_single_parenthetical_figure_is_not_a_list():
    one = ("Acme Corp., Dayton, Ohio (SPE5B1-27-D-0003, $24,000,000), has been awarded a firm-fixed-price contract "
           "for widgets.")
    assert not parse.headline(one).get("listed")


def test_small_business_mark_is_dropped_mid_name_too():
    assert render.company_name("Atlantic Diving Supply Inc.,* doing business as ADS") == \
        "Atlantic Diving Supply Inc., doing business as ADS"
    assert render.company_name("Petro Star Inc.*") == "Petro Star Inc."


def test_figure_kinds_are_in_plain_words_in_the_email():
    """Dec 21, 2026 review: "announced combined ceiling of a contract", "an undefinitized action" and the heading
    "Sole-source, not competed or undefinitized, as the text says" lose a reader. parse keeps its words; the email
    says them plainly."""
    assert render.plain_kind("announced combined ceiling of a contract") == "announced combined maximum value of a contract"
    assert render.plain_kind("announced ceiling of an order") == "announced maximum value of an order"
    assert render.plain_kind("announced value of an undefinitized action") == \
        "announced value of an action started before its terms or price were agreed (undefinitized)"
    assert render.plain_kind("announced value of a modification") == "announced value of a modification"
    assert "Sole-source" not in render.t("heading_flagged") and "as the text says" not in render.t("heading_flagged")
