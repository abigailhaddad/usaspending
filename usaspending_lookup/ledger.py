"""not_found.csv: every number already listed. Status is open, appeared (now in the data), vanished (appeared, then went
again) or rejected (set by hand, with a note, when review finds an explanation). No number is listed twice."""
import pandas as pd

COLUMNS = ["number", "company", "value", "announced", "link", "control", "first_listed", "status", "appeared_on", "note"]


def read(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False)[COLUMNS]


def mark_appeared(table, present, today):
    """Mark open and vanished rows whose numbers are now in the public data."""
    hit = table.number.isin(present) & table.status.isin(["open", "vanished"])
    table.loc[hit, "status"] = "appeared"
    table.loc[hit, "appeared_on"] = today.isoformat()
    return table


def mark_vanished(table, present):
    """Mark rows that had appeared and are no longer in the public data."""
    table.loc[~table.number.isin(present) & (table.status == "appeared"), "status"] = "vanished"
    return table


def add(table, unfound, today):
    """Append newly listed numbers as open rows."""
    new = pd.DataFrame([{"number": m["number"], "company": m["company"],
                         "value": "" if m["value"] is None else str(m["value"]), "announced": m["announced"],
                         "link": m["link"], "control": m["control"], "first_listed": today.isoformat(),
                         "status": "open", "appeared_on": "", "note": ""} for m in unfound], columns=COLUMNS)
    return pd.concat([table, new], ignore_index=True)


def write(table, path):
    table.to_csv(path, index=False, lineterminator="\n")
