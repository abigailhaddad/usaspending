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

METHOD = """\
USAspending republishes its Award Data Archive (files.usaspending.gov/award_data_archive) about once a month: \
every prime contract and financial assistance transaction, one set of files per fiscal year, all stamped with that \
cycle's date. github.com/abigailhaddad/usaspending copies the archive to \
huggingface.co/datasets/abigailhaddad/usaspending-bulk-awards as Parquet, checking daily, and the dataset's history \
keeps every earlier month's copy. This email reports what changed from one month's archive to the next. A job in \
the same repository checks daily and builds the email once all four files it reads (contracts and assistance, for \
the fiscal year the archive date falls in and the one before) carry a new archive date. It sends only for an \
archive that reached the copy in the past 14 days and has not been sent, so old months are never sent late.

What "new" means: a transaction (USAspending's transaction unique key) in this month's files that was not in last \
month's, less rows USAspending re-published under a new key. Those are rows whose new key repeats a row already in \
last month's files on award, modification number, action date and amount, and contract rows dropped by the same \
rule the dataset's serve layer uses for USAspending's November 2026 reload, when it added a second copy of about \
15,600 FY2026 Defense contract transactions that FPDS records once \
(github.com/fedspendingtransparency/usaspending-api/issues/4855); the same reload added about 19,200 more to the \
FY2025 file, which the email's totals don't read. The email says how many rows it set aside. Only \
the two fiscal years above are read, so late reports dated in older fiscal years are not included.

Rows identical to another row: each month the job also lists every row in that month's files that is identical to \
another row, in reports/duplicates/ in the same repository (a summary page and a CSV with one line per copy: \
transaction keys, award, award link, action date, amount and the file it came from). It checks every file that \
carries the month's archive date, including an older fiscal year USAspending regenerated that month. "Identical" \
means the same award, modification number, action date and amount, or the same transaction key. Three kinds are \
listed: a new key identical to another row whose key was already in last month's files (a second copy under a new \
key); a transaction key that appears more than once; and new rows identical to another new row. The email leaves \
out the first kind (as above) and extra copies of a repeated key, keeping one. It counts the third kind and says \
how many there are: in November 2026, FPDS had a separate record (a different transaction number) for each row in \
12 of 12 contract groups checked, and USAspending's API listed every row as its own transaction in 12 of 12 \
assistance groups (they differ in the record's URI or CFDA number). The exception is contract rows dropped by the \
reload rule above, which are left out. The email links to the report whenever there are any. When a month has \
1,000 or more such rows (second copies, repeated keys and contract rows repeating another new row) or $1 billion or \
more in absolute amounts, the job opens an issue in the repository so they can be looked at and reported to \
USAspending.

Dollars are federal_action_obligation, the amount each transaction obligated, added up. A negative amount is a \
deobligation; the totals are net of them, and the email gives the deobligations separately. Loans and loan \
guarantees carry no obligation in that field (their face value and subsidy cost are separate), so they add \
nothing to the dollar totals. A new award is one whose first transaction is new this month: modification 0 of a \
contract award (indefinite-delivery vehicles are left out), or an assistance action of type "new award" (codes A, \
A1, A2) that is not an aggregate record of many recipients, and that had no transaction in last month's files. \
Its amount is every transaction it has in this month's files. Assistance awards whose first transaction is not a \
"new award" action, such as the quarterly Medicaid grants to states, which USAspending records as continuations, \
are in the dollar totals but not counted as new awards. Contract terminations are new transactions with FPDS action type E, F or X \
(terminate for default, for convenience, for cause). Agencies are USAspending's awarding agency, grouped by code. \
Award links go to the award's page on usaspending.gov.

Late reporting: agencies report late, and Defense Department contract actions are published after a 90-day delay, \
so each month's new transactions are spread over many months of action dates. The email compares this month's \
new transactions only with last month's new transactions, each measured against the month before it, so both are \
at the same stage. It does not compare with a year earlier.

The email is written entirely by code; no AI is used. The opening names the largest relative change among new \
contract and assistance obligations, deobligations, new awards, contract terminations, and the agencies with the \
biggest rise and fall (dollar changes of at least $1 billion, from at least $250 million; count changes of at \
least 100, from at least 20). The bullets give each change from last month, and say which agency obligated the \
most only when that changed. When either release is the first after the fiscal year ends on Sept. 30, the \
opening says so: month-to-month changes then partly reflect year-end spending, and there is no year-earlier release \
to compare with. Code: github.com/abigailhaddad/usaspending (usaspending_digest/).
"""


def footer() -> str:
    return f"How this is made, and past editions: {SITE}/{SLUG}/#how"


def text() -> str:
    return METHOD


def write(root: Path) -> Path:
    p = root / "methods" / f"{SLUG}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text(), encoding="utf-8")
    return p


if __name__ == "__main__":
    print(write(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
