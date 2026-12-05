"""The email: releases, facts, rendering, the send guards, posts and methods. Offline."""
import datetime as dt
from pathlib import Path

import duckdb
import pytest
import yaml

from topic_mail import checks, how_url, posts

from usaspending_archive.compact_serve import reload_dedupe_select
from usaspending_digest import duplicates, facts, methods, releases, render, run
from usaspending_digest.releases import Copy, Version
from usaspending_digest.text import REPO, TEXT, TOPIC

ROOT = Path(__file__).resolve().parents[1]


# ── releases ─────────────────────────────────────────────────────────────

def entry(ds, size, rows=10, up="2026-11-09T20:38:39+00:00", key="x"):
    return {"datestamp": ds, "parquet_bytes": size, "rows": rows, "updated_at": up, "parquet_key": key}


def test_fiscal_years_and_labels():
    assert releases.fy_of(dt.date(2026, 9, 30)) == 2026 and releases.fy_of(dt.date(2026, 10, 1)) == 2027
    assert releases.release_fys("20261106") == (2026, 2027) and releases.release_fys("20260906") == (2025, 2026)
    assert releases.edition("20261106") == "2026-11-01" and releases.month_label("20261106") == "November 2026"
    assert releases.months_apart("20260106", "20251206") == 1


def test_newest_release_needs_all_four_files():
    m = {f"{p}/{fy}/All": entry("20261106", 1) for p in releases.PRODUCTS for fy in (2026, 2027)}
    m["contracts/2025/All"] = entry("20261106", 1)
    assert releases.newest_release(m) == "20261106"
    m["assistance/2027/All"] = entry("20261006", 1)          # one file not copied yet
    assert releases.newest_release(m) is None
    assert releases.reached_mirror(m, "20261106") is None


def test_match_is_by_exact_size():
    vs = [Version("c3", dt.datetime(2026, 11, 9, tzinfo=dt.timezone.utc), 300),
          Version("c2", dt.datetime(2026, 10, 15, tzinfo=dt.timezone.utc), 200)]
    assert releases.match(entry("20261006", 200), vs).commit == "c2"
    with pytest.raises(LookupError):
        releases.match(entry("20261006", 201), vs)


def test_plan_uses_this_releases_years_and_empty_only_before_the_year_starts():
    def hist(stamps_by_file):
        out = []
        for i in range(max(len(v) for v in stamps_by_file.values())):
            out.append({k: entry(v[i][0], v[i][1]) for k, v in stamps_by_file.items() if i < len(v)})
        return out
    h = hist({"contracts/2026/All": [("20260906", 9), ("20261006", 10), ("20261106", 11)],
              "assistance/2026/All": [("20260906", 19), ("20261006", 20), ("20261106", 21)],
              "contracts/2027/All": [("20261006", 30), ("20261106", 31)],
              "assistance/2027/All": [("20261006", 40), ("20261106", 41)]})
    t = dt.datetime(2026, 11, 9, tzinfo=dt.timezone.utc)
    vs = {("contracts", 2026): [Version(f"c{s}", t, s) for s in (11, 10, 9)],
          ("assistance", 2026): [Version(f"a{s}", t, s) for s in (21, 20, 19)],
          ("contracts", 2027): [Version(f"c{s}", t, s) for s in (31, 30)],
          ("assistance", 2027): [Version(f"a{s}", t, s) for s in (41, 40)]}
    p = releases.plan("20261106", h, vs)
    assert (p["prev"], p["prev2"], p["problems"]) == ("20261006", "20260906", [])
    assert p["copies"][("prev2", "contracts", 2027)].commit is None      # FY2027 had not started on Sept 6
    assert p["copies"][("prev", "assistance", 2026)].commit == "a20"
    # a missing copy for a year that had started is a problem, not an empty table
    h2 = [{k: v for k, v in m.items() if not (k == "contracts/2026/All" and v["datestamp"] == "20260906")} for m in h]
    assert any("no contracts FY2026 copy for prev2" in x for x in releases.plan("20261106", h2, vs)["problems"])


# ── facts ────────────────────────────────────────────────────────────────

CCOLS = ("contract_transaction_unique_key, contract_award_unique_key, award_id_piid, modification_number, "
         "federal_action_obligation, action_date, awarding_agency_code, awarding_agency_name, "
         "awarding_sub_agency_name, recipient_name, action_type_code, action_type, "
         "product_or_service_code_description, transaction_description, prime_award_base_transaction_description, "
         "usaspending_permalink, last_modified_date")
