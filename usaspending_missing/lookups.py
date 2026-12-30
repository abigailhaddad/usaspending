"""Ask the live sources about a few award numbers: the USAspending API (newer than the mirror) and FPDS, which feeds
it. One request at a time; any refusal or error stops the run."""
from __future__ import annotations

import datetime as dt
import re
import time
import xml.etree.ElementTree as ET

import requests

from usaspending_archive.recent import AWARD_TYPES

API = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
FPDS = "https://www.fpds.gov/ezsearch/FEEDS/ATOM"
FPDS_NS = {"a": "http://www.w3.org/2005/Atom", "f": "https://www.fpds.gov/FPDS"}
FPDS_PAGE = 10
PAUSE_SECONDS = 2
# How far apart a notice's award date and the signing of the award it means can be.
SIGNED_DAYS = 60
BATCH = 100
# The API takes contracts and contract vehicles in separate requests.
GROUPS = ([t for t in AWARD_TYPES["Contracts"] if not t.startswith("IDV")],
          [t for t in AWARD_TYPES["Contracts"] if t.startswith("IDV")])


def request_body(numbers: list[str], types: list[str], page: int, today: dt.date) -> dict:
    return {"filters": {"award_ids": numbers, "award_type_codes": types,
                        "time_period": [{"start_date": "2007-10-01", "end_date": today.isoformat()}]},
            "fields": ["Award ID"], "limit": 100, "page": page, "sort": "Award ID", "order": "asc"}


def award_ids(numbers: list[str], types: list[str], today: dt.date) -> set[str]:
    """Which of these numbers the API has, for one group of award types."""
    out, page, more = set(), 1, True
    while more:
        r = requests.post(API, json=request_body(numbers, types, page, today), timeout=120)
        r.raise_for_status()
        out |= {re.sub(r"[^A-Z0-9]", "", x["Award ID"].upper()) for x in r.json()["results"]}
        more, page = r.json()["page_metadata"]["hasNext"], page + 1
        time.sleep(PAUSE_SECONDS)
    return out


def in_usaspending(numbers: list[str], today: dt.date) -> set[str]:
    return {n for i in range(0, len(numbers), BATCH) for types in GROUPS
            for n in award_ids(numbers[i:i + BATCH], types, today)}


def feed(query: str, start: int = 0) -> ET.Element:
    """One page of FPDS's public feed."""
    r = requests.get(FPDS, params={"FEEDNAME": "PUBLIC", "q": query, "start": start}, timeout=120)
    r.raise_for_status()
    time.sleep(PAUSE_SECONDS)
    root = ET.fromstring(r.content)
    if root.tag != f"{{{FPDS_NS['a']}}}feed":
        raise RuntimeError("FPDS did not answer with its Atom feed")
    return root


def own_numbers(page: ET.Element) -> list[str]:
    """The award number of each entry (its own, not its vehicle's)."""
    out = []
    for entry in page.iterfind("a:entry", FPDS_NS):
        own = entry.find(".//f:awardContractID/f:PIID", FPDS_NS)
        own = own if own is not None else entry.find(".//f:IDVID/f:PIID", FPDS_NS)
        if own is not None:
            out.append(own.text.strip().upper())
    return out


def in_fpds(number: str) -> bool:
    return number in own_numbers(feed(f'PIID:"{number}"'))


def order_in_fpds(number: str) -> bool:
    """Does FPDS have an order that names this number as its vehicle?"""
    return bool(own_numbers(feed(f'REF_IDV_PIID:"{number}"')))


def vendor_words(awardee: str) -> str:
    """The first two words of a company name, as FPDS's vendor search takes them."""
    words = re.sub(r"[^A-Z0-9 &]", " ", re.sub(r"^THE ", "", awardee.upper())).split()
    return " ".join(words[:2])


def others_signed(record: dict) -> set[str]:
    """New awards FPDS shows to the same company, from the same office, of the same type (the letter in the number),
    signed within SIGNED_DAYS of this one."""
    day, span = dt.date.fromisoformat(record["award_date"]), dt.timedelta(days=SIGNED_DAYS)
    query = (f'VENDOR_NAME:"{vendor_words(record["awardee"])}" CONTRACTING_OFFICE_ID:"{record["office_code"]}" '
             f'SIGNED_DATE:[{day - span:%Y/%m/%d},{day + span:%Y/%m/%d}] MODIFICATION_NUMBER:"0"')
    out, start, more = set(), 0, True
    while more:
        page = own_numbers(feed(query, start))
        out |= {n for n in page if len(n) > 8 and n[8] == record["number"][8]}
        more, start = len(page) == FPDS_PAGE, start + FPDS_PAGE
    return out - {record["number"]}
