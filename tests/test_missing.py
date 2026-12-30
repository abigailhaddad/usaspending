"""usaspending_missing: awards announced or published once and absent now. Offline; every award here is made up."""
import csv
import datetime as dt
import json
from pathlib import Path

import duckdb
import pytest
import yaml

from usaspending_missing import lookups, mirror, notices, run

ROOT = Path(__file__).resolve().parents[1]
TODAY = dt.date(2026, 12, 30)
ROW = {"NoticeId": "n1", "Sub-Tier": "DEPT OF EXAMPLES", "Office": "EXAMPLE OFFICE", "AAC Code": "ZZ1234",
       "AwardNumber": "ZZ1234-26-C-0007", "AwardDate": "2026-03-02", "Award$": "$30,000,000.00",
       "Awardee": "Example Widgets LLC Springfield"}


def rec(number="ZZ123426C0007", **changes):
    return {"number": number, "candidates": [number], "kind": "announced", "awardee": "Example Widgets LLC Springfield",
            "office": "EXAMPLE OFFICE", "sub_tier": "DEPT OF EXAMPLES", "award_date": "2026-03-02", "amount": 30e6,
            "source": "https://sam.gov/opp/n1/view", "note": "", **changes}


def parquet(path, rows):
    """(award number, recipient, action date, value) rows as a contracts file."""
    con = duckdb.connect()
    con.execute("CREATE TABLE t (award_id_piid VARCHAR, recipient_name VARCHAR, action_date DATE, "
                "potential_total_value_of_award DOUBLE)")
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", rows)
    con.execute(f"""COPY (SELECT *, '0' AS modification_number, 0.0 AS total_dollars_obligated, 'EXAMPLE OFFICE' AS awarding_office_name,
                    'DEPT OF EXAMPLES' AS awarding_sub_agency_name,
                    'CONT_AWD_' || award_id_piid || '_9999_-NONE-_-NONE-' AS contract_award_unique_key FROM t)
                    TO '{path}' (FORMAT parquet)""")
    return str(path)


# ── notices ──────────────────────────────────────────────────────────────

def test_a_notice_becomes_a_record():
    assert notices.record(ROW, 25e6, TODAY) == rec()


@pytest.mark.parametrize("change", [
    {"Award$": "24,000,000"}, {"Award$": ""}, {"Award$": "see notice"},
    {"AwardDate": ""}, {"AwardDate": "2026-10-15T00:00:00-04:00"},                    # under 90 days old
    {"Sub-Tier": "DEFENSE INTELLIGENCE AGENCY (DIA)"},
    {"AwardNumber": "TBD"}, {"AwardNumber": "ZZ123426C0000"}, {"AwardNumber": "ZZ123426CXXXX"},
    {"AwardNumber": "ZZ123462C0007"},                                                 # a year that hasn't come
    {"AwardNumber": "ZZ123426DB00X"}, {"AwardNumber": "ZZ123426DMULTIPLE"},
    {"AwardNumber": "ZZ123426R0007"}, {"AwardNumber": "ZZ123426L0007"},               # solicitation, lease
    {"AwardNumber": "ZZ12342690007"},                                                 # other transaction
])
def test_a_notice_that_is_left_out(change):
    assert notices.record({**ROW, **change}, 25e6, TODAY) is None


@pytest.mark.parametrize("typed,meant", [
    ("ZZ1234 26 C 0007", "ZZ123426C0007"), ("ZZ123426COOO7", "ZZ123426C0007"),
    ("ZZ12326C0007", "ZZ123426C0007"),                                                # office code short a character
    ("Contract: ZZ1234-26-D-0001/ZZ1234-26-F-0002", "ZZ123426F0002"),
    ("ZZ123426C00007", "ZZ123426C0007"), ("ZZ123426D00010012", "ZZ123426D0001"),
])
def test_slips_in_the_typed_number_are_mended(typed, meant):
    assert meant in notices.candidates(typed, "ZZ1234")


def test_a_good_number_from_another_office_is_not_moved_to_the_notices_office():
    assert notices.candidates("YY999926C0007", "ZZ1234") == ["YY999926C0007"]