ACOLS = ("assistance_transaction_unique_key, assistance_award_unique_key, award_id_fain, award_id_uri, "
         "modification_number, federal_action_obligation, action_date, awarding_agency_code, awarding_agency_name, "
         "awarding_sub_agency_name, recipient_name, action_type_code, record_type_code, cfda_number, cfda_title, "
         "transaction_description, prime_award_base_transaction_description, usaspending_permalink, last_modified_date")


def c(key, award, mod, amt, date="2026-07-01", agency=("097", "Department of Defense"), at=None, rec="ACME",
      lm="2026-10-20", desc=None, mod_desc=None):
    return (key, award, award[9:13], mod, amt, date, agency[0], agency[1], "Army", rec, at,
            {"F": "TERMINATE FOR CONVENIENCE (COMPLETE OR PARTIAL)"}.get(at), "GUIDED MISSILES",
            mod_desc if mod_desc is not None else desc, desc, f"https://www.usaspending.gov/award/{award}/", lm)


def a(key, award, amt, at="A1", rt="2", date="2026-10-01", agency=("075", "Department of Health and Human Services"),
      desc=None):
    return (key, award, award[9:], None, None, amt, date, agency[0], agency[1], "CMS", "STATE X", at, rt, "93.778",
            "Medical Assistance Program", desc, desc, f"https://www.usaspending.gov/award/{award}/", "2026-10-20")


def table(con, name, cols, rows):
    n = len(cols.split(","))
    con.execute(f"CREATE TABLE {name} ({', '.join(x.strip() + ' VARCHAR' for x in cols.split(','))})")
    if rows:
        con.executemany(f"INSERT INTO {name} VALUES ({', '.join(['?'] * n)})", rows)
    con.execute(f"ALTER TABLE {name} ALTER federal_action_obligation TYPE DOUBLE")
    con.execute(f"ALTER TABLE {name} ALTER action_date TYPE DATE")
    con.execute(f"ALTER TABLE {name} ALTER last_modified_date TYPE DATE")
    con.execute(f"ALTER TABLE {name} ADD COLUMN source_file VARCHAR DEFAULT '{name}.zip'")


def sample_con():
    con = duckdb.connect()
    old = c("t1", "CONT_AWD_OLD1_9700", "0", 100.0)
    prev2_c = [old]
    prev_c = [old, c("t2", "CONT_AWD_AAA1_9700", "0", 5e9, rec="BIG CO"),
              c("t3", "CONT_AWD_OLD1_9700", "P00001", -50.0, at="F")]
    cur_c = prev_c + [
        c("t4", "CONT_AWD_BBB1_9700", "0", 2e9, rec="NEW CO"),
        c("t5", "CONT_AWD_BBB1_9700", "P00001", 1e9, at="B"),
        c("t6", "CONT_AWD_OLD1_9700", "P00002", -3e6, at="F"),
        c("t7", "CONT_IDV_IDV1_9700", "0", 0.0),                                     # an IDV: not a new award
        c("t2-again", "CONT_AWD_AAA1_9700", "0", 5e9, rec="BIG CO"),                  # re-published under a new key
        c("t8", "CONT_AWD_CCC1_4700", "0", 4e9, agency=("047", "General Services Administration")),
        # both copies new this release; the second was re-published in the November 2026 reload window
        c("t9", "CONT_AWD_DDD1_9700", "P00003", 6e6, lm="2026-10-01"),
        c("t9-reload", "CONT_AWD_DDD1_9700", "P00003", 6e6, lm="2026-11-03"),
    ]
    prev2_a = [a("s1", "ASST_NON_OLD", 10.0)]
    prev_a = prev2_a + [a("s2", "ASST_NON_P1", 3e9)]
    cur_a = prev_a + [a("s3", "ASST_NON_N1", 7e9), a("s4", "ASST_AGG_X", 9e9, at="G1", rt="1"),
                      a("s5", "ASST_NON_OLD", -1e6, at="D1")]
    for role, cc, aa in (("cur", cur_c, cur_a), ("prev", prev_c, prev_a), ("prev2", prev2_c, prev2_a)):
        table(con, f"{role}_contracts_raw", CCOLS, cc)
        table(con, f"{role}_assistance_raw", ACOLS, aa)
        con.execute(f"CREATE VIEW {role}_contracts AS {reload_dedupe_select(f'{role}_contracts_raw')}")
        con.execute(f"CREATE VIEW {role}_assistance AS SELECT * FROM {role}_assistance_raw")
    return con


def sample_facts():
    con = sample_con()
    cps = {(r, p, fy): Copy(p, fy, ds, f"{r}{fy}", 1) for r, ds in (("cur", "20261106"), ("prev", "20261006"),
                                                                     ("prev2", "20260906"))
           for p in releases.PRODUCTS for fy in (2026, 2027)}
    plan = {"datestamp": "20261106", "prev": "20261006", "prev2": "20260906", "fys": (2026, 2027),
            "copies": cps, "problems": []}
    return facts.compute(con, plan)


