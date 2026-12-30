"""The files a run leaves: report.md to read, awards.csv with everything it looked at and why, state.json for the next
run. Nothing here is printed: this repo's logs are public."""
from __future__ import annotations

import csv
import json
from pathlib import Path

COLUMNS = ["number", "status", "kind", "in_fpds", "first_reported", "amount", "award_date", "awardee", "sub_tier",
           "office", "note", "source"]
INTRO = ("Large federal contract awards that were announced on SAM.gov, or were in an earlier copy of USAspending's "
         "archive, and that USAspending does not have now. Absence is not evidence of wrongdoing: a number can be "
         "mistyped, an award cancelled, or a record lawfully withheld (FAR 4.606). Check each one by hand before "
         "using it. The amount is usually a ceiling, not money spent.")


def line(r: dict) -> str:
    fpds = "in FPDS" if r["in_fpds"] else "not in FPDS either"
    return (f"- **{r['number']}**: {r['awardee']}, ${r['amount'] / 1e6:,.1f} million, {r['award_date']}, "
            f"{r['sub_tier']} ({r['office']}); {fpds}; [source]({r['source']})"
            + (f"; {r['note']}" if r["note"] else ""))


def section(title: str, records: list[dict]) -> str:
    rows = sorted(records, key=lambda r: -r["amount"])
    return f"## {title}\n\n" + ("\n".join(line(r) for r in rows) or "None.") + "\n"


def text(missing: list[dict], aside: int, back: list[str], today: str) -> str:
    new = [r for r in missing if r["first_reported"] == today]
    old = [r for r in missing if r["first_reported"] != today]
    return "\n".join([
        f"# Awards missing from USAspending, {today}\n", INTRO + "\n",
        section("New: announced, not in USAspending", [r for r in new if r["kind"] == "announced"]),
        section("New: removed from USAspending", [r for r in new if r["kind"] == "removed"]),
        "## No longer missing\n\n" + ("\n".join(f"- {n}" for n in back) or "None.") + "\n",
        f"{len(old)} more were reported before and are still missing. {aside} were set aside for an innocent "
        "reason; both lists are in awards.csv, and the second is worth a look: the reason is a guess.\n"])


def write(out: Path, missing: list[dict], aside: list[dict], back: list[str], commit: str, today: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(text(missing, len(aside), back, today))
    with open(out / "awards.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows([{**r, "status": "missing"} for r in missing] + [{**r, "status": "set aside"} for r in aside])
    (out / "state.json").write_text(json.dumps({"missing": {r["number"]: r for r in missing}, "commit": commit},
                                               indent=1))