def test_a_mended_number_says_what_was_typed():
    r = notices.record({**ROW, "AwardNumber": "ZZ12326C0007"}, 25e6, TODAY)
    assert (r["number"], r["note"]) == ("ZZ123426C0007", "typed as ZZ12326C0007")


def test_announced_keeps_the_first_notice(monkeypatch):
    monkeypatch.setattr(notices, "stream", lambda url: [ROW, {**ROW, "NoticeId": "n2"}])
    assert notices.announced(["a"], 25e6, TODAY) == {"ZZ123426C0007": rec()}


# ── mirror ───────────────────────────────────────────────────────────────

def test_numbers_of_reads_one_office_and_ignores_punctuation(tmp_path):
    f = parquet(tmp_path / "a.parquet", [("zz1234-26-C-0001", "A", "2026-01-01", 1), ("YY999926C0001", "A", "2026-01-01", 1)])
    assert mirror.numbers_of(duckdb.connect(), [f], {"ZZ1234"}) == {"ZZ123426C0001"}


@pytest.mark.parametrize("number,recipient,date,value,is_twin", [
    ("ZZ123426C0700", "THE EXAMPLE WIDGETS LLC", "2026-03-20", 30.1e6, True),    # same value
    ("ZZ123426C0001", "EXAMPLE WIDGETS LLC", "2026-03-20", 50e6, True),          # one character off, similar value
    ("YY999926C0700", "EXAMPLE WIDGETS LLC", "2026-03-20", 30e6, False),         # same value, another office
    ("ZZ123426C0891", "EXAMPLE WIDGETS LLC", "2026-03-20", 50e6, False),
    ("ZZ123426C0001", "OTHER FIRM", "2026-03-20", 30e6, False),
    ("ZZ123426C0001", "EXAMPLE WIDGETS LLC", "2026-06-20", 30e6, False),
])
def test_twins(tmp_path, number, recipient, date, value, is_twin):
    f = parquet(tmp_path / "a.parquet", [(number, recipient, date, value)])
    assert mirror.twins(duckdb.connect(), [f], [rec()], set()) == ({"ZZ123426C0007": number} if is_twin else {})
    assert mirror.twins(duckdb.connect(), [f], [rec()], {number}) == {}          # it has a notice of its own


def test_removed_finds_large_awards_with_no_row_left(tmp_path):
    keep, gone, small = (("ZZ123426C0001", "A", "2026-01-01", 9e7), ("ZZ123426C0002", "B", "2026-01-02", 9e7),
                         ("ZZ123426C0003", "C", "2026-01-03", 9e3))
    old, new = parquet(tmp_path / "old.parquet", [keep, gone, small]), parquet(tmp_path / "new.parquet", [keep])
    out = mirror.removed(duckdb.connect(), old, new, 25e6, "url")
    assert out == {"ZZ123426C0002": rec("ZZ123426C0002", kind="removed", awardee="B", award_date="2026-01-02",
                                        amount=9e7, source="url")}


def test_twin_years_cross_the_fiscal_year():
    assert mirror.twin_years([rec(award_date="2025-09-20")], [2024, 2025, 2026]) == [2025, 2026]


# ── live lookups ─────────────────────────────────────────────────────────

def test_the_api_is_asked_for_contracts_and_vehicles():
    contracts, vehicles = lookups.GROUPS
    assert contracts == ["A", "B", "C", "D"] and "IDV_B_A" in vehicles
    assert lookups.request_body(["X"], contracts, 2, TODAY)["filters"]["award_ids"] == ["X"]


def test_fpds_answers():
    assert lookups.feed_has("<feed><ns1:PIID>ZZ123426C0007</ns1:PIID></feed>", "ZZ123426C0007")
    assert not lookups.feed_has("<feed></feed>", "ZZ123426C0007")
    with pytest.raises(RuntimeError):
        lookups.feed_has("<html>down for maintenance</html>", "ZZ123426C0007")


# ── a whole run ──────────────────────────────────────────────────────────

