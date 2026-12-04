"""Local copies of the columns the digest reads, one file per (product, fiscal year, Hugging Face commit).

DuckDB reads only these columns from the pinned Hugging Face copy (range requests) and writes them to the cache, so
a re-run reads from disk. A fiscal year that had not started at a release (Copy.commit is None) is an empty table
with the same columns.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import duckdb

from usaspending_archive.compact_serve import reload_dedupe_select

from . import releases

COLUMNS = {
    "contracts": ["contract_transaction_unique_key", "contract_award_unique_key", "award_id_piid",
                  "modification_number", "parent_award_id_piid", "federal_action_obligation", "action_date",
                  "awarding_agency_code", "awarding_agency_name", "awarding_sub_agency_name", "recipient_name",
                  "recipient_uei", "action_type_code", "action_type", "award_type_code",
                  "product_or_service_code_description", "transaction_description",
                  "prime_award_base_transaction_description", "initial_report_date", "last_modified_date",
                  "usaspending_permalink"],
    "assistance": ["assistance_transaction_unique_key", "assistance_award_unique_key", "award_id_fain",
                   "award_id_uri", "modification_number", "federal_action_obligation", "action_date",
                   "awarding_agency_code", "awarding_agency_name", "awarding_sub_agency_name", "recipient_name",
                   "recipient_uei", "action_type_code", "assistance_type_code", "record_type_code", "cfda_number",
                   "cfda_title", "transaction_description",
                   "prime_award_base_transaction_description", "initial_report_date", "last_modified_date", "usaspending_permalink"],
}
# Only the newest release's award list (facts.changes, full=True) shows an award's own description, so the previous
# release is read without these two columns (they are the biggest text columns).
DESCRIPTION_COLUMNS = ("transaction_description", "prime_award_base_transaction_description")
PREV_COLUMNS = {p: [c for c in cols if c not in DESCRIPTION_COLUMNS] for p, cols in COLUMNS.items()}
KEY = {"contracts": "contract_transaction_unique_key", "assistance": "assistance_transaction_unique_key"}
AWARD = {"contracts": "contract_award_unique_key", "assistance": "assistance_award_unique_key"}
# Enough to tell which of a release's rows were already in the previous one (for the oldest copy a digest reads).
MATCH_COLUMNS = {p: [KEY[p], AWARD[p], "modification_number", "action_date", "federal_action_obligation",
                     "last_modified_date"] for p in releases.PRODUCTS}


def _q(c: str) -> str:
    return '"' + c.replace('"', '""') + '"'


def fetch(con: duckdb.DuckDBPyConnection, copy: releases.Copy, cache: Path, columns: list[str]) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    # the tag names the column set, so a cache made before a column was added is never read as current
    tag = "match" if columns == MATCH_COLUMNS[copy.product] else "full" + hashlib.md5(",".join(columns).encode()).hexdigest()[:6]
    out = cache / f"{copy.product}_{copy.fy}_{copy.commit or 'empty'}_{tag}.parquet"
    if out.exists():
        return out
    tmp = out.with_suffix(".part")
    cols = ", ".join(_q(c) for c in columns)
    if copy.commit is None:
        types = {"federal_action_obligation": "DOUBLE", "action_date": "DATE", "initial_report_date": "DATE",
                 "last_modified_date": "DATE"}
        sel = ", ".join(f"CAST(NULL AS {types.get(c, 'VARCHAR')}) AS {_q(c)}" for c in columns)
        con.execute(f"COPY (SELECT {sel} LIMIT 0) TO '{tmp}' (FORMAT parquet)")
    else:
        url = releases.file_url(copy.product, copy.fy, copy.commit)
        con.execute(f"COPY (SELECT {cols} FROM read_parquet('{url}')) TO '{tmp}' (FORMAT parquet, COMPRESSION zstd)")
        n = con.execute(f"SELECT count(*) FROM read_parquet('{tmp}')").fetchone()[0]
        if copy.rows and n != copy.rows:
            tmp.unlink()
            raise ValueError(f"{copy.product} FY{copy.fy} at {copy.commit[:10]}: {n} rows, manifest says {copy.rows}")
    tmp.rename(out)
    return out


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    return con


def archive_name(copy: releases.Copy) -> str:
    """The USAspending archive file a copy came from, e.g. FY2026_All_Contracts_Full_20261106.zip."""
    return f"FY{copy.fy}_All_{copy.product.capitalize()}_Full_{copy.datestamp}.zip"


def _view(con, name: str, files: list[tuple[str, str]], p: str) -> None:
    """<name>_raw: every row as published, with source_file (the archive file it came from); <name>: the same rows
    less the contract transactions USAspending re-published inside a reload window (compact_serve.RELOAD_WINDOWS, the
    rule the serve layer uses, each window checked against FPDS)."""
    sel = " UNION ALL BY NAME ".join(f"SELECT *, '{label}' AS source_file FROM read_parquet('{f}')" for f, label in files)
    con.execute(f"CREATE OR REPLACE VIEW {name}_raw AS {sel}")
    dedup = reload_dedupe_select(f"{name}_raw") if p == "contracts" else f"SELECT * FROM {name}_raw"
    con.execute(f"CREATE OR REPLACE VIEW {name} AS {dedup}")


def views(con: duckdb.DuckDBPyConnection, plan: dict, cache: Path) -> None:
    """Two views per (role, product) over both fiscal years (see _view): cur, prev and prev2. For each other fiscal
    year whose file also carries this release's datestamp (plan["extra"]), xcur_<product><fy> and xprev_<product><fy>
    (that file's previous copy), read only by the duplicates report."""
    for role in ("cur", "prev", "prev2"):
        for p in releases.PRODUCTS:
            cps = [plan["copies"].get((role, p, fy)) for fy in plan["fys"]]
            if any(c is None for c in cps):
                continue
            cols = {"prev2": MATCH_COLUMNS, "prev": PREV_COLUMNS}.get(role, COLUMNS)[p]
            _view(con, f"{role}_{p}", [(str(fetch(con, c, cache, cols)), archive_name(c)) for c in cps], p)
    for p, fy in plan.get("extra", []):
        for role in ("xcur", "xprev"):
            c = plan["copies"][(role, p, fy)]
            _view(con, f"{role}_{p}{fy}", [(str(fetch(con, c, cache, COLUMNS[p])), archive_name(c))], p)
