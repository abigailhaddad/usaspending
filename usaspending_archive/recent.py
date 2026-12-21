"""Stand in for a fiscal year's missing all-agency Full files.

2026-12-21: after the 12-13 outage (usaspending-api#4901) no FY2027 Full file was
listed at all. The Custom Bulk Download API still serves the same rows and the
same columns, so this asks it for every action in the fiscal year and writes it
where the all-agency file's parquet goes (<product>/fiscal_year=<fy>/agency=All),
for compact_serve to pick up unchanged. Contracts and assistance are asked for
separately, and each only while its own file is unlisted.

It is not a fallback the backfill takes on its own: it refuses while the archive
lists the real file, marks its manifest entry "source": "custom_download", and
the real file replaces that entry whatever its date (manifest.changed).

What differs from a Full file:
  * usaspending_permalink comes back as "localhost:3000/award/..."
    (usaspending-api#4912); rewritten here.
  * all-agency only; the per-agency partitions of the year are left as they were.

    python -m usaspending_archive.recent              # current FY
    python -m usaspending_archive.recent --no-upload --out DIR
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import tempfile
import time
import urllib.request
from pathlib import Path

import duckdb

from . import manifest
from .archive_index import API_BASE, ArchiveFile, current_fy, full_file_name
from .compact_serve import RESOLVE, compare_serve, describe_diff, parquet_summary
from .convert import csv_to_parquet
from .fetch import download_zip, extract_csvs
from .publish import publish_to_hf

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "metadata" / "manifest.json"
HF_REPO = os.environ.get("HF_REPO", "abigailhaddad/usaspending-bulk-awards")
SOURCE = "custom_download"
# Contracts and every IDV type. Leaving the IDV_ codes out silently drops the
# contract vehicles (a third of State's FY2027 rows, 2026-12-21).
# Assistance: FY2027 actions are coded F001-F010, and asking only for the older
# 02-11 returns a finished file with no rows (2026-12-21). Both are asked for, so
# a row still carrying an old code is not lost.
AWARD_TYPES = {
    "Contracts": ["A", "B", "C", "D", "IDV_A", "IDV_B", "IDV_B_A", "IDV_B_B",
                  "IDV_B_C", "IDV_C", "IDV_D", "IDV_E"],
    "Assistance": [f"F{n:03d}" for n in range(1, 11)] + [f"{n:02d}" for n in range(2, 12)],
}
KEY_COL = {"Contracts": "contract_transaction_unique_key",
           "Assistance": "assistance_transaction_unique_key"}
# A pull younger than this is left alone: the data behind it moves slowly and a
# new one means rebuilding the serve file.
MAX_AGE_DAYS = 6
BAD_PREFIX, GOOD_PREFIX = "localhost:3000/award/", "https://www.usaspending.gov/award/"
POLL_SECONDS, TIMEOUT_SECONDS = 30, 3600


def request_body(product: str, fy: int, today: datetime.date) -> dict:
    end = min(today, datetime.date(fy, 9, 30))
    return {"filters": {"prime_award_types": AWARD_TYPES[product], "date_type": "action_date",
                        "date_range": {"start_date": f"{fy - 1}-10-01", "end_date": end.isoformat()}},
            "file_format": "csv"}


def _json(url: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def custom_download(body: dict) -> tuple[str, int]:
    """(zip url, row count) once the API has built the file."""
    job = _json(API_BASE + "awards/", body)
    deadline = time.time() + TIMEOUT_SECONDS
    while True:
        status = _json(job["status_url"])
        if status["status"] == "finished":
            return status["file_url"], int(status["total_rows"])
        if status["status"] == "failed" or time.time() > deadline:
            raise RuntimeError(f"custom download {status['status']}: {status.get('message')}")
        time.sleep(POLL_SECONDS)


def build(product: str, csvs: list[Path], out: Path, expected_rows: int, con) -> dict:
    """CSV -> parquet with working links; raises if rows were lost or repeated."""
    raw = out.with_suffix(".raw.parquet")
    csv_to_parquet(csvs, raw, con)
    con.execute(
        f"COPY (SELECT * REPLACE (replace(usaspending_permalink, '{BAD_PREFIX}', '{GOOD_PREFIX}') "
        f"AS usaspending_permalink) FROM read_parquet('{raw}', hive_partitioning=false)) "
        f"TO '{out}' (FORMAT parquet, COMPRESSION zstd)")
    raw.unlink()
    rows, keys, bad = con.execute(
        f"SELECT count(*), count(DISTINCT {KEY_COL[product]}), "
        f"count(*) FILTER (usaspending_permalink NOT LIKE '{GOOD_PREFIX}%') "
        f"FROM read_parquet('{out}', hive_partitioning=false)").fetchone()
    if not rows or rows != expected_rows or keys != rows or bad:
        raise RuntimeError(f"rows {rows:,} (API said {expected_rows:,}), distinct keys {keys:,}, "
                           f"links not on usaspending.gov {bad:,}")
    return {"rows": rows, "bytes": out.stat().st_size}


def is_fresh(entry: dict | None, today: datetime.date) -> bool:
    if not entry or entry.get("source") != SOURCE:
        return False
    pulled = datetime.datetime.strptime(entry["datestamp"], "%Y%m%d").date()
    return (today - pulled).days < MAX_AGE_DAYS


def stand_in(product: str, fy: int, today: datetime.date, args) -> bool:
    """Pull and publish one product's year. True if it was uploaded."""
    listed = full_file_name(product, fy)
    if listed:
        print(f"the archive lists {listed}; nothing to stand in for")
        return False
    m = manifest.load(MANIFEST)
    f = ArchiveFile(key=f"custom_download FY{fy}", fiscal_year=str(fy), agency_code="All",
                    award_type=product, datestamp=today.strftime("%Y%m%d"))
    if not args.no_upload and is_fresh(m.get(manifest.logical_id(f)), today):
        print(f"FY{fy} {product} custom download from {m[manifest.logical_id(f)]['datestamp']} is recent enough")
        return False

    url, expected = custom_download(request_body(product, fy, today))
    print(f"API built {expected:,} {product} rows: {url}")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        got = download_zip(url.replace("(", "%28").replace(")", "%29"))
        if isinstance(got, str):
            raise RuntimeError(f"could not download the built file: {got}")
        csvs = extract_csvs(got.path, tmp / "csv")
        got.path.unlink()
        out = Path(args.out or td) / f"{product.lower()}.parquet"
        out.parent.mkdir(parents=True, exist_ok=True)
        con = duckdb.connect()
        con.execute("INSTALL httpfs; LOAD httpfs;")
        info = build(product, csvs, out, expected, con)

        key = manifest.parquet_key(f)
        new = parquet_summary(con, str(out))
        old = parquet_summary(con, RESOLVE + key) if manifest.logical_id(f) in m else None
        if old:
            # Read by URL, the old file gains these two from its folder names.
            old["columns"] = [c for c in old["columns"] if c not in ("agency", "fiscal_year")]
            print(f"{key}: {describe_diff(old, new)}")
            problems = compare_serve(old, new)
            if problems:
                raise RuntimeError(f"not replacing {key}: " + "; ".join(problems))
        print(f"{key}  {info['rows']:,} rows  {info['bytes'] / 1e6:.1f}MB")
        if args.no_upload:
            return False
        publish_to_hf([(out, key)], HF_REPO)
    manifest.record(m, f, etag=got.etag, rows=info["rows"], parquet_bytes=info["bytes"],
                    updated_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    m[manifest.logical_id(f)]["source"] = SOURCE
    manifest.save(MANIFEST, m)
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fy", type=int, default=None, help="default: the current fiscal year")
    ap.add_argument("--product", choices=list(AWARD_TYPES), default=None, help="default: both")
    ap.add_argument("--no-upload", action="store_true", help="build and check only")
    ap.add_argument("--out", default=None, help="keep the parquet in this directory")
    args = ap.parse_args(argv)
    today = datetime.datetime.now(datetime.timezone.utc).date()
    fy = args.fy or current_fy()

    done, failed = 0, []
    # One product failing must not hold back the other.
    for product in [args.product] if args.product else list(AWARD_TYPES):
        try:
            done += stand_in(product, fy, today, args)
        except Exception as e:  # reported below, and the run still fails
            print(f"::error::{product} FY{fy}: {e}")
            failed.append(product)
    print(f"processed {done}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
