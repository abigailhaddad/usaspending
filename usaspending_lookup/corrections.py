"""DoD's own CORRECTION notices that withdraw a contract number."""
import re

import pandas as pd

from announcements import numbers
from typos import STOP, words

WRONG = r"(?i)(?:incorrect|wrong)[^.]{0,60}number|number[^.]{0,40}(?:incorrect|wrong)"
DATE = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2}, 20\d\d"


def notices(frame):
    """Paragraphs that are corrections about a wrong number."""
    return frame[frame.text.str.match(r"(?i)\W*(correction|update)") & frame.text.str.contains(WRONG)]


def withdrawn_by(row, found):
    """Link of a notice that names the number, or names the announcement's date and company; else None."""
    for c in found.itertuples():
        dates = {pd.to_datetime(m, errors="coerce").date() for m in re.findall(DATE, c.text)}
        money = set(re.findall(r"\$\s?[\d,]+", c.text))
        key = [w for w in words(row.company) if w not in STOP]
        same_day = (row.date in dates and key and key[0] in set(words(c.text))
                    and (not money or any(m in row.text for m in money)))
        if (row.number in numbers(c.text) and row.date <= c.date) or same_day:
            return c.link if isinstance(c.link, str) else ""
    return None
