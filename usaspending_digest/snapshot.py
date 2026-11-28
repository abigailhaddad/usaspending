"""Local copies of the columns the digest reads, one file per (product, fiscal year, Hugging Face commit).

DuckDB reads only these columns from the pinned Hugging Face copy (range requests) and writes them to the cache, so
a re-run reads from disk. A fiscal year that had not started at a release (Copy.commit is None) is an empty table
with the same columns.
"""
from __future__ import annotations

from pathlib import Path

import duckdb

from usaspending_archive.compact_serve import reload_dedupe_select

from . import releases

COLUMNS = {
    "contracts": ["contract_transaction_unique_key", "contract_award_unique_key", "award_id_piid",
                  "modification_number", "parent_award_id_piid", "federal_action_obligation", "action_date",
                  "awarding_agency_code", "awarding_agency_name", "awarding_sub_agency_name", "recipient_name",
                  "recipient_uei", "action_type_code", "action_type", "award_type_code",
                  "product_or_service_code_description", "initial_report_date", "last_modified_date",
                  "usaspending_permalink"],
    "assistance": ["assistance_transaction_unique_key", "assistance_award_unique_key", "award_id_fain",
                   "award_id_uri", "modification_number", "federal_action_obligation", "action_date",
                   "awarding_agency_code", "awarding_agency_name", "awarding_sub_agency_name", "recipient_name",
                   "recipient_uei", "action_type_code", "assistance_type_code", "record_type_code", "cfda_number",
                   "cfda_title", "initial_report_date", "last_modified_date", "usaspending_permalink"],
}
KEY = {"contracts": "contract_transaction_unique_key", "assistance": "assistance_transaction_unique_key"}
AWARD = {"contracts": "contract_award_unique_key", "assistance": "assistance_award_unique_key"}
# Enough to tell which of a release's rows were already in the previous one (for the oldest copy a digest reads).
MATCH_COLUMNS = {p: [KEY[p], AWARD[p], "modification_number", "action_date", "federal_action_obligation",
                     "last_modified_date"] for p in releases.PRODUCTS}


def _q(c: str) -> str:
    return '"' + c.replace('"', '""') + '"'


def fetch(con: duckdb.DuckDBPyConnection, copy: releases.Copy, cache: Path, columns: list[str]) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    tag = "match" if columns == MATCH_COLUMNS[copy.product] else "full"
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


def views(con: duckdb.DuckDBPyConnection, plan: dict, cache: Path) -> None:
    """Two views per (role, product) over both fiscal years: <role>_<product>_raw, every row as published, and
    <role>_<product>, the same rows less the contract transactions USAspending re-published inside a reload window
    (compact_serve.RELOAD_WINDOWS, the rule the serve layer uses, each window checked against FPDS)."""
    for role in ("cur", "prev", "prev2"):
        for p in releases.PRODUCTS:
            cps = [plan["copies"].get((role, p, fy)) for fy in plan["fys"]]
            if any(c is None for c in cps):
                continue
            cols = MATCH_COLUMNS[p] if role == "prev2" else COLUMNS[p]
            files = [str(fetch(con, c, cache, cols)) for c in cps]
            con.execute(f"CREATE OR REPLACE VIEW {role}_{p}_raw AS SELECT * FROM read_parquet({files!r})")
            sel = reload_dedupe_select(f"{role}_{p}_raw") if p == "contracts" else f"SELECT * FROM {role}_{p}_raw"
            con.execute(f"CREATE OR REPLACE VIEW {role}_{p} AS {sel}")
