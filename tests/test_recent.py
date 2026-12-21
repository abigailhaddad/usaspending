"""recent.py: the custom-download stand-in for a missing all-agency Full file.
Offline; the API and Hugging Face are not called."""
import datetime

import duckdb
import pytest

from usaspending_archive import manifest, recent
from usaspending_archive.archive_index import ArchiveFile

HEAD = "contract_transaction_unique_key,usaspending_permalink,action_date\n"


def _csv(tmp_path, rows):
    p = tmp_path / "a.csv"
    p.write_text(HEAD + "".join(f"{k},{link},2026-10-02\n" for k, link in rows))
    return p


def test_build_rewrites_the_links(tmp_path):
    out = tmp_path / "part.parquet"
    info = recent.build("Contracts", [_csv(tmp_path, [("a", "localhost:3000/award/X/")])], out, 1, duckdb.connect())
    assert info["rows"] == 1
    assert duckdb.sql(f"SELECT usaspending_permalink FROM '{out}'").fetchall() == [
        ("https://www.usaspending.gov/award/X/",)]


@pytest.mark.parametrize("rows,expected", [
    ([("a", "localhost:3000/award/X/")], 2),                                  # rows lost
    ([("a", "localhost:3000/award/X/"), ("a", "localhost:3000/award/X/")], 2),  # repeated
    ([("a", "http://elsewhere/X/")], 1),                                      # links changed again
])
def test_build_refuses_a_bad_file(tmp_path, rows, expected):
    with pytest.raises(RuntimeError):
        recent.build("Contracts", [_csv(tmp_path, rows)], tmp_path / "part.parquet", expected, duckdb.connect())


def test_request_covers_the_fiscal_year_and_contract_vehicles():
    body = recent.request_body("Contracts", 2027, datetime.date(2026, 12, 21))["filters"]
    assert body["date_range"] == {"start_date": "2026-10-01", "end_date": "2026-12-21"}
    assert "IDV_B_A" in body["prime_award_types"]
    assert recent.request_body("Contracts", 2026, datetime.date(2026, 12, 21))["filters"]["date_range"]["end_date"] == "2026-09-30"


def test_it_does_nothing_while_the_real_file_is_listed(monkeypatch, capsys):
    monkeypatch.setattr(recent, "full_file_name", lambda *a: "FY2027_All_Contracts_Full_20270106.zip")
    monkeypatch.setattr(recent, "custom_download", lambda body: pytest.fail("asked the API"))
    assert recent.main(["--fy", "2027"]) == 0
    assert "processed 0" in capsys.readouterr().out


def test_the_real_file_replaces_a_stand_in_dated_later():
    m = {"contracts/2027/All": {"datestamp": "20261221", "source": "custom_download"}}
    real = ArchiveFile(key="x", fiscal_year="2027", agency_code="All",
                       award_type="Contracts", datestamp="20261219")
    assert manifest.changed([real], m) == [real]


def test_assistance_asks_for_the_fy2027_type_codes():
    types = recent.request_body("Assistance", 2027, datetime.date(2026, 12, 21))["filters"]["prime_award_types"]
    assert {"F001", "F006", "F010", "02", "11"} <= set(types) and "A" not in types


def test_assistance_is_checked_on_its_own_key(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("assistance_transaction_unique_key,usaspending_permalink,action_date\n"
                 "a,localhost:3000/award/X/,2026-10-02\n")
    assert recent.build("Assistance", [p], tmp_path / "o.parquet", 1, duckdb.connect())["rows"] == 1


def test_one_product_failing_does_not_hold_back_the_other(monkeypatch, capsys):
    def fake(product, *a):
        if product == "Contracts":
            raise RuntimeError("boom")
        return True
    monkeypatch.setattr(recent, "stand_in", fake)
    assert recent.main(["--fy", "2027"]) == 1
    assert "processed 1" in capsys.readouterr().out
