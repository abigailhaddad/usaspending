"""What else the public files say about each missing number. Each function fills columns of awards.csv by a rule fixed
here. Only same_award and cancelled change what is listed: run.py sets those awards aside.

  other_notices  notices, modification, order    how many SAM.gov notices print the number, and the first that prints
                                                 a modification number next to it or names an order under it
                 same_award                      another number announced for the same purchase, company and amount
                 cancelled, later_award          the first later notice for the same purchase that reports a
                                                 cancellation or termination (perhaps of a replacement contract),
                                                 or that announces an award under another number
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
ENDED = r"(?:CANCEL+ED|RESCINDED|WITHDRAWN|TERMINATED)"
# Plain statements only: solicitations are full of terms about what happens if one is cancelled.
CANCELLED_TITLE = re.compile(rf"\b(?:{ENDED}|CANCEL+ATION)\b")
CANCELLED_TEXT = re.compile(rf"\b(?:HAS BEEN|HAVE BEEN|IS|WAS|IS BEING|HEREBY)(?: HEREBY)? {ENDED}\b")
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


def read_related(row: dict, record: dict) -> dict[str, str]:
    """What a notice for the same purchase shows about one record: any of the last three columns of other_notices."""
    out: dict[str, str] = {}
    typed = notices.candidates(row["AwardNumber"], row["AAC Code"].upper())
    another = next((n for n in typed if notices.NUMBER.match(n)), "") if not set(typed) & set(record["candidates"]) else ""
    if another and (notices.company(row["Awardee"]), notices.amount(row["Award$"])) == (
            notices.company(record["awardee"]), record["amount"]):
        out["same_award"] = another
    if row["PostedDate"][:10] > record["posted"]:
        text = re.sub(r"\s+", " ", row["Description"].upper())
        if CANCELLED_TITLE.search(row["Title"].upper()) or CANCELLED_TEXT.search(text):
            out["cancelled"] = notices.link(row)
        if another:
            out["later_award"] = notices.link(row)
    return out


def other_notices(urls: list[str], records: list[dict]) -> dict[str, dict]:
    """number -> its columns, from a second pass over the SAM.gov files. A notice in two files counts once."""
    wanted = {r["number"] for r in records}
    ids: dict[str, set] = {n: set() for n in wanted}
    out: dict[str, dict] = {n: dict.fromkeys(("modification", "order", "same_award", "cancelled", "later_award"), "")
                            for n in wanted}
    purchase: dict[str, list[dict]] = {}
    for r in records:
        for key in r["procurement"]:
            purchase.setdefault(key, []).append(r)
    for url in urls:
        for row in notices.stream(url):
            for number, seen in read_notice(row, wanted).items():
                ids[number].add(row["NoticeId"])
                for kind in seen:
                    out[number][kind] = out[number][kind] or (notices.link(row) if seen[kind] else "")
            for key in notices.procurement(row):
                for r in purchase.get(key, []):
                    for kind, found in read_related(row, r).items():
                        out[r["number"]][kind] = out[r["number"]][kind] or found
    return {n: {"notices": len(ids[n]), **out[n]} for n in wanted}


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
