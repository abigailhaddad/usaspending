"""Find large contract awards that were announced or published once and are not in USAspending now.

    python -m usaspending_missing.run --baseline <dataset commit> --sam-years 2025,2026,2027 --out out/   # first run
    python -m usaspending_missing.run --state previous/state.json --out out/                              # monthly

1. SAM.gov award notices of --min-amount or more (notices.py), plus awards in an earlier copy of a mirror file and not
   in the present one (mirror.py), plus everything still open in --state.
2. Drop each one the mirror has, then each one the USAspending API has.
3. Set aside the rest that have an innocent reason: an office with no award in USAspending at all (it doesn't report,
   or the code is mistyped), or a twin that looks like the award meant.
4. Ask FPDS about what is left, and write the report (report.py). Only counts are printed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

import duckdb

from usaspending_digest import releases
from usaspending_digest.snapshot import connect

from . import lookups, mirror, notices, report

NO_OFFICE = "no award from this office code in USAspending"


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


def split(records: list[dict], offices: set[str], twins: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """(missing, set aside), each set-aside record with a note saying why."""
    notes = {r["number"]: NO_OFFICE if r["number"][:6] not in offices
             else f"probably {twins[r['number']]}" if r["number"] in twins else "" for r in records}
    return ([r for r in records if not notes[r["number"]]],
            [{**r, "note": notes[r["number"]]} for r in records if notes[r["number"]]])


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="usaspending-missing")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--state", type=Path, help="state.json from the last run")
    group.add_argument("--baseline", help="start over with no state: everything counts as new, and removals are "
                                          "counted from this commit of the Hugging Face dataset")
    ap.add_argument("--sam-years", help="archived SAM.gov fiscal years, comma-separated (default: this one and the last)")
    ap.add_argument("--min-amount", type=float, default=25e6)
    ap.add_argument("--out", type=Path, default=Path("out"))
    a = ap.parse_args(argv)
    today = dt.date.today()
    fy = releases.fy_of(today)
    sam_years = [int(y) for y in a.sam_years.split(",")] if a.sam_years else [fy - 1, fy]
    state = json.loads(a.state.read_text()) if a.state else {"missing": {}, "commit": a.baseline}
    con = connect()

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
    missing, aside = split(left, {n[:6] for n in have}, twins)

    known = state["missing"]
    missing = [{**r, "in_fpds": lookups.in_fpds(r["number"]),
                "first_reported": known.get(r["number"], {}).get("first_reported", today.isoformat())}
               for r in missing]
    back = sorted(set(known) - {r["number"] for r in missing})
    report.write(a.out, missing, aside, back, commit, today.isoformat())
    print(f"missing: {len(missing)}, new: {sum(r['number'] not in known for r in missing)}, "
          f"in FPDS: {sum(r['in_fpds'] for r in missing)}, set aside: {len(aside)}, no longer missing: {len(back)}")


if __name__ == "__main__":
    main()
