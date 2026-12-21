"""List the USAspending Award Data Archive.

The archive (https://files.usaspending.gov/award_data_archive/) holds one zip per
product, agency and fiscal year:

    {Contracts,Assistance}_Full   per agency x fiscal year   (full snapshot)
    {Contracts,Assistance}_Delta  FY(All) x agency           (monthly changes)

There are NO subaward or account (File A/B/C) files here. Those come only from
the Custom Bulk Download API.

2026-12-07: the S3 bucket listing at that URL began returning 403 on 12-06. The
files themselves still download. The list now comes from the API:

  * bulk_download/list_monthly_files with agency "all" gives the cycle datestamp
    of one (product, fiscal year);
  * bulk_download/list_agencies gives the agency codes;
  * file names are FY{fy}_{code}_{product}_Full_{datestamp}.zip.

2026-12-21: the all-agency file's datestamp is not necessarily the agency files'.
After the 12-13 outage (usaspending-api#4901) the "All" files were regenerated on
12-16..12-19 while every agency file stayed at 12-06, so names built from the All
stamp did not exist. The agency stamp is now asked of one reference agency per
(product, fiscal year).

Checked 2026-12-07 against 452 per-agency API answers (contracts FY2026 and
FY2024, assistance FY2026 and FY2008): each had one Full file, named that way,
with the same datestamp as every other agency in its (product, year). The API
takes ~2s a call, so we don't ask per agency up front; backfill asks only about
a file the server refuses. Only Full files are listed.
"""
from __future__ import annotations

import datetime
import json
import time
import urllib.request
from collections import Counter
from dataclasses import dataclass

ARCHIVE_BASE = "https://files.usaspending.gov/award_data_archive/"
API_BASE = "https://api.usaspending.gov/api/v2/bulk_download/"
PRODUCTS = ("Contracts", "Assistance")
# The archive's first fiscal year.
FIRST_ARCHIVE_FY = 2007
# Whose file dates every agency's file in a (product, fiscal year): DoD, which has
# one in every year of both products. Any agency whose date differs is refused by
# the server, looked up by itself, and reported as MISSING_FILES (backfill.py).
REFERENCE_AGENCY = "097"


@dataclass(frozen=True)
class ArchiveFile:
    key: str
    fiscal_year: str   # "2024"
    agency_code: str   # "097", or "All"
    award_type: str    # "Contracts" | "Assistance"
    datestamp: str     # "YYYYMMDD"
    agency_id: int | str = "all"   # what the API calls this agency
    kind: str = "Full"

    @property
    def url(self) -> str:
        return ARCHIVE_BASE + self.key


def current_fy(now: datetime.datetime | None = None) -> int:
    """Federal fiscal year: October 1 starts the next year's."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return now.year + 1 if now.month >= 10 else now.year


def _post(endpoint: str, body: dict, timeout: int = 90, retries: int = 5) -> dict:
    """POST to the API, retrying with backoff (it does time out now and then).

    Standard library only: manifest.py imports this module, and rebuild.yml's
    compact jobs install just duckdb and huggingface_hub (a `requests` import
    here failed all of them on 2026-12-07).
    """
    for attempt in range(retries):
        try:
            req = urllib.request.Request(API_BASE + endpoint, data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except (OSError, ValueError):
            if attempt == retries - 1:
                raise
            time.sleep(min(5 * 2 ** attempt, 60))


def agencies() -> dict[str, int | str]:
    """Archive agency code -> API agency id, plus the all-agency file."""
    groups = _post("list_agencies/", {"type": "award_agencies"})["agencies"]
    out: dict[str, int | str] = {a["toptier_code"]: a["toptier_agency_id"]
                                 for g in groups.values() for a in g}
    if not out:
        raise RuntimeError("list_agencies returned no agencies")
    out["All"] = "all"
    return out


def full_file_name(product: str, fy: str | int, agency_id: int | str = "all") -> str | None:
    """The Full file the API lists for one (product, year, agency); None if it lists none."""
    body = {"agency": agency_id, "fiscal_year": int(fy), "type": product.lower()}
    names = [f["file_name"] for f in _post("list_monthly_files/", body)["monthly_files"]
             if f"_{product}_Full_" in f["file_name"]]
    if len(names) > 1:
        raise RuntimeError(f"API lists {len(names)} Full files for {body}: {names}")
    return names[0] if names else None


def _stamp(name: str, product: str, fy: int, code: str) -> str:
    """The datestamp in a listed file name; raises if the name isn't the expected one."""
    stamp = name.removesuffix(".zip").rsplit("_", 1)[1]
    if name != f"FY{fy}_{code}_{product}_Full_{stamp}.zip" or not (len(stamp) == 8 and stamp.isdigit()):
        raise RuntimeError(f"unexpected archive file name from the API: {name}")
    return stamp


class ArchiveListingEmpty(RuntimeError):
    """The API lists no Full file for ANY past year: an upstream outage, not a gap.

    2026-12-13: list_monthly_files began returning {"monthly_files": []} for every
    year and agency (HTTP 200), failing the daily backfill on the first year it
    checked. One missing year stays a plain RuntimeError.
    """


def list_archive(fiscal_years=None, products=PRODUCTS) -> list[ArchiveFile]:
    """Every Full file of the current cycle for the given fiscal years (None = all).

    The current fiscal year may have no file yet (early October); any other year
    without one is an error.
    """
    newest = current_fy()
    years = sorted({int(y) for y in fiscal_years} if fiscal_years
                   else set(range(FIRST_ARCHIVE_FY, newest + 1)))
    codes = agencies()
    out: list[ArchiveFile] = []
    checked = 0                      # past-year (product, fy) lookups
    gaps: list[str] = []             # those the API lists nothing for
    for product in products:
        for fy in years:
            name = full_file_name(product, fy)
            if name is None:
                if fy >= newest:
                    print(f"no {product} FY{fy} file published yet")
                    continue
                gaps.append(f"{product} FY{fy}")
                checked += 1
                continue
            checked += 1
            stamps = {"All": _stamp(name, product, fy, "All")}
            reference = full_file_name(product, fy, codes[REFERENCE_AGENCY])
            if reference is None:
                raise RuntimeError(f"API lists an all-agency {product} FY{fy} file "
                                   f"but none for agency {REFERENCE_AGENCY}")
            agency_stamp = _stamp(reference, product, fy, REFERENCE_AGENCY)
            for code, agency_id in sorted(codes.items()):
                stamp = stamps.get(code, agency_stamp)
                out.append(ArchiveFile(key=f"FY{fy}_{code}_{product}_Full_{stamp}.zip",
                                       fiscal_year=str(fy), agency_code=code,
                                       award_type=product, datestamp=stamp, agency_id=agency_id))
    if gaps:
        # Every past-year lookup empty (and more than one year looked at, so a
        # hand-run for a single year still fails loudly) means the listing is down.
        if len(gaps) == checked and len({g.split()[1] for g in gaps}) > 1:
            raise ArchiveListingEmpty(f"API lists no Full file for any of {len(gaps)} product-years ({', '.join(gaps)})")
        raise RuntimeError(f"API lists no Full file for: {', '.join(gaps)}")
    return out


def latest_datestamp(files: list[ArchiveFile]) -> str:
    return max(f.datestamp for f in files)


if __name__ == "__main__":
    for (product, fy, stamp), n in sorted(Counter(
            (f.award_type, f.fiscal_year, f.datestamp) for f in list_archive()).items()):
        print(f"{product:10s} FY{fy}  {stamp}  {n} files")
