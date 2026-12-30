"""What else the public files say about each missing number. Each function fills columns of awards.csv by a rule fixed
here; none of them changes which awards are listed.

  mentions       notices, modification, order    how many SAM.gov notices print the number, and the first that prints
                                                 a modification number next to it or names an order under it
  office_rates   office_announced, office_missing, others_missing_pct, office_p
"""
from __future__ import annotations

import math
import re

from . import notices

TEXT_COLUMNS = ("Title", "Sol#", "AwardNumber", "Description")
# An award number as people type it, with or without dashes; the last group may have an order number run on
# to it, and a modification number may follow at once.
PRINTED = re.compile(rf"(?<![A-Z0-9])[A-Z0-9]{{6}}[- ]?\d{{2}}[- ]?{notices.TYPE}[- ]?[A-Z0-9]{{4,8}}(?=(?:P0\d{{4}})?(?![A-Z0-9]))")
MODIFICATION = re.compile(r"(?:^|[^A-Z0-9])P0\d{4}(?![A-Z0-9])")
NEAR_CHARACTERS = 100
# An office is compared with the rest only if it announced this many large awards.
MIN_ANNOUNCED = 20


def printed(text: str) -> list[tuple[str, int, int]]:
    """(award number, start, end) for each one printed in a text."""
    return [(re.sub(r"[- ]", "", m[0]), m.start(), m.end()) for m in PRINTED.finditer(text)]


def orders(typed: str) -> set[str]:
    """The numbers a notice's award field places an order under: a vehicle named beside an order, or with an order
    number run on to it."""
    found = [n for n, _, _ in printed(typed.upper())]
    beside = {n for n in found if n[8] != "F"} if any(n[8] == "F" for n in found) else set()
    return beside | {n[:13] for n in found if len(n) == 17 and n[8] != "F"}


def read_notice(row: dict, wanted: set[str]) -> dict[str, dict]:
    """wanted number -> what this notice shows about it."""
    text = " ".join(row[c] for c in TEXT_COLUMNS).upper()
    out: dict[str, dict] = {}
    ordered = None
    for found, start, end in printed(text):
        number = found if found in wanted else found[:13]
        if number not in wanted:
            continue
        ordered = orders(row["AwardNumber"]) if ordered is None else ordered
        seen = out.setdefault(number, {"modification": False, "order": number in ordered})
        before, after = text[max(0, start - NEAR_CHARACTERS):start], text[end:end + NEAR_CHARACTERS]
        seen["modification"] |= bool(MODIFICATION.search(before) or MODIFICATION.search(after))
    return out


def mentions(urls: list[str], wanted: set[str]) -> dict[str, dict]:
    """number -> its three columns, from a second pass over the SAM.gov files. A notice in two files counts once."""
    ids: dict[str, set] = {n: set() for n in wanted}
    first: dict[str, dict] = {n: {"modification": "", "order": ""} for n in wanted}
    for url in urls:
        for row in notices.stream(url):
            for number, seen in read_notice(row, wanted).items():
                ids[number].add(row["NoticeId"])
                for kind, link in first[number].items():
                    if seen[kind] and not link:
                        first[number][kind] = notices.link(row)
    return {n: {"notices": len(ids[n]), **first[n]} for n in wanted}


def upper_tail(k: int, n: int, others_k: int, others_n: int) -> float:
    """Fisher's exact test, one-sided: the chance of k or more missing among the office's n if missing awards fell on
    offices at random."""
    total, missing = n + others_n, k + others_k
    ways = sum(math.comb(missing, i) * math.comb(total - missing, n - i) for i in range(k, min(n, missing) + 1))
    return ways / math.comb(total, n)


def office_rates(announced: set[str], missing: set[str]) -> dict[str, dict]:
    """office code -> how many of its announced awards are missing, against every other office. office_p is multiplied
    by the number of offices compared (at most 1), because all of them were looked at; it is blank for an office with
    fewer than MIN_ANNOUNCED."""
    count: dict[str, list[int]] = {}
    for number in announced:
        office = count.setdefault(number[:6], [0, 0])
        office[0] += 1
        office[1] += number in missing
    total, gone = len(announced), len(announced & missing)
    compared = sum(n >= MIN_ANNOUNCED for n, _ in count.values())
    return {office: {"office_announced": n, "office_missing": k,
                     "others_missing_pct": round(100 * (gone - k) / (total - n), 2) if total > n else "",
                     "office_p": float(f"{min(1, compared * upper_tail(k, n, gone - k, total - n)):.2g}")
                     if n >= MIN_ANNOUNCED else ""}
            for office, (n, k) in count.items()}
