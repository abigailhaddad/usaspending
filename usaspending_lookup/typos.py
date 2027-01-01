"""Is a number that isn't on record a mistyped one that is?"""
import datetime as dt
import re
import string

ALNUM = string.digits + string.ascii_uppercase
STOP = set("THE AND INC LLC CORP CORPORATION COMPANY CO LTD LP LLP JV JOINT VENTURE GROUP SERVICES SERVICE SYSTEMS SYSTEM "
           "TECHNOLOGIES TECHNOLOGY SOLUTIONS INTERNATIONAL FEDERAL GOVERNMENT OF USA US".split())
GENERIC = set("GENERAL AMERICAN UNITED NATIONAL ADVANCED GLOBAL FIRST DEFENSE APPLIED PACIFIC ATLANTIC INTEGRATED".split())


def words(name):
    clean = re.sub(r"[^A-Z0-9 ]", " ", str(name).upper().replace("&", " AND ").replace("'", ""))
    return [w[:-1] if len(w) > 3 and w.endswith("S") and w not in STOP else w for w in clean.split()]


def same_company(recipient, segment):
    """True if the recipient's distinctive first word (two words if the first is generic) is in the announcement."""
    key = [w for w in words(recipient) if w not in STOP and len(w) > 1]
    if not key:
        return False
    need = 2 if key[0] in GENERIC else 1
    have = set(words(segment))
    return all(w in have for w in key[:need])


def variants(number, offices):
    """{near number: how it differs}: one character, an adjacent swap, another year or type, or a similar office code."""
    out = {}
    for i in range(13):
        for char in ALNUM:
            if char != number[i]:
                out[number[:i] + char + number[i + 1:]] = "one character"
    for i in range(12):
        if number[i] != number[i + 1]:
            out[number[:i] + number[i + 1] + number[i] + number[i + 2:]] = "swapped"
    for year in range(5, 28):
        for kind in "ACDFGPM":
            out.setdefault(f"{number[:6]}{year:02d}{kind}{number[9:]}", "year or type")
    for office in offices:
        if sum(a != b for a, b in zip(office, number[:6])) == 2:
            out.setdefault(office + number[6:], "office code")
    out.pop(number, None)
    return out


def clears(number, other, how, announced, started):
    """Strong enough to call it a typo: a swap, O/0 or I/1, or a record that starts within 14 days of the announcement."""
    differences = [{a, b} for a, b in zip(number, other) if a != b]
    look_alike = len(differences) == 1 and differences[0] in ({"O", "0"}, {"I", "1"})
    close_date = bool(started) and abs((dt.date.fromisoformat(started) - announced).days) <= 14
    return how == "swapped" or look_alike or close_date