def test_facts_new_republished_awards_terminations():
    f = sample_facts()
    cc = f["cur"]["contracts"]
    assert cc["n"] == 6 and cc["net"] == pytest.approx(2e9 + 1e9 - 3e6 + 4e9 + 6e6)
    assert cc["republished"] == {"n": 2, "net": 5e9 + 6e6}      # t2-again (repeats prev) and t9-reload
    assert cc["deobligated"] == pytest.approx(-3e6) and cc["n_deob"] == 1
    assert cc["new_awards"] == {"n": 2, "amount": pytest.approx(7e9)}       # BBB1 (2e9 + 1e9) and CCC1; not the IDV
    assert [x["recipient"] for x in cc["top_awards"]] == ["ACME", "NEW CO"]
    assert cc["top_awards"][1]["amount"] == pytest.approx(3e9)
    assert cc["terminations"]["n"] == 1 and cc["terminations"]["largest"]["amount"] == pytest.approx(-3e6)
    assert cc["by_agency"]["047"]["net"] == pytest.approx(4e9)
    assert cc["removed"] == {"n": 0, "net": 0.0}
    pc = f["prev"]["contracts"]
    assert pc["n"] == 2 and pc["net"] == pytest.approx(5e9 - 50) and pc["new_awards"]["n"] == 1
    ca = f["cur"]["assistance"]
    assert ca["n"] == 3 and ca["new_awards"] == {"n": 1, "amount": 7e9}    # the aggregate record isn't an award
    assert f["agency_names"]["097"] == "Department of Defense"


def two_releases(cur_c, prev_c, cur_a=(), prev_a=()):
    """cur/prev views for one pair of releases (no prev2)."""
    con = duckdb.connect()
    for role, cc, aa in (("cur", cur_c, cur_a), ("prev", prev_c, prev_a)):
        table(con, f"{role}_contracts_raw", CCOLS, list(cc))
        table(con, f"{role}_assistance_raw", ACOLS, list(aa))
        con.execute(f"CREATE VIEW {role}_contracts AS {reload_dedupe_select(f'{role}_contracts_raw')}")
        con.execute(f"CREATE VIEW {role}_assistance AS SELECT * FROM {role}_assistance_raw")
    return con


def dups(con, p):
    t = facts._new(con, p, f"cur_{p}", f"prev_{p}", "cur")
    return t, duplicates.summary(con, duplicates.build(con, p, t, f"cur_{p}", f"prev_{p}", f"dups_{p}"))


def test_exact_copies_within_a_release_keep_one():
    """A key twice in one release's files (identical rows): one copy counted, the other left out and reported."""
    old = c("k0", "CONT_AWD_OLD1_9700", "0", 10.0)
    row = c("k1", "CONT_AWD_NEW1_9700", "0", 7e6)
    con = two_releases([old, row, row, old], [old])
    t, s = dups(con, "contracts")
    assert con.execute(f"SELECT count(*), sum(federal_action_obligation) FROM {t} WHERE counted").fetchone() == (1, 7e6)
    assert s["same_key"] == {"n": 2, "net": 7e6 + 10.0, "gross": 7e6 + 10.0, "groups": 2, "n_counted": 0,
                             "net_counted": 0.0}
    copies = con.execute("SELECT transaction_key, copy, in_email_totals FROM dups_contracts WHERE kind = 'same_key' "
                         "ORDER BY 1, 2").fetchall()
    assert copies == [("k0", "first copy", None), ("k0", "same key again", None),       # not new: no email flag
                      ("k1", "first copy", True), ("k1", "same key again", False)]


def test_contract_rows_repeating_another_new_row_are_counted_and_reported():
    """Two new keys, same award/modification/date/amount: FPDS keeps separate records (transaction numbers 14 and 16)
    for many such pairs, so both are counted, and the pair is reported."""
    a1 = c("9700_-NONE-_N0010424CK017_P00016_-NONE-_14", "CONT_AWD_N0010424CK017_9700", "P00016", 0.0)
    a2 = c("9700_-NONE-_N0010424CK017_P00016_-NONE-_16", "CONT_AWD_N0010424CK017_9700", "P00016", 0.0)
    b1 = c("x_4", "CONT_AWD_FA850416F0003_9700", "P00010", -4268.0)
    b2 = c("x_5", "CONT_AWD_FA850416F0003_9700", "P00010", -4268.0)
    con = two_releases([a1, a2, b1, b2], [])
    t, s = dups(con, "contracts")
    assert con.execute(f"SELECT count(*) FROM {t} WHERE counted").fetchone()[0] == 4
    assert (s["same_action"]["n"], s["same_action"]["groups"], s["same_action"]["n_counted"]) == (2, 2, 2)
    assert s["same_action"]["net"] == -4268.0
    kept = con.execute("SELECT transaction_key FROM dups_contracts WHERE copy = 'kept' ORDER BY 1").fetchall()
    assert kept == [(a1[0],), ("x_4",)]                                                 # the lowest key is kept


