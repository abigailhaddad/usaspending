"""Datestamp-based change detection.

The archive re-publishes every file each cycle under a new datestamp, so the
manifest -- "what we've already published, and from which file" -- only needs
the datestamp: re-process a (product, FY, agency) when the archive's is newer.
Until 2026-12-07 this compared ETags from the bucket listing, which now returns
403; the ETag recorded here is the one sent with the download.

Manifest shape (metadata/manifest.json):

    {
      "contracts/2024/097": {
        "etag": "abc...", "datestamp": "20260506",
        "rows": 123456, "parquet_bytes": 9876543,
        "parquet_key": "contracts/fiscal_year=2024/agency=097/part.parquet",
        "updated_at": "<stamped by caller>"
      },
      ...
    }

Modeled on opm/opm_pipeline/manifest.py. Latest-only: one entry per logical id,
overwritten on change (no per-month history; the datestamp/etag is the audit trail).
"""
from __future__ import annotations

import json
from pathlib import Path

from .archive_index import ArchiveFile


def logical_id(f: ArchiveFile) -> str:
    """Datestamp-independent identity of a file: '{product}/{fy}/{agency}'."""
    return f"{f.award_type.lower()}/{f.fiscal_year}/{f.agency_code}"


def parquet_key(f: ArchiveFile) -> str:
    """Stable Hive-partitioned path within the dataset (no datestamp)."""
    return (f"{f.award_type.lower()}/fiscal_year={f.fiscal_year}"
            f"/agency={f.agency_code}/part.parquet")


def load(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def save(path: Path, manifest: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True))


def changed(files: list[ArchiveFile], manifest: dict) -> list[ArchiveFile]:
    """Files that are new, or newer than the copy the manifest records."""
    out = []
    for f in files:
        entry = manifest.get(logical_id(f)) or {}
        # A stand-in (recent.py) is dated the day it was pulled, which can be
        # later than the real file's date; the real file always replaces it.
        if entry.get("source") == "custom_download" or entry.get("datestamp", "") < f.datestamp:
            out.append(f)
    return out


def record(manifest: dict, f: ArchiveFile, *, etag: str, rows: int, parquet_bytes: int, updated_at: str) -> None:
    """Upsert a manifest entry after a (product, FY, agency) has been published."""
    manifest[logical_id(f)] = {
        "etag": etag,
        "datestamp": f.datestamp,
        "rows": rows,
        "parquet_bytes": parquet_bytes,
        "parquet_key": parquet_key(f),
        "updated_at": updated_at,
    }
