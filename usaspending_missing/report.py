"""The files a run leaves: report.md to read, awards.csv with everything it looked at and why, state.json for the next
run. Nothing here is printed: this repo's logs are public."""
from __future__ import annotations

import csv
import json
from pathlib import Path

COLUMNS = ["number", "status", "kind", "first_reported", "amount", "award_date", "awardee", "sub_tier", "office",
           "note", "source", "in_fpds", "order_in_fpds", "notices", "modification", "order",
           "same_award", "cancelled", "later_award", "near_number",
           "account_rows", "account_checked", "office_announced", "office_missing", "others_missing_pct", "office_p"]
LISTS = ("account_rows", "account_checked")
INTRO = ("Large federal contract awards that were announced on SAM.gov, or were in an earlier copy of USAspending's "
         "archive, and that USAspending does not have now. A number can be mistyped, an award cancelled, or a record "
         "left out under FAR 4.606. The amount is usually a ceiling, not money spent. Every column of awards.csv is "
         "filled by a fixed rule (usaspending_missing/README.md); nobody has checked these by hand.")


def years(fys: list[int]) -> str:
    return " ".join(str(fy) for fy in sorted(fys))


def facts(r: dict) -> list[str]:
    """What else the public files show about one award, in the order of awards.csv."""
    out = [f"printed in {r['notices']} SAM.gov notices"]
    out += ["an order under it is in FPDS"] if r["order_in_fpds"] else []
    out += [f"[{kind.replace('_', ' ')}]({r[kind]})" for kind in ("modification", "order", "later_award") if r[kind]]
    out += [f"account spending in FY {years(r['account_rows'])}"] if r["account_rows"] else []
    return out + ([r["note"]] if r["note"] else [])


def line(r: dict) -> str:
    return (f"- **{r['number']}**: {r['awardee']}, ${r['amount'] / 1e6:,.1f} million, {r['award_date']}, "
            f"{r['sub_tier']} ({r['office']}); [source]({r['source']}); " + "; ".join(facts(r)))


def cells(r: dict) -> dict:
    return {**r, **{c: years(r[c]) for c in LISTS if c in r}}


def section(title: str, records: list[dict]) -> str:
    rows = sorted(records, key=lambda r: -r["amount"])
    return f"## {title}\n\n" + ("\n".join(line(r) for r in rows) or "None.") + "\n"


def text(missing: list[dict], aside: int, back: list[str], today: str) -> str:
    new = [r for r in missing if r["first_reported"] == today]
    old = [r for r in missing if r["first_reported"] != today]
    return "\n".join([
        f"# Awards missing from USAspending, {today}\n", INTRO + "\n",
        section("New: announced, not in USAspending or FPDS",
                [r for r in new if r["kind"] == "announced" and not r["in_fpds"]]),
        section("New: removed from USAspending, not in FPDS",
                [r for r in new if r["kind"] == "removed" and not r["in_fpds"]]),
        section("New: in FPDS but not in USAspending (often a loading gap)", [r for r in new if r["in_fpds"]]),
        "## No longer missing\n\n" + ("\n".join(f"- {n}" for n in back) or "None.") + "\n",
        f"{len(old)} more were reported before and are still missing. {aside} were set aside with a "
        "likely explanation; both lists are in awards.csv, and the second is worth a look: the reason is a guess.\n"])


def write(out: Path, missing: list[dict], aside: list[dict], back: list[str], commit: str, today: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(text(missing, len(aside), back, today))
    with open(out / "awards.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows([{**cells(r), "status": "in FPDS only" if r["in_fpds"] else "missing"} for r in missing] + [{**r, "status": "set aside"} for r in aside])
    (out / "state.json").write_text(json.dumps({"missing": {r["number"]: r for r in missing}, "commit": commit},
                                               indent=1))
