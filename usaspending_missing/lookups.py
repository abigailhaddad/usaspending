"""Ask the live sources about a few award numbers: the USAspending API (newer than the mirror) and FPDS, which feeds
it. One request at a time; any refusal or error stops the run."""
from __future__ import annotations

import datetime as dt
import re
import time

import requests

from usaspending_archive.recent import AWARD_TYPES

API = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
FPDS = "https://www.fpds.gov/ezsearch/FEEDS/ATOM"
PAUSE_SECONDS = 2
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


def feed_has(xml: str, number: str) -> bool:
    if "<feed" not in xml:
        raise RuntimeError("FPDS did not answer with its Atom feed")
    return f"<ns1:PIID>{number}</ns1:PIID>" in xml


def in_fpds(number: str) -> bool:
    r = requests.get(FPDS, params={"FEEDNAME": "PUBLIC", "q": f'PIID:"{number}"'}, timeout=120)
    r.raise_for_status()
    time.sleep(PAUSE_SECONDS)
    return feed_has(r.text, number)
