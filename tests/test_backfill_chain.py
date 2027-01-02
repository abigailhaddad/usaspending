"""backfill must not signal CHAIN_NEEDED forever for files that 404."""
import json
import sys
import urllib.error
from pathlib import Path
from unittest import mock

from usaspending_archive import backfill
from usaspending_archive.archive_index import ArchiveFile
from usaspending_archive.fetch import FORBIDDEN, NOT_FOUND, Download


def _f(agency):
    return ArchiveFile(key=f"FY2026_{agency}_Contracts_Full_20260506.zip",
                       fiscal_year="2026", agency_code=agency,
                       award_type="Contracts", datestamp="20260506")


def _run(files, download, tmp_path, monkeypatch, capsys, max_files):
    monkeypatch.setenv("HF_TOKEN", "x")
    monkeypatch.setattr(backfill, "MANIFEST", tmp_path / "m.json")
    monkeypatch.setattr(sys, "argv", ["backfill", "--max-files", str(max_files), "--fiscal-years", "2026"])
    fake_hf = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"huggingface_hub": mock.MagicMock(HfApi=fake_hf)}), \
         mock.patch.object(backfill, "list_archive", return_value=files), \
         mock.patch.object(backfill, "download_zip", side_effect=download), \
         mock.patch.object(backfill, "extract_csvs", return_value=[]), \
         mock.patch.object(backfill, "csv_to_parquet", return_value={"rows": 1, "bytes": 1}), \
         mock.patch.object(backfill, "publish_to_hf"):
        backfill.main()
    return capsys.readouterr().out


def test_all_not_found_does_not_chain(tmp_path, monkeypatch, capsys):
    files = [_f("001"), _f("002")]
    out = _run(files, lambda url: NOT_FOUND, tmp_path, monkeypatch, capsys, 10)
    assert "CHAIN_NEEDED" not in out


def test_not_found_does_not_consume_slice(tmp_path, monkeypatch, capsys):
    files = [_f("001"), _f("002"), _f("003")]
    dead = {files[0].url, files[1].url}

    def dl(url):
        if url in dead:
            return NOT_FOUND
        p = tmp_path / "z.zip"
        p.write_bytes(b"")
        return Download(p, "e")
    out = _run(files, dl, tmp_path, monkeypatch, capsys, 1)
    assert "processed 1, 0 changed files remain" in out
    assert "CHAIN_NEEDED" not in out


def test_ip_block_chain_is_capped():
    """2026-11-10: a block that never lifts must not chain forever. Blocked hops that
    land nothing chain up to MAX_STALLED_HOPS in a row; the next one stops and fails."""
    d = backfill._chain_decision
    cap = backfill.MAX_STALLED_HOPS
    assert d(blocked=True, error=None, done=0, remaining=5, stalled_hops=cap - 1) == 0  # last allowed
    assert d(blocked=True, error=None, done=0, remaining=5, stalled_hops=cap) == 1      # one too many
    # progress resets nothing here: a blocked hop that landed files always chains
    assert d(blocked=True, error=None, done=3, remaining=5, stalled_hops=cap + 5) == 0


def test_403_on_a_file_the_api_does_not_name_is_missing(tmp_path, monkeypatch, capsys):
    """2026-12-07: a name that doesn't exist answers 403."""
    monkeypatch.setattr(backfill, "full_file_name", lambda *a: None)
    out = _run([_f("001")], lambda url: FORBIDDEN, tmp_path, monkeypatch, capsys, 10)
    assert "MISSING_FILES: 1 expected files" in out
    assert "CHAIN_NEEDED" not in out


def test_403_on_a_file_the_api_names_is_a_block(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(backfill, "full_file_name", lambda *a: _f("001").key)
    out = _run([_f("001")], lambda url: FORBIDDEN, tmp_path, monkeypatch, capsys, 10)
    assert "CHAIN_NEEDED" in out
    assert "MISSING_FILES" not in out


def test_agency_dropped_from_the_api_list_is_reported(tmp_path, monkeypatch, capsys):
    (tmp_path / "m.json").write_text('{"contracts/2026/999": {"datestamp": "20260506"}}')
    out = _run([_f("001")], lambda url: NOT_FOUND, tmp_path, monkeypatch, capsys, 10)
    assert "MISSING_FILES: agencies in the manifest but not in the API's list: 999" in out


def test_a_run_limited_to_other_years_does_not_call_every_agency_dropped(tmp_path, monkeypatch, capsys):
    """2026-12-22 (issue #25): `--fiscal-years 2026` over a manifest that also holds other
    years and a stand-in must report nothing."""
    (tmp_path / "m.json").write_text(json.dumps({
        "contracts/2026/001": {"datestamp": "20260506"},
        "contracts/2025/777": {"datestamp": "20260506"},      # other fiscal year: not this run's business
        "contracts/2026/All": {"datestamp": "20261221", "source": "custom_download"},  # stand-in
    }))
    out = _run([_f("001")], lambda url: NOT_FOUND, tmp_path, monkeypatch, capsys, 10)
    assert "agencies in the manifest but not in the API's list" not in out


def test_an_agency_missing_for_a_listed_year_is_still_reported(tmp_path, monkeypatch, capsys):
    (tmp_path / "m.json").write_text(json.dumps({
        "contracts/2026/001": {"datestamp": "20260506"}, "contracts/2026/002": {"datestamp": "20260506"}}))
    out = _run([_f("001")], lambda url: NOT_FOUND, tmp_path, monkeypatch, capsys, 10)
    assert "not in the API's list: 002" in out


def test_a_year_with_no_listed_files_does_not_call_every_agency_dropped(tmp_path, monkeypatch, capsys):
    """2026-12-24: FY2027's files were withdrawn; its agency files stayed in the manifest."""
    (tmp_path / "m.json").write_text(json.dumps({
        "contracts/2026/001": {"datestamp": "20260506"},
        "contracts/2027/001": {"datestamp": "20261106"},
    }))
    out = _run([_f("001")], lambda url: NOT_FOUND, tmp_path, monkeypatch, capsys, 10)
    assert "agencies in the manifest but not in the API's list" not in out


def test_403_from_the_api_too_is_a_block_and_keeps_staged_files(tmp_path, monkeypatch, capsys):
    """2027-01-02: a blocked runner gets 403 from the API as well as the file host.
    The files staged before that must still be published, and the run must chain."""
    files = [_f("001"), _f("002")]

    def dl(url):
        if url == files[1].url:
            return FORBIDDEN
        p = tmp_path / "z.zip"
        p.write_bytes(b"")
        return Download(p, "e")

    def refuse(*a):
        raise urllib.error.HTTPError("u", 403, "Forbidden", {}, None)

    monkeypatch.setattr(backfill, "full_file_name", refuse)
    out = _run(files, dl, tmp_path, monkeypatch, capsys, 10)
    assert "processed 1, 1 changed files remain" in out
    assert "CHAIN_NEEDED" in out
    assert "ERROR" not in out
