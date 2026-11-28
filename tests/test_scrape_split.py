"""Award paragraphs that war.gov puts in one <p>, separated only by <br>s, become one row each (scrape.block_units).

Before 2026-11 the whole <p> was one row: on Sept. 30, 2026 the $461.9M L3Harris award sat inside the ACMT row,
with 17 more Air Force awards. The fixtures are that article's real AIR FORCE section. No network.
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import scrape  # noqa: E402
import split_merged_rows as smr  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
URL = "https://www.war.gov/News/Contracts/Contract/Article/4615442/contracts-for-sept-30-2026/"


def sept30_paras():
    return json.loads((FIX / "contracts-for-sept-30-2026-air-force.json").read_text())


def test_sept30_2026_air_force_block_is_19_rows():
    paras = sept30_paras()
    rows = scrape.rows_from_paras(paras, URL, "Contracts for Sept. 30, 2026", set(scrape.SEED_AGENCIES))
    assert len(rows) == 19
    assert {r["agency"] for r in rows} == {"AIR FORCE"}
    assert [r["row_index"] for r in rows] == list(range(19))
    assert rows[0]["text"].startswith("ACMT Inc., Manchester, Connecticut (FA8121-26-D-B005);")
    assert rows[0]["text"].endswith("Tinker Air Force Base, Oklahoma, is the contracting activity.")
    assert rows[1]["text"].startswith("L3Harris, Greenville, Texas, was awarded a $461,908,308 firm-fixed-price")
    # Nothing lost or added: the rows run together are the block's text.
    assert " ".join(r["text"] for r in rows) == paras[1]["text"]


def test_old_reading_of_the_same_block_was_one_row():
    flat = [dict(p, lines=[p["text"]]) for p in sept30_paras()]
    rows = scrape.rows_from_paras(flat, URL, "", set(scrape.SEED_AGENCIES))
    assert len(rows) == 1 and "L3Harris, Greenville, Texas" in rows[0]["text"]


def test_paras_js_keeps_br_as_lines():
    """PARAS_JS on the saved HTML gives the fixture's lines. Needs a browser; skipped where none is installed
    (the daily workflow runs tests before installing one)."""
    sync_api = pytest.importorskip("playwright.sync_api")
    html = (FIX / "contracts-for-sept-30-2026-air-force.html").read_text()
    with sync_api.sync_playwright() as pw:
        browser = None
        for kw in ({}, {"channel": "chrome"}):
            try:
                browser = pw.chromium.launch(headless=True, **kw)
                break
            except Exception:
                continue
        if browser is None:
            pytest.skip("no browser available")
        page = browser.new_context(java_script_enabled=False).new_page()
        page.set_content('<div class="body">' + html + "</div>")
        paras = page.evaluate(scrape.PARAS_JS)
        browser.close()
    assert paras == sept30_paras()


# Real lines from other articles, trimmed after the part the rule reads.
NAVY_END = ("Raytheon Co., Tucson, Arizona, is being awarded a $303,749,820 firm-fixed-price contract for the procurement "
            "of 214 Tomahawk Block IV All-Up-Round vertical launch system missiles and spares. The Naval Air Systems "
            "Command, Patuxent River, Maryland, is the contracting activity (N00019-17-C-0034).")
ARMY_1 = ("AECOM Technical Services Inc, Glen Allen, Virginia (W912DY-17-D-0002); CB&I Federal Services, Baton Rouge, "
          "Louisiana (W912DY-17-D-0003), will share in a $240,000,000 firm-fixed-price contract.")
WRAPPED = ["Detyens Shipyards Inc.,* North Charleston, South Carolina, is awarded a $20,580,213 firm-fixed-price contract "
           "(N3220524C4100) for a 105-calendar day shipyard availability for the",
           "regular overhaul and dry-docking availability of Military Sealift Command’s fleet replenishment",
           "oiler USNS Joshua Humphreys (T-AO 188). Work will be performed in North Charleston, South Carolina,",
           "beginning May 20, 2024. Military Sealift Command, Norfolk, Virginia, is the contracting activity (N3220524C4100)."]


def test_header_and_legend_lines_inside_a_block():
    # Contracts for Dec. 28, 2016: the NAVY section's last <p> also held the ARMY header and the first Army award.
    paras = [{"text": "NAVY", "lines": ["NAVY"], "isHeader": True, "isNote": False},
             {"text": " ".join([NAVY_END, "ARMY", ARMY_1, "*Small business"]),
              "lines": [NAVY_END, "ARMY", ARMY_1, "*Small business"], "isHeader": False, "isNote": False}]
    rows = scrape.rows_from_paras(paras, URL, "", set(scrape.SEED_AGENCIES))
    assert [(r["agency"], r["text"]) for r in rows] == [("NAVY", NAVY_END), ("ARMY", ARMY_1)]


def test_line_broken_mid_sentence_stays_one_row():
    # Contracts for May 2024 (article 3716593): one award with <br>s in the middle of sentences.
    assert scrape.block_units(WRAPPED, set()) == [("text", " ".join(WRAPPED))]


def test_trailing_lines_stay_with_their_award():
    lines = [NAVY_END, "Awarded Sept. 15, 2017.", "The information contained in the announcement is unclassified."]
    assert scrape.block_units(lines, set()) == [("text", " ".join(lines))]


def test_correction_line_is_its_own_row():
    corr = ("CORRECTION: The contract announced on Sept. 30, 2025, for Colt Builders and Weil Construction JV LLC, "
            "Des Moines, New Mexico, for $23,631,758 was announced with an incorrect contracting activity.")
    assert scrape.block_units([NAVY_END, corr], set()) == [("text", NAVY_END), ("text", corr)]


def test_multi_awardee_paragraph_stays_one_row():
    # "X; Y and Z ... will share" is one award paragraph, one <p>, no <br>.
    assert scrape.block_units([ARMY_1], set()) == [("text", ARMY_1)]


def test_split_map_round_trip():
    """scripts/split_merged_rows.py: map entry from a published row, apply, check."""
    paras = sept30_paras()
    text = paras[1]["text"]
    old = pd.DataFrame({"date": ["2026-09-30"] * 3, "agency": ["NAVY", "AIR FORCE", "ARMY"],
                        "text": ["a navy award.", text, "an army award."], "link": [URL] * 3,
                        "article_title": [""] * 3, "row_index": [0, 1, 2], "scraped_at": ["t"] * 3,
                        "company": [None] * 3, "place": [None] * 3})
    rows = scrape.rows_from_paras(paras, URL, "", set(scrape.SEED_AGENCIES))
    entry = smr.make_entry(old.iloc[1], [r["text"] for r in rows], [r["agency"] for r in rows])
    new, problems = smr.apply_map(old, [entry])
    assert problems == [] and smr.check(old, new, [entry]) == []
    assert len(new) == 21 and list(new.row_index) == list(range(21))
    assert new.text.iloc[2].startswith("L3Harris") and new.company.iloc[2] == "L3Harris"
    assert new.text.iloc[20] == "an army award."
    # A row whose text changed since the map was built is refused.
    changed = old.copy()
    changed.loc[1, "text"] = text + " "
    assert smr.apply_map(changed, [entry])[1]


def test_contracting_activity_line_stays_with_its_award():
    # Contracts for Feb. 28, 2025: the contracting-activity sentence on its own line after an UPDATE paragraph.
    upd = ("UPDATE: Ratcliff Construction Inc., Orange Park, Florida (N6945025D0021), has been added to the "
           "multiple-award contract for construction projects at Naval Station Guantanamo Bay, Cuba.")
    act = "Naval Facilities Engineering Systems Command Southeast, Jacksonville, Florida, is the contracting activity."
    assert scrape.block_units([upd, act], set()) == [("text", upd + " " + act)]


def test_place_lookalike_without_award_verb_stays():
    # Contracts for Sept. 20, 2019: "U.S., Europe, Guam" reads like "Company, City, State".
    line = "Current and future work will be performed throughout the U.S., Europe, Guam, Korea and Japan."
    assert scrape.block_units([NAVY_END, line], set()) == [("text", NAVY_END + " " + line)]


def test_awardee_list_one_per_line_stays_one_row():
    # Contracts for July 2, 2020: one multiple-award paragraph; the first awardee's line ends with ";".
    lines = ["New Market Veterans,* New York, New York (SPE1C1-20-D-1296, $15,061,167);",
             "Big Apple Visual Group,* New York, New York (SPE1C1-20-D-1294, $14,604,768); and Hilo Enterprises,* "
             "McLean, Virginia (SPE1C1-20-D-1295, $13,235,571), have each been awarded a maximum firm-fixed-price, "
             "indefinite-quantity contract under solicitation SPE1C1-20-R-0102 for surgical masks."]
    assert scrape.block_units(lines, set()) == [("text", " ".join(lines))]


def test_legend_lines_are_dropped():
    lines = [NAVY_END, "*Small business", "* *Women-owned small business",
             "***Small Business Administration Certified 8(a) Small Disadvantaged Business/Native American Owned Contractor"]
    assert [u for u in scrape.block_units(lines, set()) if u[0] == "text"] == [("text", NAVY_END)]
    # A starred note that isn't the legend is kept.
    note = "* This contract contains updated/corrected information from the original announcement."
    assert scrape.block_units([NAVY_END, note], set()) == [("text", NAVY_END + " " + note)]