GONE, STILL, BACK, IN_API, TYPO, TWIN, STRANGER, NEW = (
    "ZZ123426C0001", "ZZ123426C0002", "ZZ123426C0003", "ZZ123426C0004", "ZZ123426C0050", "ZZ123426C0051",
    "YY999926C0001", "ZZ123426C0006")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A made-up mirror (one fiscal year, two copies), SAM.gov, API and FPDS."""
    copies = {"old": [(GONE, "Gone Co", "2026-01-01", 9e7), (BACK, "Back Co", "2026-01-01", 9e7)],
              "new": [(BACK, "Back Co", "2026-01-01", 9e7), (TWIN, "Twin Co", "2026-03-01", 30e6)]}
    for commit, rows in copies.items():
        parquet(tmp_path / f"{commit}.parquet", rows)
    announced = [(BACK, "Back Co"), (IN_API, "Api Co"), (TYPO, "Twin Co"), (STRANGER, "Far Co"), (NEW, "New Co")]
    monkeypatch.setattr(run.releases, "manifest_now", lambda: {"contracts/2026/All": {}, "contracts/2026/097": {}})
    monkeypatch.setattr(run.releases, "file_url", lambda product, fy, commit: str(tmp_path / f"{commit}.parquet"))
    monkeypatch.setattr(run, "connect", duckdb.connect)
    monkeypatch.setattr(mirror, "head", lambda: "new")
    monkeypatch.setattr(mirror, "copies_at", lambda commit, years: {2026: commit})
    monkeypatch.setattr(notices, "stream", lambda url: [{**ROW, "AwardNumber": n, "Awardee": who} for n, who in announced])
    monkeypatch.setattr(lookups, "in_usaspending", lambda numbers, today: {IN_API} & set(numbers))
    monkeypatch.setattr(lookups, "in_fpds", lambda number: number == NEW)
    return tmp_path


def test_a_run_from_a_baseline(world, capsys):
    run.main(["--baseline", "old", "--out", str(world / "out")])
    rows = {r["number"]: r for r in csv.DictReader(open(world / "out" / "awards.csv"))}
    assert {n: (r["status"], r["kind"], r["in_fpds"]) for n, r in rows.items()} == {
        GONE: ("missing", "removed", "False"), NEW: ("missing", "announced", "True"),
        TYPO: ("set aside", "announced", ""), STRANGER: ("set aside", "announced", "")}
    assert rows[TYPO]["note"] == f"probably {TWIN}" and rows[STRANGER]["note"] == run.NO_OFFICE
    state = json.loads((world / "out" / "state.json").read_text())
    assert state["commit"] == "new" and set(state["missing"]) == {GONE, NEW}
    printed = capsys.readouterr().out
    assert "missing: 2, new: 2" in printed and not any(n in printed for n in rows)       # the logs are public


def test_the_next_run_reports_only_what_changed(world):
    old = {n: {**rec(n), "in_fpds": False, "first_reported": "2026-11-25"} for n in (STILL, BACK)}
    (world / "state.json").write_text(json.dumps({"missing": old, "commit": "new"}))
    run.main(["--state", str(world / "state.json"), "--out", str(world / "out")])
    text = (world / "out" / "report.md").read_text()
    new, back = text.split("## No longer missing")
    assert NEW in new and STILL not in text and GONE not in text
    assert BACK in back and "1 more were reported before" in back
    assert json.loads((world / "out" / "state.json").read_text())["missing"][STILL]["first_reported"] == "2026-11-25"


def test_a_run_needs_a_state_or_a_baseline():
    with pytest.raises(SystemExit):
        run.main([])


def test_the_workflow_commits_nothing_and_prints_no_finding():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "missing_awards.yml").read_text())
    assert wf["permissions"] == {"contents": "read", "actions": "read"}
    steps = wf["jobs"]["missing"]["steps"]
    assert not any("GITHUB_STEP_SUMMARY" in s.get("run", "") or "git push" in s.get("run", "") for s in steps)
    assert steps[-1]["with"]["name"] == "missing-awards"
