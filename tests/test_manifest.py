"""Offline tests for datestamp change-detection + publish helpers (no network/creds)."""
from pathlib import Path

from usaspending_archive.archive_index import ArchiveFile
from usaspending_archive import manifest, publish


def _f(product, fy, agency, datestamp="20260506"):
    return ArchiveFile(
        key=f"FY{fy}_{agency}_{product}_Full_{datestamp}.zip",
        fiscal_year=fy, agency_code=agency, award_type=product, datestamp=datestamp,
    )


def test_logical_id_and_parquet_key():
    f = _f("Contracts", "2024", "097")
    assert manifest.logical_id(f) == "contracts/2024/097"
    assert manifest.parquet_key(f) == "contracts/fiscal_year=2024/agency=097/part.parquet"


def test_changed_takes_new_and_older_copies_only():
    files = [
        _f("Contracts", "2024", "097"),    # not in manifest
        _f("Assistance", "2024", "012"),   # same datestamp
        _f("Contracts", "2023", "097"),    # manifest copy is older
        _f("Contracts", "2022", "097"),    # manifest copy is newer: never go backwards
    ]
    m = {
        "assistance/2024/012": {"datestamp": "20260506"},
        "contracts/2023/097": {"datestamp": "20260406"},
        "contracts/2022/097": {"datestamp": "20260606"},
    }
    todo = {manifest.logical_id(f) for f in manifest.changed(files, m)}
    assert todo == {"contracts/2024/097", "contracts/2023/097"}


def test_record_roundtrip(tmp_path):
    m = {}
    f = _f("Contracts", "2024", "097")
    manifest.record(m, f, etag="etag-A", rows=42, parquet_bytes=999, updated_at="2026-05-30T00:00:00Z")
    p = tmp_path / "manifest.json"
    manifest.save(p, m)
    back = manifest.load(p)
    assert back["contracts/2024/097"]["etag"] == "etag-A"
    assert back["contracts/2024/097"]["rows"] == 42
    # an unchanged re-list now skips it
    assert manifest.changed([f], back) == []


def test_iter_tree_keys(tmp_path):
    p = tmp_path / "contracts" / "fiscal_year=2024" / "agency=097" / "part.parquet"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"x")
    files = publish.iter_tree(tmp_path)
    assert files == [(p, "contracts/fiscal_year=2024/agency=097/part.parquet")]
