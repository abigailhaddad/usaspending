"""Spending that agencies report by account ("File C") for award numbers with no award record.

USAspending's account download puts File C rows it can't match to an award in a file named Unlinked. A missing number
there was funded and entered in the agency's own financial system. It doesn't say why the award record is absent, and
the rows of different periods overlap, so amounts are not added up.

A download is one agency and one fiscal year and can take half an hour to come out of USAspending's queue. They are asked for
one at a time, those that cover the most awards first, for HOURS a run. account_checked lists the years read so far
and account_rows the years that had the number; a year not reached, or whose download failed at USAspending's end,
stays unchecked and is asked for next time.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import tempfile
import time
import zipfile
from collections import Counter

import requests

from usaspending_archive.archive_index import _post
from usaspending_digest import releases

API = "https://api.usaspending.gov/api/v2/download/"
# Money for an award shows up in the year it was made or the two after.
YEARS = 3
HOURS = 4
POLL_SECONDS = 30
# The status address can answer 404 for a download that was only just asked for.
NOT_FOUND_POLLS = 10


def agency_ids() -> dict[str, int]:
    """Agency code -> the id the download wants."""
    groups = _post("list_agencies/", {"type": "account_agencies"})["agencies"]
    return {a["toptier_code"]: a["toptier_agency_id"] for g in groups.values() for a in g}


def last_closed_year(today: dt.date) -> int:
    """The newest fiscal year whose final account submissions are published (due 45 days after it ends)."""
    d = today - dt.timedelta(days=60)
    return d.year if d.month >= 10 else d.year - 1


def unchecked(record: dict, today: dt.date) -> list[tuple[str, int]]:
    """The (agency code, fiscal year) downloads that could still show this award."""
    first = releases.fy_of(dt.date.fromisoformat(record["award_date"]))
    last = min(first + YEARS - 1, last_closed_year(today))
    return [(record["agency_code"], fy) for fy in range(first, last + 1) if fy not in record["account_checked"]]


def ready(agency_id: int, fy: int, deadline: float) -> str | None:
    """Ask for one download and wait for it: its address, or None if it failed or the time ran out."""
    body = {"account_level": "treasury_account", "file_format": "csv",
            "filters": {"fy": str(fy), "period": "12", "submission_types": ["award_financial"], "agency": str(agency_id)}}
    r = requests.post(API + "accounts/", json=body, timeout=120)
    r.raise_for_status()
    job = r.json()
    not_found = 0
    while time.time() < deadline:
        s = requests.get(API + "status/", params={"file_name": job["file_name"]}, timeout=120)
        if s.status_code == 404 and not_found < NOT_FOUND_POLLS:
            not_found += 1
            time.sleep(POLL_SECONDS)
            continue
        s.raise_for_status()
        if s.json()["status"] == "finished":
            return job["file_url"]
        if s.json()["status"] == "failed":
            return None
        time.sleep(POLL_SECONDS)
    return None


def unlinked_numbers(archive) -> set[str]:
    """Every contract number in a download's Unlinked files, and every number named as its parent."""
    out: set[str] = set()
    with zipfile.ZipFile(archive) as z:
        for name in z.namelist():
            if "_Unlinked_" in name:
                for row in csv.DictReader(io.TextIOWrapper(z.open(name), "utf-8")):
                    out |= {re.sub(r"[^A-Z0-9]", "", row[c].upper()) for c in ("award_id_piid", "parent_award_id_piid")}
    return out - {""}


def download(url: str) -> set[str]:
    with tempfile.TemporaryFile() as f:
        with requests.get(url, stream=True, timeout=120) as r:
            r.raise_for_status()
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
        return unlinked_numbers(f)


def check(records: list[dict], today: dt.date) -> None:
    """Add to each record's account_checked and account_rows."""
    ids, deadline = agency_ids(), time.time() + HOURS * 3600
    wanted = Counter(pair for r in records for pair in unchecked(r, today) if pair[0] in ids)
    done = 0
    for (code, fy), _ in sorted(wanted.items(), key=lambda kv: (-kv[1], kv[0])):
        if time.time() > deadline:
            break
        url = ready(ids[code], fy, deadline)
        if url:
            numbers, done = download(url), done + 1
            for r in records:
                if (code, fy) in unchecked(r, today):
                    r["account_checked"].append(fy)
                    r["account_rows"] += [fy] if r["number"] in numbers else []
    print(f"account downloads read: {done} of {len(wanted)}", flush=True)
