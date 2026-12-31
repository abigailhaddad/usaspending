"""usaspending_missing: awards announced or published once and absent now. Offline; every award here is made up."""
import csv
import datetime as dt
import io
import json
import time
import zipfile
from pathlib import Path

import duckdb
import pytest
import requests
import yaml

from usaspending_missing import accounts, evidence, lookups, mirror, notices, report, run

ROOT = Path(__file__).resolve().parents[1]
TODAY = dt.date(2026, 12, 30)
ROW = {"NoticeId": "n1", "Sub-Tier": "DEPT OF EXAMPLES", "Office": "EXAMPLE OFFICE", "AAC Code": "ZZ1234",
       "AwardNumber": "ZZ1234-26-C-0007", "AwardDate": "2026-03-02", "Award$": "$30,000,000.00",
       "Awardee": "Example Widgets LLC Springfield", "CGAC": "099", "Title": "Widgets for the example depot", "PostedDate": "2026-03-05 10:00:00", "Sol#": "ZZ1234-26-R-0001",
       "Description": ""}


def rec(number="ZZ123426C0007", **changes):
    return {"number": number, "candidates": [number], "kind": "announced", "awardee": "Example Widgets LLC Springfield",
            "office": "EXAMPLE OFFICE", "office_code": "ZZ1234", "sub_tier": "DEPT OF EXAMPLES", "agency_code": "099", "award_date": "2026-03-02", "amount": 30e6,
            "source": "https://sam.gov/opp/n1/view", "note": "",
            "posted": "2026-03-05", "procurement": ["solicitation ZZ123426R0001",
                                                    "title ZZ1234 WIDGETSFORTHEEXAMPLEDEPOT"], **changes}


