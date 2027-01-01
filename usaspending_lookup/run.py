"""Look up contracts from DoD's daily announcements in USAspending and FPDS.

Run: python run.py   (writes reports/<time>.json and updates not_found.csv)"""
import datetime as dt
import json
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

import announcements
import corrections
import fpds
import ledger
import typos
import usaspending

HERE = Path(__file__).parent
LEDGER = HERE / "not_found.csv"


def window(today, min_age_days, lookback_days):
    """Announcement dates to check: lookback_days ending min_age_days ago."""
    end = today - dt.timedelta(days=min_age_days)
    return end - dt.timedelta(days=lookback_days), end


def require_fresh(frame, today, max_age_days):
    """Stop if the announcements dataset has stopped updating."""
    newest = frame.date.max()
    if (today - newest).days > max_age_days:
        raise SystemExit(f"announcements dataset ends {newest}; it has stopped updating")


def near_numbers(row, rows):
    """Recorded numbers close to this one and held by the same company, each marked if it clears the miss as a typo."""
    near = typos.variants(row.number, set(rows.number.str[:6]))
    return [{"number": other, "how": near[other], "clears": typos.clears(row.number, other, near[other], row.date, started)}
            for other, (recipient, started) in usaspending.records(near).items()
            if typos.same_company(recipient, row.segment)]


def find_control(row, rows, not_found, settings):
    """A number that both sources do have, from the same office and of the same type, announced within
    control_within_days of this one and old enough to be public; or None."""
    newest = settings["today"] - dt.timedelta(days=settings["min_age_days"])
    span = dt.timedelta(days=settings["control_within_days"])
    pool = rows[(rows.number.str[:6] == row.number[:6]) & (rows.number.str[8] == row.number[8])
                & rows.date.between(row.date - span, min(row.date + span, newest)) & ~rows.number.isin(not_found)]
    pool = pool.drop_duplicates("number", keep="last")
    order = sorted(zip(pool.number, pool.date), key=lambda p: abs((p[1] - row.date).days))[:settings["controls_to_try"]]
    found = usaspending.records([n for n, _ in order])
    return next(((n, d) for n, d in order if n in found and fpds.has_record(n)), None)


def classify(row, rows, notices, not_found, settings):
    """Say what a number that the award search did not find really is."""
    if announcements.is_placeholder(row.number):
        return {"result": "placeholder"}
    correction = corrections.withdrawn_by(row, notices)
    if correction is not None:
        return {"result": "corrected_by_dod", "notice": correction}
    if fpds.has_record(row.number):
        return {"result": "in_fpds_only"}
    mentioned = usaspending.keyword_hits(row.number)
    if row.number in mentioned:
        return {"result": "found_by_keyword"}
    if mentioned:
        return {"result": "mentioned_on_other_records", "records": mentioned[:10]}
    near = near_numbers(row, rows)
    if any(n["clears"] for n in near):
        return {"result": "likely_typo", "near_numbers": near}
    control = find_control(row, rows, not_found, settings)
    if control is None:
        return {"result": "no_control", "near_numbers": near}
    return {"result": "not_found", "control": control[0], "control_announced": control[1].isoformat(),
            "near_numbers": near}


def describe(row, rows, today):
    return {"number": row.number, "company": row.company, "value": None if pd.isna(row.value) else int(row.value),
            "announced": row.date.isoformat(), "link": row.link,
            "times_announced": int((rows.number == row.number).sum()),
            "may_be_late": (today - row.date).days < 130}


def check(wanted, rows, frame, settings):
    """Look up each wanted row; return one record per number that the award search did not find."""
    notices = corrections.notices(frame)
    not_found = set(wanted.number) - set(usaspending.records(wanted.number))
    return [{**describe(row, rows, settings["today"]), **classify(row, rows, notices, not_found, settings)}
            for row in wanted[wanted.number.isin(not_found)].itertuples()]


def present(numbers):
    """Which of these previously listed numbers are in either source."""
    found = set(usaspending.records(numbers))
    return found | {n for n in numbers if n not in found and fpds.has_record(n)}


def recheck(table, today):
    """Look up every listed number again; return the table and the numbers that appeared or vanished."""
    watched = table[table.status != "rejected"]
    there = present(watched.number.tolist())
    appeared = sorted(watched[watched.status.isin(["open", "vanished"]) & watched.number.isin(there)].number)
    vanished = sorted(watched[(watched.status == "appeared") & ~watched.number.isin(there)].number)
    table = ledger.mark_vanished(ledger.mark_appeared(table, there, today), there)
    return table, appeared, vanished


def read_settings():
    settings = json.loads((HERE / "config.json").read_text())
    settings["today"] = dt.datetime.now(ZoneInfo("America/New_York")).date()
    return settings


def main():
    settings = read_settings()
    today = settings["today"]
    frame = announcements.load(settings["dataset"])
    require_fresh(frame, today, settings["max_dataset_age_days"])
    rows = announcements.mentions(frame)
    start, end = window(today, settings["min_age_days"], settings["lookback_days"])
    pattern = announcements.keyword_pattern(settings["keywords"], settings["case_sensitive_keywords"])
    wanted = announcements.candidates(rows, pattern, start, end, settings["waiver_office_prefixes"])
    if wanted.empty:
        raise SystemExit("no candidate contracts in the window; check the dataset and keywords")

    table, appeared, vanished = recheck(ledger.read(LEDGER), today)
    wanted = wanted[~wanted.number.isin(table.number)]
    results = check(wanted, rows, frame, settings)
    unfound = [r for r in results if r["result"] == "not_found"]
    aside = [r for r in results if r["result"] != "not_found"]

    report = {"run_on": today.isoformat(), "announced_from": start.isoformat(), "announced_to": end.isoformat(),
              "checked": len(wanted), "not_found_by_award_search": len(results), "new_not_found": unfound,
              "set_aside": aside, "appeared_since_listed": appeared, "vanished_again": vanished}
    (HERE / "reports").mkdir(exist_ok=True)
    stamp = dt.datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d-%H%M%S-%f")
    (HERE / "reports" / f"{stamp}.json").write_text(json.dumps(report, indent=1))
    ledger.write(ledger.add(table, unfound, today), LEDGER)
    print(f"announced {start} to {end}: checked {len(wanted)}, new not found {len(unfound)}, "
          f"appeared {len(appeared)}, vanished again {len(vanished)}")
    print("set aside:", dict(Counter(r["result"] for r in aside)))
    print("not found but no control (could be a whole office not reporting):",
          [r["number"] for r in aside if r["result"] == "no_control"])


if __name__ == "__main__":
    main()