def test_assistance_actions_on_one_award_one_day_same_amount_are_counted():
    """Assistance: several real actions on one award, one day, one amount (different URIs or CFDA lines, as in HHS's
    $0 continuation rows and FEMA's 01CPX... records). All counted; reported as repeating another new row."""
    rows = [a(f"7523_NU2GGH002456_NU2GGH002456-{i}_93.{n}_14", "ASST_NON_NU2GGH002456_075", 0.0, at="EX")
            for i, n in ((178533091, "067"), (210552359, "283"), (311, "067"))]
    rows += [a(f"7022_4339DRPRP00000001_01CPX27000{i}_97.036_8045", "ASST_NON_4339DRPRP00000001_070", -899999.99,
               at="C1") for i in (58686, 59654)]
    con = two_releases([], [], rows, [])
    t, s = dups(con, "assistance")
    assert con.execute(f"SELECT count(*), sum(federal_action_obligation) FROM {t} WHERE counted").fetchone() == \
        (5, pytest.approx(-1799999.98))
    assert (s["same_action"]["n"], s["same_action"]["groups"], s["same_action"]["n_counted"]) == (3, 2, 3)
    assert not duplicates.EXCLUDE_SAME_ACTION["assistance"]


def test_reload_repeated_within_one_release_is_caught():
    """USAspending's November 2026 reload, but with both copies landing in the same release: 1,200 Defense contract
    rows, each under two new keys with the same award, modification, date and amount, the second copy last modified
    outside any known reload window. Nothing drops them, so they are counted, but the report lists every pair and the
    alarm is raised."""
    cur = []
    for i in range(1200):
        award = f"CONT_AWD_W{i:05d}26C0001_9700"
        cur += [c(f"9700_-NONE-_W{i:05d}26C0001_0_-NONE-_2", award, "0", 1e6, lm="2026-12-01"),
                c(f"9700_-NONE-_W{i:05d}26C0001_0_-NONE-_14", award, "0", 1e6, lm="2027-01-05")]
    con = two_releases(cur, [])
    t, s = dups(con, "contracts")
    assert (s["same_action"]["n"], s["same_action"]["groups"]) == (1200, 1200)
    assert s["same_action"]["net"] == pytest.approx(1.2e9)
    rows, gross = duplicates.alarm({"contracts": s})
    assert (rows, gross) == (1200, pytest.approx(1.2e9)) and duplicates.is_alarm(rows, gross)
    # inside the known window, the reload rule leaves the later copies out of the totals and they are still reported
    cur2 = [r[:-1] + ("2026-11-03",) if r[0].endswith("_14") else r[:-1] + ("2026-10-01",) for r in cur]
    con = two_releases(cur2, [])
    t, s = dups(con, "contracts")
    assert con.execute(f"SELECT count(*) FROM {t} WHERE counted").fetchone()[0] == 1200
    assert s["same_action"]["n"] == 1200 and s["same_action"]["n_counted"] == 0
    assert con.execute("SELECT count(*) FROM dups_contracts WHERE dropped_by_reload_window").fetchone()[0] == 1200


def test_second_copy_and_rekeyed():
    """A new key repeating a row whose key is still in this release is a second copy; one repeating a row whose key
    is gone is the same transaction re-keyed. Both are left out of the totals; only the first is a duplicate."""
    keep = c("old_2", "CONT_AWD_A_9700", "0", 5e9)
    gone = c("old_9", "CONT_AWD_B_9700", "P00001", 3e6)
    con = two_releases([keep, c("new_14", "CONT_AWD_A_9700", "0", 5e9), c("new_0", "CONT_AWD_B_9700", "P00001", 3e6)],
                       [keep, gone])
    t, s = dups(con, "contracts")
    assert con.execute(f"SELECT count(*) FROM {t} WHERE counted").fetchone()[0] == 0
    assert (s["second_copy"]["n"], s["second_copy"]["net"]) == (1, 5e9)
    assert (s["rekeyed"]["n"], s["rekeyed"]["net"]) == (1, 3e6)
    got = con.execute("SELECT kind, copy, transaction_key, source_file FROM dups_contracts ORDER BY 1, 2").fetchall()
    assert got == [("rekeyed", "new key", "new_0", "cur_contracts_raw.zip"),
                   ("rekeyed", "previous release", "old_9", "prev_contracts_raw.zip"),
                   ("second_copy", "key also in the previous release", "old_2", "cur_contracts_raw.zip"),
                   ("second_copy", "new key", "new_14", "cur_contracts_raw.zip")]
    rows, gross = duplicates.alarm({"contracts": s})
    assert (rows, gross) == (1, 5e9) and duplicates.is_alarm(rows, gross)            # $1 billion or more


