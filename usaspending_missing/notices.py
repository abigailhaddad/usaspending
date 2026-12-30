"""Large awards announced on SAM.gov, from its public Contract Opportunities files (no key needed).

SAM.gov publishes one CSV per fiscal year of archived notices (over a gigabyte each) and one of active notices. They
are streamed and never written to disk. Contact columns are not kept.

A record is a dict: number (the award number, as USAspending would write it), candidates (every number the notice
could mean), kind ("announced" here, "removed" in mirror.py), awardee, office, sub_tier, award_date, amount, source, note.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re

import requests

SAM = "https://sam.gov/api/prod/fileextractservices/v1/api/download/Contract%20Opportunities/"
ACTIVE = SAM + "datagov/ContractOpportunitiesFullCSV.csv?privacy=Public"
ARCHIVED = SAM + "Archived%20Data/FY{}_archived_opportunities.csv?privacy=Public"
# DoD actions reach FPDS and USAspending 90 days late by rule, so a younger award is not missing yet.
MIN_AGE_DAYS = 90
# FAR 4.1603: office (6), fiscal year (2), type letter (never I or O), serial (4 to 8). Left out on purpose: B, Q and R
# (solicitations), L (leases, which many offices don't report) and the 9 that marks an other transaction agreement
# (USAspending doesn't publish them).
TYPE = "[ACDE-HJKMNPS-Z]"
NUMBER = re.compile(rf"^[A-Z0-9]{{6}}(\d{{2}}){TYPE}([A-Z0-9]{{4,8}})$")
TAIL = re.compile(rf"\d{{2}}{TYPE}[A-Z0-9]{{4}}$")
# All zeros, or X's or a word standing in for a serial not yet known.
PLACEHOLDER = re.compile(r"^[0X]+$|XX|00X$|MULT|ATTACH")
# Agencies whose contracts are left out of FPDS by law or waiver.
INTELLIGENCE = ("NATIONAL GEOSPATIAL-INTELLIGENCE AGENCY", "DEFENSE INTELLIGENCE AGENCY", "NATIONAL SECURITY AGENCY",
                "NATIONAL RECONNAISSANCE OFFICE", "CENTRAL INTELLIGENCE AGENCY",
                "OFFICE OF THE DIRECTOR OF NATIONAL INTELLIGENCE")

csv.field_size_limit(10**8)


def stream(url: str):
    """Rows of a remote CSV. A connection cut short raises (urllib3 checks the length)."""
    r = requests.get(url, stream=True, timeout=120)
    r.raise_for_status()
    r.raw.decode_content = True
    r.raw.auto_close = False   # TextIOWrapper reads once more after the last byte
    yield from csv.DictReader(io.TextIOWrapper(r.raw, encoding="latin-1", newline=""))


def amount(text: str) -> float:
    """The notice's dollar figure; 0 when it is blank or not a number (the field is free text)."""
    digits = text.replace(",", "").replace("$", "").strip()
    return float(digits) if re.fullmatch(r"\d+(\.\d*)?", digits) else 0.0


def is_number(text: str, award_date: dt.date) -> bool:
    """Could this be a real award number? Not a placeholder serial, and not from a year after the award."""
    m = NUMBER.match(text)
    return bool(m) and not PLACEHOLDER.search(m[2]) and int(m[1]) <= award_date.year % 100 + 1


def candidates(typed: str, office_code: str) -> list[str]:
    """Every award number a notice's free-text field could mean, as typed first, then with common slips mended:
    letter O or I for a digit, an office code that lost or gained a character (the notice carries its own), an extra zero
    in the serial, and an order number run on to its vehicle's."""
    typed = typed.upper()
    parts = [re.sub(r"[^A-Z0-9]", "", p) for p in re.split(r"[,;/&\s:()#]+", typed)]
    out = [p for p in parts if 8 <= len(p) <= 17 and sum(c.isdigit() for c in p) >= 4]
    whole = re.sub(r"[^A-Z0-9]", "", typed)   # typed with spaces: "ABC123 24 C 0001"
    if 11 <= len(whole) <= 17:
        out.append(whole)
    out += [p[:6] + p[6:].replace("O", "0").replace("I", "1") for p in out]
    out += [office_code + TAIL.search(p)[0] for p in out if not NUMBER.match(p) and TAIL.search(p)]
    out += [p[:9] + p[10:] for p in out if len(p) == 14 and p[9] == "0"]
    out += [p[:13] for p in out if len(p) == 17]
    return list(dict.fromkeys(out))


def record(row: dict, min_amount: float, today: dt.date) -> dict | None:
    """One notice as a record, or None if it is small, recent, an intelligence agency's or names no usable number."""
    if amount(row["Award$"]) < min_amount or not row["AwardDate"]:
        return None
    award_date = dt.date.fromisoformat(row["AwardDate"][:10])
    if (today - award_date).days < MIN_AGE_DAYS or row["Sub-Tier"].upper().startswith(INTELLIGENCE):
        return None
    named = candidates(row["AwardNumber"], row["AAC Code"].upper())
    usable = [n for n in named if is_number(n, award_date)]
    if not usable:
        return None
    return {"number": usable[0], "candidates": named, "kind": "announced", "awardee": row["Awardee"].strip(),
            "office": row["Office"], "sub_tier": row["Sub-Tier"], "award_date": award_date.isoformat(),
            "amount": amount(row["Award$"]), "source": f"https://sam.gov/opp/{row['NoticeId']}/view",
            "note": "" if usable[0] == named[0] else f"typed as {row['AwardNumber'].strip()}"}


def announced(urls: list[str], min_amount: float, today: dt.date) -> dict[str, dict]:
    """number -> record, over every file. A number announced twice keeps its first notice."""
    out: dict[str, dict] = {}
    for url in urls:
        for row in stream(url):
            r = record(row, min_amount, today)
            if r:
                out.setdefault(r["number"], r)
    return out
