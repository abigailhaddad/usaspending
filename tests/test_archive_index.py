"""2026-12-07: the file list comes from the API (offline: the API is faked)."""
import subprocess
import sys
from pathlib import Path

import pytest

from usaspending_archive import archive_index as ai


def _fake(monkeypatch, names, agency_names=None):
    """names: the all-agency file per (product, fy). agency_names: agency 097's,
    by default the same date as the All file."""
    def post(endpoint, body):
        if endpoint == "list_agencies/":
            return {"agencies": {"cfo_agencies": [{"toptier_code": "097", "toptier_agency_id": 126}]}}
        key = (body["type"], body["fiscal_year"])
        if body["agency"] == "all":
            name = names.get(key)
        elif agency_names is None:
            name = names.get(key, "").replace("_All_", "_097_") or None
        else:
            name = agency_names.get(key)
        extra = [{"file_name": f"FY(All)_All_{body['type'].title()}_Delta_20991231.zip"}]
        return {"monthly_files": ([{"file_name": name}] if name else []) + extra}
    monkeypatch.setattr(ai, "_post", post)
    monkeypatch.setattr(ai, "current_fy", lambda now=None: 2027)


def test_builds_one_file_per_agency_from_the_all_file(monkeypatch):
    _fake(monkeypatch, {("contracts", 2026): "FY2026_All_Contracts_Full_20261106.zip"})
    files = ai.list_archive({"2026"}, products=["Contracts"])
    assert [(f.key, f.agency_id) for f in files] == [
        ("FY2026_097_Contracts_Full_20261106.zip", 126),
        ("FY2026_All_Contracts_Full_20261106.zip", "all"),
    ]


def test_unpublished_current_year_is_skipped_but_an_older_gap_raises(monkeypatch):
    _fake(monkeypatch, {})
    assert ai.list_archive({"2027"}, products=["Contracts"]) == []
    with pytest.raises(RuntimeError, match="FY2026"):
        ai.list_archive({"2026"}, products=["Contracts"])


def test_empty_listing_for_every_year_is_an_upstream_outage(monkeypatch):
    """2026-12-13: the API returned no files for any year; that is not one missing year."""
    _fake(monkeypatch, {})
    with pytest.raises(ai.ArchiveListingEmpty, match="any of 4 product-years"):
        ai.list_archive({"2017", "2018"}, products=["Contracts", "Assistance"])


def test_one_missing_year_among_listed_ones_still_fails_plainly(monkeypatch):
    _fake(monkeypatch, {("contracts", 2025): "FY2025_All_Contracts_Full_20261106.zip"})
    with pytest.raises(RuntimeError, match="FY2026") as e:
        ai.list_archive({"2025", "2026"}, products=["Contracts"])
    assert not isinstance(e.value, ai.ArchiveListingEmpty)


def test_single_year_gap_by_hand_is_not_called_an_outage(monkeypatch):
    _fake(monkeypatch, {})
    with pytest.raises(RuntimeError) as e:
        ai.list_archive({"2026"}, products=["Contracts"])
    assert not isinstance(e.value, ai.ArchiveListingEmpty)


def test_unexpected_file_name_raises(monkeypatch):
    _fake(monkeypatch, {("contracts", 2026): "FY2026_All_Contracts_Full_v2.zip"})
    with pytest.raises(RuntimeError, match="unexpected archive file name"):
        ai.list_archive({"2026"}, products=["Contracts"])


def test_manifest_imports_without_third_party_packages():
    """rebuild.yml's compact jobs import manifest with only duckdb and
    huggingface_hub installed. -S leaves site-packages off the path."""
    root = Path(__file__).resolve().parent.parent
    subprocess.run([sys.executable, "-S", "-c", "import usaspending_archive.manifest"],
                   cwd=root, check=True)


def test_agency_files_carry_their_own_date_not_the_all_files(monkeypatch):
    """2026-12-21: the All file was regenerated 12-19; agency files stayed 12-06."""
    _fake(monkeypatch, {("contracts", 2026): "FY2026_All_Contracts_Full_20261219.zip"},
          {("contracts", 2026): "FY2026_097_Contracts_Full_20261206.zip"})
    files = ai.list_archive({"2026"}, products=["Contracts"])
    assert [(f.key, f.datestamp) for f in files] == [
        ("FY2026_097_Contracts_Full_20261206.zip", "20261206"),
        ("FY2026_All_Contracts_Full_20261219.zip", "20261219"),
    ]


def test_all_file_without_a_reference_agency_file_raises(monkeypatch):
    _fake(monkeypatch, {("contracts", 2026): "FY2026_All_Contracts_Full_20261219.zip"}, {})
    with pytest.raises(RuntimeError, match="none for agency 097"):
        ai.list_archive({"2026"}, products=["Contracts"])
