"""A second, independent computation of one week's email numbers, in DuckDB SQL over the parquet files. Shares
no code with digest/: its own dollar regex, its own correction filter, its own name search.

    python checks/independent_check.py --parquet 'path/to/data/*.parquet' --week 2026-11-16 --facts out/2026-11-16_facts.json

Prints each comparison and exits 1 if any disagrees. Differences it can't settle on its own (an agency header
spelling the digest maps and this doesn't) are printed for a person to look at.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

import duckdb

TAG = r"^\W*(?i)(correction|corection|correcton|update|udpate|note)\s*:"
FIRST_DOLLAR = r"\$\s?([0-9]{1,3}(?:,\s?[0-9]{3})+|[0-9]+)"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parquet", required=True)
    ap.add_argument("--week", required=True)
    ap.add_argument("--facts", required=True)
    a = ap.parse_args()
    f = json.load(open(a.facts))
    ws = dt.date.fromisoformat(a.week)
    we = ws + dt.timedelta(days=6)
    first = ws - dt.timedelta(weeks=8)
    con = duckdb.connect()
    con.execute(f"create view t as select * from read_parquet('{a.parquet}')")
    # Rows holding several award paragraphs run together are cut after each "... is the contracting activity (ID)."
    # sentence; pieces with no dollar figure are dropped.
    con.execute(r"""create view pieces as select date, agency, company, link, row_index, piece_no, piece as text from (
        select *, unnest(string_split(regexp_replace(coalesce(text, ''),
            '(?i)(contracting activity[^.]{0,100}\.(\s*\((awarded|award date)[^)]{0,40}\)\.?)?)\s+([A-Z])',
            '\1<<SPLIT>>\4', 'g'), '<<SPLIT>>')) piece,
            generate_subscripts(string_split(regexp_replace(coalesce(text, ''),
            '(?i)(contracting activity[^.]{0,100}\.(\s*\((awarded|award date)[^)]{0,40}\)\.?)?)\s+([A-Z])',
            '\1<<SPLIT>>\4', 'g'), '<<SPLIT>>'), 1) - 1 piece_no
        from t)""")
    con.execute(f"""create view aw as select date, regexp_replace(regexp_replace(upper(trim(agency)), '^UNITED STATES ', 'U.S. '), '^U[.]S ', 'U.S. ') ag, company, link, row_index, piece_no, text,
        try_cast(regexp_replace(regexp_extract(text, '{FIRST_DOLLAR}', 1), '[, ]', '', 'g') as double) amt
        from pieces where not regexp_matches(text, '{TAG}') and regexp_matches(text, '[$]\\s?[0-9]')""")
    bad = 0

    def same(label, ours, theirs):
        nonlocal bad
        ok = ours == theirs
        bad += not ok
        print(("OK   " if ok else "DIFF ") + label + ("" if ok else f"\n     sql:    {ours}\n     digest: {theirs}"))

    # 1. Award count and the top of the ranking (withdrawn included, as the digest's lead can be one).
    n = con.execute(f"select count(*) from aw where date between '{ws}' and '{we}'").fetchone()[0]
    same("awards in week", n, f["awards_in_week"])
    wd_keys = {(x["date"], x["row_index"], x["seg"]) for x in f["withdrawn"]}
    top = con.execute(f"""select date, row_index, piece_no, amt from aw where date between '{ws}' and '{we}'
                          order by amt desc, date, row_index, piece_no limit 20""").fetchall()
    live_sql = [tuple(r) for r in top if tuple(r[:3]) not in wd_keys]
    live_digest = ([f["lead"]] if f["lead"] and not f["lead"]["withdrawn"] else []) + f["largest"]
    live_digest = [(x["date"], x["row_index"], x["seg"], x["amount"]) for x in live_digest]
    same(f"top {len(live_digest)} awards not withdrawn (date, row, piece, first dollar figure)",
         live_sql[:len(live_digest)], live_digest)
    if f["lead"] and f["lead"]["withdrawn"]:
        same("withdrawn lead is the largest of all", tuple(top[0]),
             (f["lead"]["date"], f["lead"]["row_index"], f["lead"]["seg"], f["lead"]["amount"]))

    # 2. Withdrawals: correction rows saying 'not awarded' / 'erroneously published', dated on or after the week.
    corr = con.execute(f"""select date, text from t where regexp_matches(text, '{TAG}') and date >= '{ws}'
        and regexp_matches(lower(text), 'not (been )?awarded|erroneously published|incorrectly announced|rescinded')
        and not regexp_matches(lower(text), 'not (been )?awarded on that date|will be awarded|correct award date')""").fetchall()
    print(f"INFO withdrawal corrections dated {ws} or later: {len(corr)}")
    for d, txt in corr:
        print(f"     {d}: {txt[:160]}")
    same("withdrawn awards (first dollar figure)", sorted(
        con.execute(f"""select amt from aw where date between '{ws}' and '{we}' and amt in
            ({','.join(str(float(x)) for x in [_amt(t) for _, t in corr if _amt(t)] ) or 'NULL'})""").fetchall()),
         sorted((x["amount"],) for x in f["withdrawn"]))

    # 3. Service totals: this week and the median of the previous eight weeks, withdrawn awards left out.
    wd = [(x["date"], x["row_index"], x["seg"]) for x in f["withdrawn"]]
    for m in f["moves_all"]:
        ag = m["agency"]
        rows = con.execute(f"""
            with w as (select date_trunc('week', cast(date as date)) wk, sum(amt) s from aw
                       where ag = '{ag}' and date between '{first}' and '{we}'
                       and (date, row_index, piece_no) not in (select * from (values {','.join(f"('{d}',{r},{p})" for d, r, p in wd) or "('x',-1,-1)"}) v(a,b,c))
                       group by 1),
                 weeks as (select cast(range as date) wk from range(date '{first}', date '{ws}' + 1, interval 7 day))
            select weeks.wk, coalesce(s, 0) from weeks left join w using (wk) order by 1""").fetchall()
        cur = rows[-1][1]
        prior = sorted(r[1] for r in rows[:-1])
        med = (prior[3] + prior[4]) / 2
        # this check drops cents ("$33,718,966.88" -> 33718966), so allow under $100
        same(f"{ag}: week total (to within $100)", True, abs(cur - m["week_total"]) < 100)
        same(f"{ag}: prior 8-week median (to within $100)", True, abs(med - m["prior_median"]) < 100)
    raw_ags = con.execute(f"select distinct agency from t where date between '{first}' and '{we}' order by 1").fetchall()
    print("INFO raw agency headers in the window (the digest maps spelling variants, this check doesn't):",
          [r[0] for r in raw_ags])

    # 4. New names: each must have zero earlier paragraphs containing its core name.
    for x in f["new_names"]:
        core = _core(x["company"])
        hits = con.execute("""select count(*) from t where date < ? and
            regexp_replace(lower(text), '[^a-z0-9]+', ' ', 'g') like '%' || ? || '%'""", [str(ws), core]).fetchone()[0]
        same(f"new name {x['company']!r}: earlier paragraphs containing {core!r}", hits, 0)
    # and a looser search (first word only), printed for a person to judge
    for x in f["new_names"]:
        w1 = _core(x["company"]).split()[0]
        hits = con.execute("""select count(*), list(distinct company)[1:5] from t where date < ? and
            regexp_matches(lower(text), '\\b' || ? || '\\b')""", [str(ws), w1]).fetchone()
        print(f"INFO looser: earlier paragraphs with the word {w1!r}: {hits[0]} {hits[1]}")

    # 5. Flag count.
    nf = con.execute(f"""select count(*) from aw where date between '{ws}' and '{we}' and regexp_matches(lower(text),
        'sole[- ]source|not competitively procured|(was|were) not competed|other than full and open competition|only one responsible source|undefinitized|letter contract')""").fetchone()[0]
    same("flagged awards (withdrawn included in sql count)", nf,
         f["flagged_total"] + sum(1 for x in f["withdrawn"] if x["flags"]))
    print("ALL AGREE" if not bad else f"{bad} DISAGREEMENTS")
    return 1 if bad else 0


def _amt(text: str):
    import re
    m = re.search(r"\$\s?([0-9][0-9,]*)", text)
    return float(m.group(1).replace(",", "")) if m else None


def _core(name: str) -> str:
    import re
    s = re.sub(r"[^a-z0-9]+", " ", name.lower().replace("&", " and ").replace("'", "")).strip()
    s = re.sub(r"(\s(inc|llc|corp|co|ltd|lp|jv|corporation|company))+$", "", s)
    return re.sub(r"^the\s", "", s)


if __name__ == "__main__":
    sys.exit(main())
