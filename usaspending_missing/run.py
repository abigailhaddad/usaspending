"""Find large contract awards that were announced or published once and are not in USAspending now.

    python -m usaspending_missing.run --baseline <dataset commit> --sam-years 2025,2026,2027 --out out/   # first run
    python -m usaspending_missing.run --state previous/state.json --out out/                              # monthly

1. SAM.gov award notices of --min-amount or more (notices.py), plus awards in an earlier copy of a mirror file and not
   in the present one (mirror.py), plus everything still open in --state.
2. Drop each one the mirror has, then each one the USAspending API has.
3. Set aside the rest that have a likely explanation (set_aside, signed_elsewhere and announced_again below): a notice
   for several companies at once, an office that mostly doesn't report, another award that looks like the one meant, or
   a purchase that was cancelled or awarded again.
4. Look up what else the public files say about each one left (evidence.py, accounts.py, FPDS) and write the report
   (report.py). Only counts are printed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import json
import os
import re
from collections import Counter
from pathlib import Path

import duckdb

from usaspending_digest import releases

from . import accounts, evidence, lookups, mirror, notices, report

SAM_YEARS = 6   # this fiscal year and the five before
# An awardee field that names no company: the notice covers several awards and its number stands in for them.
SEVERAL = re.compile(r"\bMULTIPLE\b|\bVARIOUS\b|\bAWARDEES\b|^TBD|^SEE\b.*(ATTACH|DESCRIPTION|BELOW|LIST|NOTICE)")
# An office with this many announced awards, over three quarters of them absent, doesn't report the kind of award
# it announces.
MIN_OFFICE, MOSTLY = 5, 0.75
NO_OFFICE = "no award from this office code in USAspending"
MOSTLY_ABSENT = "most awards this office announces are not in USAspending"
NO_COMPANY = "the notice names several companies or none"


def contract_years(manifest: dict) -> list[int]:
    return sorted(int(k.split("/")[1]) for k in manifest if k.startswith("contracts/") and k.endswith("/All"))


def removals(con: duckdb.DuckDBPyConnection, before: str, now: str, years: list[int], min_amount: float) -> dict:
    """Large awards gone from any year's file between two dataset commits."""
    old, new = mirror.copies_at(before, years), mirror.copies_at(now, years)
    out: dict[str, dict] = {}
    for fy in sorted(old):
        if old[fy] != new[fy]:
            url = releases.file_url("contracts", fy, before)
            out |= mirror.removed(con, url, releases.file_url("contracts", fy, now), min_amount, url)
    return out


def absent(records: list[dict], found: set[str]) -> list[dict]:
    return [r for r in records if not found & set(r["candidates"])]


def mostly_absent(named: set[str], left: set[str]) -> set[str]:
    """Office codes where over MOSTLY of the announced awards are absent."""
    announced, absences = Counter(n[:6] for n in named), Counter(n[:6] for n in named & left)
    return {o for o, k in absences.items() if announced[o] >= MIN_OFFICE and k > announced[o] * MOSTLY}


def set_aside(r: dict, offices: set[str], unreported: set[str], twins: dict[str, str]) -> str:
    """Why this one probably isn't missing, or ''."""
    if SEVERAL.search(r["awardee"].upper().replace("_", " ")):
        return NO_COMPANY
    if r["number"][:6] not in offices:
        return NO_OFFICE
    if r["number"][:6] in unreported:
        return MOSTLY_ABSENT
    return f"probably {twins[r['number']]}" if r["number"] in twins else ""


def signed_elsewhere(r: dict, named: set[str]) -> str:
    """The same, from FPDS: another award to the company by the same office, of the same type and time, that has no
    notice of its own. A big company and a big office can have several, so the note gives the most similar number."""
    others = lookups.others_signed(r) - named if r["kind"] == "announced" else set()
    if not others:
        return ""
    alike = max(sorted(others), key=lambda n: difflib.SequenceMatcher(None, n, r["number"]).ratio())
    return f"same company, office and type within {lookups.SIGNED_DAYS} days: {alike}"


def announced_again(r: dict) -> str:
    """The same, from other notices for the same purchase."""
    if r["cancelled"]:
        return f"a later notice for the same purchase reports a cancellation or termination: {r['cancelled']}"
    return f"same purchase, company and amount announced as {r['same_award']}" if r["same_award"] else ""