def test_report_files_and_alarm(tmp_path):
    con = sample_con()
    cps = {(r, p, fy): Copy(p, fy, ds, f"{r}{fy}", 1) for r, ds in (("cur", "20261106"), ("prev", "20261006"),
                                                                     ("prev2", "20260906"))
           for p in releases.PRODUCTS for fy in (2026, 2027)}
    plan = {"datestamp": "20261106", "prev": "20261006", "prev2": "20260906", "fys": (2026, 2027),
            "copies": cps, "problems": [], "extra": [], "extra_problems": []}
    f = facts.compute(con, plan)
    d = duplicates.write(con, plan, tmp_path, tmp_path / "out")
    md = (tmp_path / "reports/duplicates/20261106.md").read_text()
    csv = (tmp_path / "reports/duplicates/20261106.csv").read_text().splitlines()
    assert csv[0] == ",".join(duplicates.CSV_COLUMNS)
    assert sum(",second_copy," in x for x in csv) == 2 and sum(",same_action," in x for x in csv) == 2  # t2, t9
    assert d["alarm"] and (tmp_path / "out/duplicates_alarm.md").read_text().startswith(
        "USAspending archive November 6, 2026: 2 rows identical to another row")
    assert "**Large batch:**" in md and "error" not in md.lower() and "fraud" not in md.lower()
    f["duplicates_report"] = {"url": duplicates.report_url("20261106"), "alarm": True, "by_product": d["by_product"]}
    note = render.note(f)
    rows, gross = duplicates.alarm(d["by_product"])
    assert (f"In all, this release's files have {rows} rows ($5 billion in absolute amounts) identical to another "
            "row, as counted in the [duplicates report](https://github.com/abigailhaddad/usaspending/blob/main/"
            "reports/duplicates/20261106.md).") in note
    assert (tmp_path / "out/duplicates_alarm.md").read_text().startswith(
        f"USAspending archive November 6, 2026: {rows} rows")   # the email and the report give the same count
    f["duplicates_report"]["extra"] = [("contracts", 2025)]
    assert ("In all, this release's files (including the FY2025 contracts file, which USAspending also regenerated "
            "and the totals above don't cover) have 2 rows") in render.note(f)


def test_extra_years_in_the_plan():
    """An older year regenerated in the same cycle (FY2025 in November 2026) is checked against its own last copy."""
    t = dt.datetime(2026, 11, 9, tzinfo=dt.timezone.utc)
    h = [{"contracts/2025/All": entry("20260906", 5), "contracts/2026/All": entry("20260906", 9)},
         {"contracts/2025/All": entry("20260906", 5), "contracts/2026/All": entry("20261006", 10)},
         {"contracts/2025/All": entry("20261106", 6), "contracts/2026/All": entry("20261106", 11)}]
    assert releases.extra_fys("20261106", h) == [("contracts", 2025)]
    vs = {("contracts", 2025): [Version("c6", t, 6), Version("c5", t, 5)]}
    p = releases.plan("20261106", h, vs | {("contracts", 2026): [Version(f"c{s}", t, s) for s in (11, 10, 9)]}
                      | {(q, fy): [] for q in releases.PRODUCTS for fy in (2026, 2027) if (q, fy) != ("contracts", 2026)})
    assert p["extra"] == [("contracts", 2025)] and p["extra_problems"] == []
    assert (p["copies"][("xcur", "contracts", 2025)].commit, p["copies"][("xprev", "contracts", 2025)].datestamp) == \
        ("c6", "20260906")


