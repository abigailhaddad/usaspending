"""Lookups in the FPDS public Atom feed. Anything that isn't a feed (a block or error page) stops the run,
so it can never be counted as "no records"."""
import time

import requests

URL = "https://www.fpds.gov/ezsearch/FEEDS/ATOM"


def entry_count(field, number):
    """Entries on the feed's first page for field:"number"."""
    response = requests.get(URL, params={"FEEDNAME": "PUBLIC", "q": f'{field}:"{number}"'}, timeout=120)
    response.raise_for_status()
    if "<feed" not in response.text:
        raise SystemExit(f"FPDS did not return a feed for {number}: {response.text[:200]!r}")
    time.sleep(2)
    return response.text.count("<entry>")


PARENT_TYPES = "ADG"  # agreements that orders are placed under


def has_record(number):
    """True if FPDS has the number itself or, for an indefinite-delivery contract (type A, D or G), an order under it."""
    fields = ["PIID", "REF_IDV_PIID"] if number[8] in PARENT_TYPES else ["PIID"]
    return any(entry_count(field, number) for field in fields)