def sort_out(records: list[dict], reasons: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """(kept, set aside with the reason as its note)."""
    return ([r for r in records if not reasons[r["number"]]],
            [{**r, "note": reasons[r["number"]]} for r in records if reasons[r["number"]]])


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="usaspending-missing")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--state", type=Path, help="state.json from the last run")
    group.add_argument("--baseline", help="start over with no state: everything counts as new, and removals are "
                                          "counted from this commit of the Hugging Face dataset")
    ap.add_argument("--sam-years", help="archived SAM.gov fiscal years, comma-separated "
                                        f"(default: the last {SAM_YEARS})")
    ap.add_argument("--min-amount", type=float, default=25e6)
    ap.add_argument("--out", type=Path, default=Path("out"))
    a = ap.parse_args(argv)
    today = dt.date.today()
    fy = releases.fy_of(today)
    sam_years = [int(y) for y in a.sam_years.split(",")] if a.sam_years else list(range(fy - SAM_YEARS + 1, fy + 1))
    state = json.loads(a.state.read_text()) if a.state else {"missing": {}, "commit": a.baseline}
    con = mirror.connect(os.environ.get("HF_TOKEN"))   # huggingface_hub reads the same variable

    years = contract_years(releases.manifest_now())
    commit = mirror.head()
    gone = removals(con, state["commit"], commit, years, a.min_amount)
    print(f"removed from a mirror file since the last comparison: {len(gone)}", flush=True)
    urls = [notices.ARCHIVED.format(y) for y in sam_years] + [notices.ACTIVE]
    named = notices.announced(urls, a.min_amount, today)
    print(f"announced on SAM.gov: {len(named)}", flush=True)

    records = list((gone | named | state["missing"]).values())
    first = releases.fy_of(min(dt.date.fromisoformat(r["award_date"]) for r in records))
    files = {y: releases.file_url("contracts", y, commit) for y in years}
    have = mirror.numbers_of(con, [files[y] for y in years if y >= first],
                             {n[:6] for r in records for n in r["candidates"]})
    left = absent(records, have)
    print(f"not in the mirror: {len(left)} of {len(records)}", flush=True)
    left = absent(left, lookups.in_usaspending(sorted({n for r in left for n in r["candidates"]}), today))
    print(f"not in the USAspending API either: {len(left)}", flush=True)
    twins = mirror.twins(con, [files[y] for y in mirror.twin_years(left, years)], left, set(named)) if left else {}
    offices, unreported = {n[:6] for n in have}, mostly_absent(set(named), {r["number"] for r in left})
    left, aside = sort_out(left, {r["number"]: set_aside(r, offices, unreported, twins) for r in left})
    left = [{**r, "in_fpds": lookups.in_fpds(r["number"])} for r in left]
    missing, more = sort_out(left, {r["number"]: "" if r["in_fpds"] else signed_elsewhere(r, set(named)) for r in left})
    aside += more
    seen = evidence.other_notices(urls, missing)
    missing = [{**r, **seen[r["number"]]} for r in missing]
    missing, more = sort_out(missing, {r["number"]: announced_again(r) for r in missing})
    aside += more

    known = state["missing"]
    closest = mirror.nearest(con, [files[y] for y in mirror.twin_years(missing, years)], missing) if missing else {}
    rates = evidence.office_rates(set(named), {r["number"] for r in missing})
    missing = [{**r, **rates.get(r["number"][:6], {}),
                "near_number": closest.get(r["number"], ""),
                "order_in_fpds": lookups.order_in_fpds(r["number"]),
                **{k: known[r["number"]][k] if r["number"] in known else new
                   for k, new in (("first_reported", today.isoformat()), ("account_checked", []), ("account_rows", []))}}
               for r in missing]
    accounts.check(missing, today)
    back = sorted(set(known) - {r["number"] for r in missing})
    report.write(a.out, missing, aside, back, commit, today.isoformat())
    print(f"missing: {len(missing)}, new: {sum(r['number'] not in known for r in missing)}, "
          f"in FPDS: {sum(r['in_fpds'] for r in missing)}, set aside: {len(aside)}, no longer missing: {len(back)}")


if __name__ == "__main__":
    main()