def test_render_lead_floors_and_standing_facts():
    f = sample_facts()
    # the top item is the largest new award (2026-12-04), not a month-to-month change: here the $7 billion
    # assistance award, bigger than the biggest contract award ($3 billion)
    assert render.lead_award(f)[0] == "assistance"
    assert render.lead(f) == (
        "The largest new award in USAspending's November data is a $7 billion assistance award to [State X]"
        "(https://www.usaspending.gov/award/ASST_NON_N1/) from the Department of Health and Human Services (CMS). "
        "It is dated October 1, 2026 and was not in the October release. It has no description in the data; its "
        "program is Medical Assistance Program.")
    # dollar changes: new contract obligations $5.0B -> $7.0B (+$2.0B), at GSA $0 -> $4.0B (+$4.0B); new
    # assistance obligations $3.0B -> $16.0B (+$13.0B, the largest), at HHS the same. Counts never lead.
    assert render.swing_lead(f) == ("The biggest change in USAspending's November award data: new assistance "
                                    "obligations, up $13 billion from the October release.")
    assert render.lead_pick(f)[3] == ("net", "assistance")
    b = render.bullets(f)
    # the biggest change is the first item, with the year-end caveat beside it (not repeated in the note)
    assert b[0] == ("**Biggest change from the October release:** new assistance obligations, up $13 billion. The "
                    "October release was the first after the fiscal year ended in September, so changes from it "
                    "partly reflect year-end spending.")
    assert "fiscal year ended" not in render.note(f)
    assert b[1].startswith("**Contracts:** $7 billion obligated in 6 new transactions, up $2 billion from the "
                           "October release.")
    # the lead's change is not repeated in the assistance bullet
    assert b[2].startswith("**Grants, loans and other assistance:** $16 billion obligated in 3 new transactions. ")
    assert "$13 billion" not in "\n".join(b[1:])
    # re-published rows are one short sentence on their product's line, not in the note
    assert b[1].endswith(" Not counted: 2 contract rows ($5 billion) that USAspending published a second time under "
                         "new IDs.")
    assert any(x.startswith("**Most new contract obligations:** the General Services Administration") for x in b)
    assert not any(x.startswith("**Most new assistance obligations:**") for x in b)   # HHS led both months
    body = render.body(f)
    assert body.startswith("## Top item\n\nThe largest new award in USAspending's November data is a $7 billion "
                           "assistance award to [State X]")
    assert "\n\n*Terms: an award is a contract or grant. An obligation is money" in body
    assert "\n\n## Also in this release\n\n- **Biggest change from the October release:**" in body
    assert body.count("published a second time under new IDs") == 1
    assert not checks.footer_problems(body, how_url(methods.SLUG), REPO, claude=False)   # code-only topic
    assert not checks.list_problems(body)
    assert duplicates.REPO_URL == methods.REPO
    assert "[New Co](https://www.usaspending.gov/award/CONT_AWD_BBB1_9700/)" in body
    assert render.subject(f) == "USAspending awards: $7 billion assistance award to State X"


def test_award_descriptions_in_readable_case():
    f = sample_facts()
    big = {"recipient": "LOCKHEED MARTIN CORPORATION", "amount": 1_603_067_858.0, "action_date": "2026-07-15",
           "agency": "Department of Defense", "sub_agency": "Department of the Navy", "id": "N0001926F2171",
           "url": "https://www.usaspending.gov/award/CONT_AWD_X/", "what": "AIRCRAFT, FIXED WING",
           "description": "THIS CONTRACT PROCURES AIR VEHICLE INITIAL SPARES FOR FISCAL YEAR 2026 F-35 PRODUCTION AIRCRAFT"}
    f["cur"]["contracts"]["top_awards"] = [big]
    f["cur"]["assistance"]["top_awards"] = []
    line = render._award_line(big, "contracts")
    assert line == ("[Lockheed Martin Corporation](https://www.usaspending.gov/award/CONT_AWD_X/): $1.6 billion from "
                    "the Department of Defense (Department of the Navy), N0001926F2171. Described as \"This Contract "
                    "Procures Air Vehicle Initial Spares for Fiscal Year 2026 F-35 Production Aircraft\" (category: "
                    "Aircraft, Fixed Wing).")
    assert render.subject(f) == "USAspending awards: $1.6 billion contract to Lockheed Martin"
    # a description that says nothing is quoted, and the category is the clue
    vague = dict(big, description="SEE THE STATEMENT OF WORK", what="COMBAT SHIPS AND LANDING VESSELS")
    assert render.about(vague, "contracts") == (
        ' Its description says only "See the Statement of Work"; its category is Combat Ships and Landing Vessels.')
    # the top item's award is not described a second time in the list of biggest awards
    body = render.body(f)
    assert body.count("Air Vehicle Initial Spares") == 1 and "the top item above" in body
    assert render.is_vague("N/A") and render.is_vague(".") and not render.is_vague("Air vehicle spares")
    # an assistance program: the Assistance Listing number is dropped, the title kept
    asst = dict(big, what="93.568 LOW-INCOME HOME ENERGY ASSISTANCE", description="LIHEAP FY26 FORMULA GRANT")
    assert render.about(asst, "assistance").endswith("(program: Low-Income Home Energy Assistance).")
    # long descriptions are cut at a word; quotes inside cannot break the sentence
    long = dict(big, description="A " + "LONG WORD " * 60)
    assert len(render.description_label(long["description"])) <= render.DESCRIPTION_MAX_CHARS
    assert render.description_label(long["description"]).endswith("…")
    # a very long recipient is cut at a word and the subject stays in limit
    f["cur"]["contracts"]["top_awards"] = [dict(big, recipient="THE BOARD OF TRUSTEES OF THE LELAND STANFORD JUNIOR UNIVERSITY AND AFFILIATES")]
    assert len(render.subject(f)) <= render.SUBJECT_MAX_CHARS
    # nothing to lead with: the old opening (largest change) and the old subject
    f["cur"]["contracts"]["top_awards"] = []
    assert render.lead(f).startswith("The biggest change in USAspending's November award data")
    assert render.subject(f) == "USAspending awards: new assistance obligations up $13 billion"
    assert not checks.list_problems(render.body(f))


