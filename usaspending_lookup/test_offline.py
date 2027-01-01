"""Logic test with made-up announcements and stubbed websites. It does NOT test the live sites: check_controls.py does.

Run: python test_offline.py"""
import datetime as dt
import json
import shutil
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

import announcements
import fpds
import ledger
import run
import typos
import usaspending

TODAY = dt.datetime.now(ZoneInfo("America/New_York")).date()
ANNOUNCED = TODAY - dt.timedelta(days=200)
FAR_START = (ANNOUNCED - dt.timedelta(days=400)).isoformat()
NEAR_START = ANNOUNCED.isoformat()

# number -> (recipient, start date) on record in the stubbed USAspending
USAS = {"W911AA24C0001": ("ACME DATA INC", NEAR_START), "W911AA24C0021": ("KBR LLC", FAR_START),
        "W911AA23C0030": ("YEARCO LLC", NEAR_START), "W911AA23C0040": ("NEIGHBOR LLC", FAR_START),
        "W911CC24D0005": ("OTHER CORP", NEAR_START), "W911EE14C0001": ("OLD CORP", FAR_START),
        "W911FF24C0001": ("STEADY LLC", NEAR_START)}
FPDS = {("PIID", n) for n in ["W911AA24C0001", "W911CC24D0005", "W911DD24C0001", "W911EE14C0001", "W911FF24C0001"]}
FPDS.add(("REF_IDV_PIID", "W911AA24A0009"))  # only an order under this agreement is in FPDS


def paragraph(number, company, days_ago=200, words="software", money="$1.2 billion", text=None):
    hyphenated = f"{number[:6]}-{number[6:8]}-{number[8]}-{number[9:]}"
    return {"date": TODAY - dt.timedelta(days=days_ago), "company": company, "link": "https://example.invalid/" + number,
            "text": text or f"{company}, Town, Virginia, was awarded a {money} contract for {words} ({hyphenated})."}


FRAME = pd.DataFrame([
    paragraph("W911AA24C0001", "Acme Data Inc."),                                    # found
    paragraph("W911AA24C0002", "Gone Systems Inc.", words="machine-learning"),       # not found
    paragraph("W911AA24C0012", "KBR LLC"),                                           # swap typo of ...0021
    paragraph("W911AA24C0030", "Yearco LLC"),                                        # year typo, record starts that week
    paragraph("W911AA24C0040", "Neighbor LLC"),                                      # near number, too weak to clear
    paragraph("W911AA24C0044", "Fixed Inc."),                                        # DoD corrects it
    paragraph("W911AA24C0044", "Fixed Inc.", days_ago=199,
              text="CORRECTION: The contract announced for Fixed Inc. listed an incorrect contract number "
                   "W911AA-24-C-0044."),
    paragraph("W911AA24C000X", "Placeholder Inc."),
    paragraph("W911AA24A0009", "Agreement Inc."),                                    # order in FPDS
    paragraph("W911BB24C0001", "Lonely Inc."),                                       # no control
    paragraph("W911DD24C0001", "Fpds Only Inc."),                                    # in FPDS only
    paragraph("W911EE24C0002", "Stopped Office Inc."),                               # only control is ten years old
    paragraph("W911EE14C0001", "Old Corp", days_ago=3600, words="boots"),
    paragraph("W911FF24C0002", "Busy Gone Inc."),                                    # newer numbers must not crowd out
    paragraph("W911FF24C0001", "Steady LLC", days_ago=210, words="boots"),
    *[paragraph(f"W911FF24C01{i:02d}", "New Inc.", days_ago=5, words="boots") for i in range(25)],
    paragraph("W911AA24C0004", "Boots Inc.", words="boots"),                         # no keyword
    paragraph("HHM40224C0001", "Intel Inc."),                                        # waiver office
])


def fake_search(field, values):
    if field == "keywords":
        return []
    return [{"Award ID": n, "Recipient Name": USAS[n][0], "Start Date": USAS[n][1]} for n in values if n in USAS]


class Feed:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


def fake_get(url, params, timeout):
    field, number = params["q"].split(":")
    return Feed("<feed>" + ("<entry>" if (field, number.strip('"')) in FPDS else "") + "</feed>")


def newest_report(folder):
    return json.loads(max((folder / "reports").glob("*.json")).read_text())


def main():
    tmp = Path(tempfile.mkdtemp())
    shutil.copy(run.HERE / "config.json", tmp)
    ledger.write(pd.DataFrame(columns=ledger.COLUMNS), tmp / "not_found.csv")
    run.HERE, run.LEDGER = tmp, tmp / "not_found.csv"
    announcements.load = lambda dataset: FRAME.copy()
    usaspending.search, usaspending.time.sleep = fake_search, lambda s: None
    fpds.requests.get, fpds.time.sleep = fake_get, lambda s: None

    run.main()
    report = newest_report(tmp)
    unfound = {m["number"]: m for m in report["new_not_found"]}
    assert sorted(unfound) == ["W911AA24C0002", "W911AA24C0040", "W911FF24C0002"], report
    assert unfound["W911AA24C0002"]["control"] == "W911AA24C0001"
    assert unfound["W911AA24C0002"]["value"] == 1_200_000_000
    assert [n["number"] for n in unfound["W911AA24C0040"]["near_numbers"]] == ["W911AA23C0040"]
    assert unfound["W911FF24C0002"]["control"] == "W911FF24C0001"
    assert {r["number"]: r["result"] for r in report["set_aside"]} == {
        "W911AA24C0012": "likely_typo", "W911AA24C0030": "likely_typo", "W911AA24C0044": "corrected_by_dod",
        "W911AA24C000X": "placeholder", "W911BB24C0001": "no_control", "W911DD24C0001": "in_fpds_only",
        "W911EE24C0002": "no_control", "W911AA24A0009": "in_fpds_only"}, report

    run.main()  # a second run must not list anything again
    assert newest_report(tmp)["new_not_found"] == []
    USAS["W911AA24C0002"] = ("GONE SYSTEMS INC", NEAR_START)  # now it appears
    run.main()
    assert newest_report(tmp)["appeared_since_listed"] == ["W911AA24C0002"]
    del USAS["W911AA24C0002"]  # and goes again
    run.main()
    assert newest_report(tmp)["vanished_again"] == ["W911AA24C0002"]
    assert ledger.read(tmp / "not_found.csv").set_index("number").status["W911AA24C0002"] == "vanished"

    fpds.requests.get = lambda url, params, timeout: Feed("<html>blocked</html>")
    try:
        fpds.has_record("W911AA24C0002")
    except SystemExit:
        pass
    else:
        raise AssertionError("a block page was counted as no records")
    listed = ("Alpha Corp., Reston, Virginia (W911AA-24-D-0011); Bravo Data LLC, Troy, Michigan "
              "(W911AA-24-D-0013), will share")
    assert announcements.segment_and_company(listed, "W911AA24D0013", "Alpha Corp.")[1] == "Bravo Data LLC"
    assert announcements.numbers("W911QX-23-D-0012 and W911QX-23-R-0001") == ["W911QX23D0012"]
    assert typos.same_company("L3HARRIS TECHNOLOGIES, INC.", "L3Harris Technologies Inc.")
    assert not typos.same_company("GENERAL DYNAMICS CORP", "General Electric Co.")
    shutil.rmtree(tmp)
    print("offline test passed")


if __name__ == "__main__":
    main()
