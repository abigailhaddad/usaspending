"""USAspending awards email: releases, facts, rendering, the send guards, posts and methods. Offline."""
import datetime as dt
from pathlib import Path

import duckdb
import pytest
import yaml

from usaspending_archive.compact_serve import reload_dedupe_select
from usaspending_digest import facts, methods, posts, releases, render, run
from usaspending_digest.releases import Copy, Version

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
         "product_or_service_code_description, usaspending_permalink, last_modified_date")
ACOLS = ("assistance_transaction_unique_key, assistance_award_unique_key, award_id_fain, award_id_uri, "
         "modification_number, federal_action_obligation, action_date, awarding_agency_code, awarding_agency_name, "
         "awarding_sub_agency_name, recipient_name, action_type_code, record_type_code, cfda_number, cfda_title, "
         "usaspending_permalink, last_modified_date")


def c(key, award, mod, amt, date="2026-07-01", agency=("097", "Department of Defense"), at=None, rec="ACME",
      lm="2026-10-20"):
    return (key, award, award[9:13], mod, amt, date, agency[0], agency[1], "Army", rec, at,
            {"F": "TERMINATE FOR CONVENIENCE (COMPLETE OR PARTIAL)"}.get(at), "GUIDED MISSILES",
            f"https://www.usaspending.gov/award/{award}/", lm)


def a(key, award, amt, at="A1", rt="2", date="2026-10-01", agency=("075", "Department of Health and Human Services")):
    return (key, award, award[9:], None, None, amt, date, agency[0], agency[1], "CMS", "STATE X", at, rt, "93.778",
            "Medical Assistance Program", f"https://www.usaspending.gov/award/{award}/", "2026-10-20")


def table(con, name, cols, rows):
    n = len(cols.split(","))
    con.execute(f"CREATE TABLE {name} ({', '.join(x.strip() + ' VARCHAR' for x in cols.split(','))})")
    if rows:
        con.executemany(f"INSERT INTO {name} VALUES ({', '.join(['?'] * n)})", rows)
    con.execute(f"ALTER TABLE {name} ALTER federal_action_obligation TYPE DOUBLE")
    con.execute(f"ALTER TABLE {name} ALTER action_date TYPE DATE")
    con.execute(f"ALTER TABLE {name} ALTER last_modified_date TYPE DATE")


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


def test_render_lead_floors_and_standing_facts():
    f = sample_facts()
    # contracts: new awards 2 vs 1 and terminations 1 vs 1 are under the count floors; new contract obligations
    # $7.0B vs $5.0B (x1.4); assistance $15B vs $3B (x5.0, the largest)
    assert render.lead(f) == ("The biggest change in USAspending's November 2026 award data: new assistance "
                              "obligations, $16.0 billion, up from $3.0 billion in the October release."
                              " The October release was the first after the fiscal year ended Sept. 30, so changes from it "
                              "partly reflect year-end spending.")
    b = render.bullets(f)
    assert b[0].startswith("**Contracts:** $7.0 billion obligated in 6 new transactions, up $2.0 billion from the "
                           "October release.")
    assert any(x.startswith("**Most new contract obligations:** the General Services Administration") for x in b)
    assert not any(x.startswith("**Most new assistance obligations:**") for x in b)   # HHS led both months
    body = render.body(f)
    assert "re-published under new IDs" in body and methods.footer() in body
    assert "[NEW CO](https://www.usaspending.gov/award/CONT_AWD_BBB1_9700/)" in body
    assert "[Example]" not in render.subject(f) and not any(ch.isdigit() for ch in render.subject(f).replace("2026", ""))


def test_money():
    assert render.money(12_345_678_901) == "$12.3 billion" and render.money(-845_200_000) == "$845.2 million"
    assert render.money(12_345) == "$12,345"


# ── posts, methods, guards ───────────────────────────────────────────────

def test_posts(tmp_path):
    body = 'Lead "quoted": here\n\n- item\n'
    p = posts.write_post(tmp_path, "2026-11-01", "USAspending's November 2026 award data is out", body,
                         sent_at="2026-11-12T17:00:00Z")
    assert p == tmp_path / "posts" / "usaspending" / "2026-11-01.md"
    _, front, rest = p.read_text(encoding="utf-8").split("---\n", 2)
    meta = yaml.safe_load(front)
    assert meta["topic"] == "USAspending awards" and meta["slug"] == "usaspending" and str(meta["week"]) == "2026-11-01"
    assert rest == body
    assert posts.posted_months(tmp_path) == ["202611"]
    assert posts.was_sent({"status": "about_to_send"}) and not posts.was_sent({"status": "draft"})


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
    posts.write_post(tmp_path, "2026-11-01", "s", "b")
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


def test_explicit_send_refused_when_stale(monkeypatch, tmp_path):
    guard(monkeypatch, 20, [])
    with pytest.raises(SystemExit) as e:
        run.main(["--release", "20261106", "--mode", "send", "--root", str(tmp_path), "--out", str(tmp_path / "out")])
    assert e.value.code == 2


def test_year_end_note():
    from usaspending_digest import render
    assert "first after the fiscal year ended Sept. 30" in render.year_end_note({"datestamp": "20261106", "prev_datestamp": "20261006"})
    assert "This is the first release after" in render.year_end_note({"datestamp": "20261006", "prev_datestamp": "20260906"})
    assert render.year_end_note({"datestamp": "20261206", "prev_datestamp": "20261106"}) == ""