def test_money():
    # 2026-11-30 rule: under $10M one decimal, $10M to under $1B whole millions, $1B+ billions to one decimal
    # (2026-12-01),
    # trailing zeros dropped, half-up; under $1M the exact dollars
    assert render.money(12_345_678_901) == "$12.3 billion" and render.money(-845_200_000) == "$845 million"
    cases = {4747: "$4,747", 4.7e6: "$4.7 million", 5e6: "$5 million", 9.94e6: "$9.9 million",
             9.95e6: "$10 million", 10e6: "$10 million", 10.4e6: "$10 million", 10.5e6: "$11 million",
             135.6e6: "$136 million", 999.4e6: "$999 million", 999.5e6: "$1 billion", 999.6e6: "$1 billion",
             1e9: "$1 billion", 1.005e9: "$1 billion", 1.05e9: "$1.1 billion", 1_533_124_563: "$1.5 billion",
             1.2e9: "$1.2 billion", 2.2e9: "$2.2 billion", 40e9: "$40 billion", 63.55e9: "$63.6 billion", 264_834_000_000: "$264.8 billion"}
    assert {x: render.money(x) for x in cases} == cases
    assert render.signed(-5.6e6) == "-$5.6 million" and render.signed(-135.6e6) == "-$136 million"
    assert render.money(-1.05e9) == "$1.1 billion"           # sign is the sentence's; magnitude rounds the same
    assert render.money(12_345) == "$12,345"


# ── posts, methods, guards ───────────────────────────────────────────────

def test_posts(tmp_path):
    """A sent edition's post, written the way run.py writes it, meets the hub's contract, and so do the committed ones."""
    posts.write_post(tmp_path, TOPIC, methods.SLUG, "2026-11-01", "USAspending's November 2026 award data is out",
                     'Lead "quoted": here\n\n- item\n', sent_at="2026-11-12T17:00:00Z")
    assert not checks.post_problems(tmp_path, {methods.SLUG: TOPIC}, monthly=[methods.SLUG])
    assert not checks.post_problems(ROOT, {methods.SLUG: TOPIC}, monthly=[methods.SLUG])
    assert [w[:4] + w[5:7] for w in posts.posted_weeks(tmp_path, methods.SLUG, monthly=True)] == ["202611"]


def test_methods_file_is_current():
    assert (ROOT / "methods" / "usaspending.md").read_text(encoding="utf-8") == methods.text()


def guard(monkeypatch, age_days, built, newest="20261106"):
    monkeypatch.setattr(releases, "manifest_now", lambda root=None: {})
    monkeypatch.setattr(releases, "newest_release", lambda m: newest)
    monkeypatch.setattr(releases, "reached_mirror",
                        lambda m, ds: dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=age_days))
    monkeypatch.setattr(run, "build", lambda *a, **k: built.append(a[0]) or (_ for _ in ()).throw(SystemExit(99)))