def parquet(path, rows):
    """(award number, recipient, action date, value) rows as a contracts file."""
    con = duckdb.connect()
    con.execute("CREATE TABLE t (award_id_piid VARCHAR, recipient_name VARCHAR, action_date DATE, "
                "potential_total_value_of_award DOUBLE)")
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", rows)
    con.execute(f"""COPY (SELECT *, '0' AS modification_number, 0.0 AS total_dollars_obligated, 'EXAMPLE OFFICE' AS awarding_office_name,
                    'DEPT OF EXAMPLES' AS awarding_sub_agency_name, '099' AS awarding_agency_code,
                    'ZZ1234' AS awarding_office_code,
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
    {"AwardNumber": "ZZ123426C1234"}, {"AwardNumber": "ZZ123426ATTACHED"},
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
    ("ZZ2134-26-C-0007", "ZZ123426C0007"),                                            # swapped
    ("ZZ1234-26-C-0007-P00017", "ZZ123426C0007"), ("ZZ123426C0007P00017", "ZZ123426C0007"),
    ("200-2021-12345", "75D30121C12345"),
])
def test_slips_in_the_typed_number_are_mended(typed, meant):
    assert meant in notices.candidates(typed, "ZZ1234")


def test_a_good_number_from_another_office_is_not_moved_to_the_notices_office():
    assert notices.candidates("YY999926C0007", "ZZ1234") == ["YY999926C0007"]


def test_a_code_that_is_not_a_slip_of_the_offices_is_not_mended():
    assert notices.candidates("QQRST26C0007", "ZZ1234") == ["QQRST26C0007"]
    assert notices.candidates("ZZ1234DE120", "ZZ1234") == ["ZZ1234DE120"]             # no year: nothing to go on


def test_a_mended_number_says_what_was_typed():
    r = notices.record({**ROW, "AwardNumber": "ZZ12326C0007"}, 25e6, TODAY)
    assert (r["number"], r["note"]) == ("ZZ123426C0007", "typed as ZZ12326C0007")


def test_announced_keeps_the_first_notice(monkeypatch):
    monkeypatch.setattr(notices, "stream", lambda url: [ROW, {**ROW, "NoticeId": "n2"}])
    assert notices.announced(["a"], 25e6, TODAY) == {"ZZ123426C0007": rec()}


# ── mirror ───────────────────────────────────────────────────────────────

def test_the_token_goes_to_hugging_face_only(monkeypatch):
    monkeypatch.setattr(mirror.snapshot, "connect", duckdb.connect)
    scope = "SELECT scope FROM duckdb_secrets()"
    try:
        con = mirror.connect("a'b")
    except (duckdb.IOException, duckdb.HTTPException) as e:
        pytest.skip(f"httpfs is not installed here: {type(e).__name__}")
    assert con.execute(scope).fetchall() == [(["https://huggingface.co/"],)]
    assert mirror.connect("").execute(scope).fetchall() == mirror.connect(None).execute(scope).fetchall() == []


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
    assert out == {"ZZ123426C0002": rec("ZZ123426C0002", kind="removed", awardee="B", award_date="2026-01-02", posted="", procurement=[],
                                        amount=9e7, source="url")}


def test_twin_years_cross_the_fiscal_year():
    assert mirror.twin_years([rec(award_date="2025-09-20")], [2024, 2025, 2026]) == [2025, 2026]


def test_nearest_ignores_other_companies_and_far_numbers(tmp_path):
    f = parquet(tmp_path / "a.parquet", [("ZZ123426C0019", "EXAMPLE WIDGETS LLC", "2020-01-01", 1),
                                         ("ZZ123426C0008", "EXAMPLE WIDGETS LLC", "2020-01-01", 1),
                                         ("ZZ123426C0006", "OTHER FIRM", "2020-01-01", 1)])
    assert mirror.nearest(duckdb.connect(), [f], [rec(), rec("YY999926C0555")]) == {"ZZ123426C0007": "ZZ123426C0008"}


# ── what else the files show ─────────────────────────────────────────────

@pytest.mark.parametrize("change,modification,order", [
    ({}, False, False),
    ({"Description": "Modification P00017 to contract ZZ1234-26-C-0007"}, True, False),
    ({"Description": "ZZ1234-26-C-0007" + " and so on" * 20 + " P00017"}, False, False),       # too far away
    ({"AwardNumber": "ZZ1234-26-C-0007 / ZZ1234-26-F-0100"}, False, True),
    ({"AwardNumber": "ZZ1234-26-C-0007-0001"}, False, False),
    ({"AwardNumber": "ZZ123426C00070001"}, False, True),
    ({"AwardNumber": "ZZ123426C0007P00017"}, True, False),
])
def test_what_a_notice_shows(change, modification, order):
    assert evidence.read_notice({**ROW, **change}, {"ZZ123426C0007"}) == {
        "ZZ123426C0007": {"modification": modification, "order": order}}


def test_other_notices_count_each_notice_once(monkeypatch):
    rows = [ROW, ROW, {**ROW, "NoticeId": "n2", "AwardNumber": "", "Description": "see ZZ123426C0007 P00002"},
            {**ROW, "NoticeId": "n3", "PostedDate": "2026-07-01", "AwardNumber": "ZZ123426C0055", "Award$": "1"}]
    monkeypatch.setattr(notices, "stream", lambda url: rows)
    assert evidence.other_notices(["a", "b"], [rec()]) == {"ZZ123426C0007": {
        "notices": 2, "modification": "https://sam.gov/opp/n2/view", "order": "", "same_award": "", "cancelled": "",
        "later_award": "https://sam.gov/opp/n3/view"}}


LATER = {"PostedDate": "2026-07-01 09:00:00", "AwardNumber": "", "Award$": "", "Awardee": ""}


@pytest.mark.parametrize("change,shown", [
    ({}, set()),                                                                                    # its own notice
    ({"AwardNumber": "ZZ123427C0002"}, {"same_award"}),                                             # same day
    ({"AwardNumber": "ZZ123427C0002", "PostedDate": "2026-07-01"}, {"same_award", "later_award"}),
    ({"AwardNumber": "ZZ123427C0002", "PostedDate": "2026-07-01", "Awardee": "Other Firm"}, {"later_award"}),
    ({**LATER, "Title": "CANCELLED - Widgets"}, {"cancelled"}),
    ({**LATER, "Description": "This requirement has been\ncanceled."}, {"cancelled"}),
    ({**LATER, "Description": "The Government may cancel; if terminated, a determination follows."}, set()),
    ({**LATER, "PostedDate": "2026-01-01", "Title": "CANCELLED - Widgets"}, set()),                  # before the award
])
def test_what_a_notice_for_the_same_purchase_shows(change, shown):
    assert set(evidence.read_related({**ROW, **change}, rec())) == shown


def test_a_short_title_or_solicitation_ties_nothing():
    assert notices.procurement({**ROW, "Title": "Widgets", "Sol#": "N/A"}) == []


def test_upper_tail_is_fishers_exact_test():
    # the tea-tasting table: 3 of 4 right against 1 of 4 is 17/70
    assert evidence.upper_tail(3, 4, 1, 4) == pytest.approx(17 / 70)


def test_office_rates_compare_an_office_with_the_rest():
    big = {f"ZZ123426C{i:04}" for i in range(20)}
    rest = {f"YY999926C{i:04}" for i in range(80)} | {"XX111126C0001"}
    out = evidence.office_rates(big | rest, {"ZZ123426C0001", "ZZ123426C0002", "YY999926C0001", "WW222226C0001"})
    zz = out["ZZ1234"]
    assert (zz["office_announced"], zz["office_missing"], zz["others_missing_pct"]) == (20, 2, 1.23)
    assert zz["office_p"] == pytest.approx(2 * evidence.upper_tail(2, 20, 1, 81), rel=0.01)       # two offices compared
    assert out["YY9999"]["office_p"] == 1 and out["XX1111"]["office_p"] == ""


# ── account data ─────────────────────────────────────────────────────────

def archive_of(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out


def test_only_the_unlinked_file_is_read():
    head = "award_id_piid,parent_award_id_piid\n"
    assert accounts.unlinked_numbers(archive_of({
        "FY2026_Contracts_AccountBreakdownByAward.csv": head + "ZZ123426C0001,\n",
        "FY2026_Unlinked_AccountBreakdownByAward.csv": head + "ZZ1234-26-F-0002,ZZ123426D0003\n"})) == {
            "ZZ123426F0002", "ZZ123426D0003"}


def test_account_years_stop_at_the_last_closed_one():
    r = rec(award_date="2025-03-02", account_checked=[2025])
    assert accounts.unchecked(r, TODAY) == [("099", 2026)]
    assert accounts.last_closed_year(dt.date(2026, 11, 20)) == 2025 and accounts.last_closed_year(TODAY) == 2026


def test_a_failed_download_stays_unchecked(monkeypatch):
    monkeypatch.setattr(accounts, "agency_ids", lambda: {"099": 7})
    monkeypatch.setattr(accounts, "ready", lambda agency, fy, deadline: None if fy == 2025 else "url")
    monkeypatch.setattr(accounts, "download", lambda url: {"ZZ123425C0007"})
    records = [rec("ZZ123425C0007", award_date="2025-03-02", account_checked=[], account_rows=[]),
               rec("ZZ123425C0008", award_date="2025-03-02", account_checked=[], account_rows=[])]
    accounts.check(records, TODAY)
    assert [(r["account_checked"], r["account_rows"]) for r in records] == [([2026], [2026]), ([2026], [])]


# ── live lookups ─────────────────────────────────────────────────────────

def test_the_api_is_asked_for_contracts_and_vehicles():
    contracts, vehicles = lookups.GROUPS
    assert contracts == ["A", "B", "C", "D"] and "IDV_B_A" in vehicles
    assert lookups.request_body(["X"], contracts, 2, TODAY)["filters"]["award_ids"] == ["X"]


def entry(number, kind="awardContractID", vehicle=""):
    refs = f"<f:referencedIDVID><f:PIID>{vehicle}</f:PIID></f:referencedIDVID>" if vehicle else ""
    return f"<entry><content><f:{kind}><f:PIID>{number}</f:PIID></f:{kind}>{refs}</content></entry>"


def answer(monkeypatch, *pages):
    """FPDS answering with these pages in turn; returns the queries it was asked."""
    asked, left = [], list(pages)

    class Reply:
        def __init__(self, body):
            self.content = body.encode()

        def raise_for_status(self):
            pass

    def get(url, params, timeout):
        asked.append(params)
        return Reply(left.pop(0))
    monkeypatch.setattr(lookups.requests, "get", get)
    monkeypatch.setattr(lookups, "PAUSE_SECONDS", 0)
    return asked


def feed(*entries):
    return f'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:f="https://www.fpds.gov/FPDS">{"".join(entries)}</feed>'


def test_fpds_answers_with_the_number_itself_not_its_vehicle(monkeypatch):
    answer(monkeypatch, feed(entry("ZZ123426F0001", vehicle="ZZ123426D0007")), feed(entry("ZZ123426D0007", "IDVID")),
           feed(), "<html/>")
    assert not lookups.in_fpds("ZZ123426D0007")
    assert lookups.in_fpds("ZZ123426D0007")
    assert not lookups.in_fpds("ZZ123426D0007")
    with pytest.raises(RuntimeError):
        lookups.in_fpds("ZZ123426D0007")


def test_others_signed_reads_every_page_and_keeps_the_same_type(monkeypatch):
    first = [entry(f"ZZ123426C001{i}") for i in range(9)] + [entry("ZZ123426F0001")]
    asked = answer(monkeypatch, feed(*first), feed(entry("ZZ123426C0007"), entry("ZZ123426C0020"), entry("0001")))
    assert lookups.others_signed(rec()) == {f"ZZ123426C001{i}" for i in range(9)} | {"ZZ123426C0020"}
    assert [q["start"] for q in asked] == [0, 10]
    assert asked[0]["q"] == ('VENDOR_NAME:"EXAMPLE WIDGETS" CONTRACTING_OFFICE_ID:"ZZ1234" '
                             'SIGNED_DATE:[2026/01/01,2026/05/01] MODIFICATION_NUMBER:"0"')


# ── what is set aside ────────────────────────────────────────────────────

@pytest.mark.parametrize("awardee", ["Multiple Awardees Springfield", "SEE_ATTACHED_DOCUMENT Boise", "See description USA",
                                     "11 Awardees, see list", "Various"])
def test_a_notice_for_several_companies_is_set_aside(awardee):
    assert run.set_aside(rec(awardee=awardee), {"ZZ1234"}, set(), {}) == run.NO_COMPANY


def test_a_named_company_is_not():
    assert run.set_aside(rec(awardee="Seeger Widgets"), {"ZZ1234"}, set(), {}) == ""


def test_an_office_that_mostly_does_not_report():
    five = {f"ZZ123426C000{i}" for i in range(5)}
    assert run.mostly_absent(five, set(sorted(five)[:4])) == {"ZZ1234"}
    assert run.mostly_absent(five, set(sorted(five)[:3])) == set()
    assert run.mostly_absent(set(sorted(five)[:4]), five) == set()       # too few to say


# ── a whole run ──────────────────────────────────────────────────────────

GONE, STILL, BACK, IN_API, TYPO, TWIN, STRANGER, NEW, ELSEWHERE, AGAIN, AGAIN2 = (
    "ZZ123426C0001", "ZZ123426C0002", "ZZ123426C0003", "ZZ123426C0004", "ZZ123426C0050", "ZZ123426C0051",
    "YY999926C0001", "ZZ123426C0006", "ZZ123426C0060",
    "ZZ123426C0070", "ZZ123426C0081")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A made-up mirror (one fiscal year, two copies), SAM.gov, API and FPDS."""
    copies = {"old": [(GONE, "Gone Co", "2026-01-01", 9e7), (BACK, "Back Co", "2026-01-01", 9e7)],
              "new": [(BACK, "Back Co", "2026-01-01", 9e7), (TWIN, "Twin Co", "2026-03-01", 30e6)]}
    for commit, rows in copies.items():
        parquet(tmp_path / f"{commit}.parquet", rows)
    # one purchase each, except AGAIN, which was announced under two numbers
    announced = [(BACK, "Back Co"), (IN_API, "Api Co"), (TYPO, "Twin Co"), (STRANGER, "Far Co"), (NEW, "New Co"),
                 (ELSEWHERE, "Else Co"), (AGAIN, "Again Co"), (AGAIN2, "Again Co")]
    monkeypatch.setattr(run.releases, "manifest_now", lambda: {"contracts/2026/All": {}, "contracts/2026/097": {}})
    monkeypatch.setattr(run.releases, "file_url", lambda product, fy, commit: str(tmp_path / f"{commit}.parquet"))
    monkeypatch.setattr(mirror, "connect", lambda token: duckdb.connect())
    monkeypatch.setattr(mirror, "head", lambda: "new")
    monkeypatch.setattr(mirror, "copies_at", lambda commit, years: {2026: commit})
    monkeypatch.setattr(notices, "stream", lambda url: [
        {**ROW, "AwardNumber": n, "Awardee": who, "Title": f"Widgets for the {who} depot", "Sol#": n}
        for n, who in announced])
    monkeypatch.setattr(lookups, "in_usaspending", lambda numbers, today: {IN_API} & set(numbers))
    monkeypatch.setattr(lookups, "in_fpds", lambda number: number == NEW)
    monkeypatch.setattr(lookups, "others_signed", lambda r: {"YY999925C1111", "ZZ123426C0099"} if r["number"] == ELSEWHERE else {NEW})
    monkeypatch.setattr(lookups, "order_in_fpds", lambda number: False)
    monkeypatch.setattr(accounts, "agency_ids", lambda: {"099": 7})
    monkeypatch.setattr(accounts, "ready", lambda agency, fy, deadline: "url")
    monkeypatch.setattr(accounts, "download", lambda url: {GONE})
    return tmp_path


def test_a_run_from_a_baseline(world, capsys):
    run.main(["--baseline", "old", "--out", str(world / "out")])
    rows = {r["number"]: r for r in csv.DictReader(open(world / "out" / "awards.csv"))}
    assert {n: (r["status"], r["kind"], r["in_fpds"]) for n, r in rows.items()} == {
        GONE: ("missing", "removed", "False"), NEW: ("in FPDS only", "announced", "True"),
        AGAIN: ("set aside", "announced", "False"), AGAIN2: ("set aside", "announced", "False"),
        ELSEWHERE: ("set aside", "announced", "False"), TYPO: ("set aside", "announced", ""), STRANGER: ("set aside", "announced", "")}
    assert rows[AGAIN]["note"] == f"same purchase, company and amount announced as {AGAIN2}"
    assert rows[ELSEWHERE]["note"] == "same company, office and type within 60 days: ZZ123426C0099"
    assert rows[TYPO]["note"] == f"probably {TWIN}" and rows[STRANGER]["note"] == run.NO_OFFICE
    assert (rows[GONE]["account_rows"], rows[GONE]["notices"], rows[NEW]["notices"]) == ("2026", "0", "1")
    assert (rows[NEW]["office_announced"], rows[NEW]["office_missing"]) == ("7", "1")
    state = json.loads((world / "out" / "state.json").read_text())
    assert state["commit"] == "new" and set(state["missing"]) == {GONE, NEW}
    printed = capsys.readouterr().out
    assert "missing: 2, new: 2" in printed and not any(n in printed for n in rows)       # the logs are public


def test_the_next_run_reports_only_what_changed(world):
    old = {n: {**rec(n), "in_fpds": False, "first_reported": "2026-11-25", "account_checked": [2026],
               "account_rows": []} for n in (STILL, BACK)}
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
    look = next(s for s in steps if s.get("name") == "Look for missing awards")
    assert look["env"] == {"HF_TOKEN": "${{ secrets.HF_TOKEN }}"}
    assert steps[-1]["with"]["name"] == "missing-awards"


def test_every_column_after_the_source_is_explained():
    table = (ROOT / "usaspending_missing" / "README.md").read_text()
    assert not [c for c in report.COLUMNS[report.COLUMNS.index("source") + 1:] if f"`{c}`" not in table]


def answers(monkeypatch, codes):
    """A download whose status address gives these HTTP codes in turn, finished once it gives 200."""
    def reply(code, body):
        r = requests.Response()
        r.status_code, r._content = code, json.dumps(body).encode()
        return r
    left = iter(codes)
    monkeypatch.setattr(accounts.requests, "post", lambda *a, **k: reply(200, {"file_name": "f.zip", "file_url": "url"}))
    monkeypatch.setattr(accounts.requests, "get", lambda *a, **k: reply(next(left), {"status": "finished"}))
    monkeypatch.setattr(accounts.time, "sleep", lambda s: None)


def test_status_404_just_after_asking_is_polled_again(monkeypatch):
    answers(monkeypatch, [404, 404, 200])
    assert accounts.ready(7, 2022, time.time() + 60) == "url"


def test_status_404_that_stays_still_fails(monkeypatch):
    answers(monkeypatch, [404] * (accounts.NOT_FOUND_POLLS + 1))
    with pytest.raises(requests.HTTPError):
        accounts.ready(7, 2022, time.time() + 60)
