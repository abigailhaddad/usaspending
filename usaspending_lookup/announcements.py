"""DoD daily contract announcements, from the abigailhaddad/dod-daily-contracts dataset."""
import re

import pandas as pd
from huggingface_hub import HfFileSystem

DASH = r"[-\u2010\u2011\u2012\u2013\u2014\u2212]"
SEP = rf"(?:\s?{DASH}\s?)?"
NUMBER = re.compile(rf"(?<![A-Za-z0-9])([A-Z0-9]{{6}}){SEP}(\d{{2}}){SEP}([A-Z0-9]){SEP}([A-Z0-9]{{4}})(?![A-Za-z0-9])")
COUNTED = set("ACDEFGKMPV")  # types that should have a public award record
MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)(?:\s?(million|billion))?", re.I)
SCALE = {"": 1, "million": 1_000_000, "billion": 1_000_000_000}


def load(dataset):
    """Every announcement paragraph in the dataset."""
    fs = HfFileSystem()
    shards = sorted(fs.glob(f"{dataset}/*.parquet"))
    if not shards:
        raise SystemExit(f"no dataset shards under {dataset}")
    frame = pd.concat([pd.read_parquet(f"hf://{s}") for s in shards], ignore_index=True)
    frame["date"] = pd.to_datetime(frame["date"]).dt.date
    return frame


def numbers_at(text):
    """(number, position) for each contract number of a type that should have a public record."""
    for match in NUMBER.finditer(text):
        office, year, kind, serial = match.groups()
        if re.search("[A-Z]", office) and kind in COUNTED:
            yield office + year + kind + serial, match.start()


def numbers(text):
    return list(dict.fromkeys(n for n, _ in numbers_at(text)))


def is_placeholder(number):
    """A serial that stands for "not assigned", such as XXXX, 000X, 0000 or TBD1."""
    return bool(re.search(r"XX|TBD|^0000$|^\d+X+$", number[9:]))


def amount(text):
    """The first dollar amount in the paragraph, or None."""
    match = MONEY.search(text)
    if not match:
        return None
    return round(float(match.group(1).replace(",", "")) * SCALE[(match.group(2) or "").lower()])


def segment_and_company(text, number, fallback):
    """The part of the paragraph naming the holder of this number: the list item for multiple awards."""
    start = next((s for n, s in numbers_at(text) if n == number), None)
    if start is None:
        return text, fallback
    before = text[:start]
    piece = before.split(";")[-1]
    if ";" in before and len(piece) < 200 and piece.rstrip().endswith("("):
        company = re.sub(r"^\s*(and\s+)?", "", piece).split(",")[0].strip(" *(")
        return piece, company
    company = text.split(",")[0].strip(" *")
    return text[:start + 40], company if len(company) < 80 else fallback


def mention(number, row):
    """One contract number as one paragraph gives it."""
    company = row.company if isinstance(row.company, str) else ""
    segment, holder = segment_and_company(row.text, number, company)
    return {"number": number, "date": row.date, "company": holder, "segment": segment, "value": amount(row.text),
            "link": row.link if isinstance(row.link, str) else "", "text": row.text}


def mentions(frame):
    """One row per contract number per paragraph, oldest first."""
    rows = [mention(n, r) for r in frame.itertuples() for n in numbers(r.text)]
    return pd.DataFrame(rows).sort_values("date").reset_index(drop=True)


def keyword_pattern(keywords, case_sensitive_keywords):
    """One regex matching any keyword as a whole word, spaces or hyphens between words; the second list must match case."""
    plain = "|".join(r"[\s-]+".join(map(re.escape, k.split())) for k in keywords)
    exact = "|".join(map(re.escape, case_sensitive_keywords))
    return re.compile(rf"\b(?:(?i:{plain})|(?:{exact}))\b")


def candidates(rows, pattern, start, end, waiver_prefixes):
    """Keyword-matched contracts announced in the window: one row per number, its first announcement in the window."""
    inside = rows[rows.date.between(start, end) & rows.text.str.contains(pattern)]
    inside = inside[~inside.number.str.startswith(tuple(waiver_prefixes))]
    return inside.drop_duplicates("number")