def test_scheduled_run_is_a_no_op_when_posted_or_stale(monkeypatch, tmp_path):
    built = []
    guard(monkeypatch, 2, built)
    posts.write_post(tmp_path, TOPIC, methods.SLUG, "2026-11-01", "s", "b")
    assert run.main(["--mode", "send", "--root", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    guard(monkeypatch, 20, built)
    assert run.main(["--mode", "send", "--root", str(tmp_path / "empty"), "--out", str(tmp_path / "out")]) == 0
    assert built == []
    guard(monkeypatch, 2, built)                        # fresh and unposted: builds
    with pytest.raises(SystemExit):
        run.main(["--mode", "send", "--root", str(tmp_path / "empty"), "--out", str(tmp_path / "out")])
    assert built == ["20261106"]


@pytest.mark.parametrize("args", [
    ["--release", "20261006", "--mode", "send"],                   # not the newest release
    ["--release", "20261106", "--mode", "send", "--example"],      # examples never send
    ["--mode", "send", "--preview-to", "x@example.org"],           # previews are drafts only
])
def test_send_refused(monkeypatch, tmp_path, args):
    guard(monkeypatch, 2, [])
    with pytest.raises(SystemExit) as e:
        run.main(args + ["--root", str(tmp_path), "--out", str(tmp_path / "out")])
    assert e.value.code == 2


def test_explicit_release_sends_a_stale_release(monkeypatch, tmp_path):
    built = []
    guard(monkeypatch, 20, built)
    with pytest.raises(SystemExit) as e:
        run.main(["--release", "20261106", "--mode", "send", "--root", str(tmp_path), "--out", str(tmp_path / "out")])
    assert e.value.code == 99 and built == ["20261106"]   # got past the guards to the build


def test_scheduled_run_fails_on_a_missed_month_once_posts_exist(monkeypatch, tmp_path, capsys):
    built = []
    guard(monkeypatch, 19, built)
    posts.write_post(tmp_path, TOPIC, methods.SLUG, "2026-10-01", "s", "b")   # October posted; November is 19 days old
    assert run.main(["--mode", "send", "--root", str(tmp_path), "--out", str(tmp_path / "out")]) == run.STALE_EXIT
    assert run.STALE_EXIT != 0 and built == []
    assert "--release 20261106 --mode send" in capsys.readouterr().err
    # before launch (nothing posted) a stale release is still a quiet no-op
    assert run.main(["--mode", "send", "--root", str(tmp_path / "empty"), "--out", str(tmp_path / "out")]) == 0
    # a stale release that is already posted is nothing to do
    posts.write_post(tmp_path, TOPIC, methods.SLUG, "2026-11-01", "s", "b")
    assert run.main(["--mode", "send", "--root", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    assert built == []


def test_year_end_note():
    from usaspending_digest import render
    assert "first after the fiscal year ended in September" in render.year_end_note({"datestamp": "20261106", "prev_datestamp": "20261006"})
    assert "This is the first release after" in render.year_end_note({"datestamp": "20261006", "prev_datestamp": "20260906"})
    assert render.year_end_note({"datestamp": "20261206", "prev_datestamp": "20261106"}) == ""


# ── the methods page hard-codes nothing that can drift ──────────────────
# methods/usaspending.md links to the code that holds the rules instead of repeating them: no model ids, no dollar
# amounts, no numbers, and no term, label or pattern copied from the rules code.
METHODS_RULES = [ROOT / f for f in ("usaspending_digest/facts.py", "usaspending_digest/render.py", "usaspending_digest/duplicates.py", "usaspending_digest/run.py", "usaspending_digest/releases.py", "usaspending_digest/snapshot.py")]


def test_methods_page_hard_codes_nothing_that_drifts():
    rules = checks.rule_strings(METHODS_RULES) | set(TEXT["dup_labels"].values())   # the report's labels are in text.yaml
    assert not checks.methods_problems(ROOT / "methods" / "usaspending.md", forbidden=rules)


def test_capped_award_list_says_how_many_more():
    """facts.TOP_AWARDS cuts the biggest-awards list: the email gives the number shown and the number left out, and
    says nothing extra when every new award is listed (Abigail, 2026-12-01)."""
    import re
    f = sample_facts()
    for prod in ("contracts", "assistance"):
        x = f["cur"][prod]
        k = len(x.get("top_awards") or [])
        if not k:
            continue
        x["new_awards"]["n"] = k
        line = next(b for b in render.bullets(f) if b.startswith(f"**New {render.PRODUCT_WORDS[prod]} awards:**"))
        assert " The biggest:\n" in line and "more not listed" not in line
        x["new_awards"]["n"] = 1234 + k
        line = next(b for b in render.bullets(f) if b.startswith(f"**New {render.PRODUCT_WORDS[prod]} awards:**"))
        assert f" The {k} biggest (1,234 more not listed):\n" in line
        assert line.count("\n    - ") == k
    # every capped list in the rendered body carries its note
    body = render.body(f)
    for m in re.finditer(r"\*\*New \w+ awards:\*\* ([\d,]+)[^\n]*?The (?:(\d+) biggest \(([\d,]+) more not listed\)|biggest):", body):
        total = int(m.group(1).replace(",", ""))
        listed = int(m.group(2)) if m.group(2) else None
        if listed is None:
            assert total <= facts.TOP_AWARDS
        else:
            assert listed + int(m.group(3).replace(",", "")) == total
