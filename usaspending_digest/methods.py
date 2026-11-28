"""How the USAspending awards email is made. Shown on data-stories.abigailhaddad.com/usaspending/#how (from
methods/usaspending.md, which `python -m usaspending_digest.methods` writes); each email ends with one line linking
there. Keep this in step with releases.py, facts.py, render.py and run.py; tests/test_usaspending_digest.py checks
the committed file matches this module.
"""
from __future__ import annotations

import sys
from pathlib import Path

SITE = "https://data-stories.abigailhaddad.com"
SLUG = "usaspending"
REPO = "https://github.com/abigailhaddad/usaspending"   # the one place the repo URL is written

G = f"{REPO}/blob/main"

# One sentence and a bullet per step, each linking to the file that does it. Thresholds and rules stay in the code,
# not here, so this page can't drift from it (tests/test_usaspending_digest.py checks).
METHOD = f"""\
This monthly email reports what changed from one month's USAspending Award Data Archive to the next: new contract \
and assistance transactions, new awards, deobligations and contract terminations, by agency.

- Data: [USAspending's Award Data Archive](https://files.usaspending.gov/award_data_archive/), copied to a \
[Hugging Face dataset](https://huggingface.co/datasets/abigailhaddad/usaspending-bulk-awards) by \
[the refresh job]({G}/usaspending_archive/backfill.py)
- New this month: transactions not in last month's files, less rows USAspending re-published under a new key \
([usaspending_digest/facts.py]({G}/usaspending_digest/facts.py))
- Duplicates: rows identical to another row are listed each month in \
[reports/duplicates/](https://github.com/abigailhaddad/usaspending/tree/main/reports/duplicates) \
([usaspending_digest/duplicates.py]({G}/usaspending_digest/duplicates.py))
- Writing: code only, with fixed rules for what the opening names \
([usaspending_digest/render.py]({G}/usaspending_digest/render.py))
- Checks: an email is sent only for a new archive month that has not been sent \
([usaspending_digest/run.py]({G}/usaspending_digest/run.py))
- Caveat: USAspending sometimes reloads data and adds second copies of rows it already published; the email sets \
those aside and says how many, and every month's repeated rows are listed in \
[reports/duplicates/](https://github.com/abigailhaddad/usaspending/tree/main/reports/duplicates)
- Caveat: agencies report late, so a month's new transactions are spread over many months of action dates; the \
email compares them only with the previous month's new transactions
"""


def footer() -> str:
    return f"[How this is made]({SITE}/{SLUG}/#how) · [Code]({REPO})"


def text() -> str:
    return METHOD


def write(root: Path) -> Path:
    p = root / "methods" / f"{SLUG}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text(), encoding="utf-8")
    return p


if __name__ == "__main__":
    print(write(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
