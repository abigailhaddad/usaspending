"""Backfill / refresh the HF dataset from the archive — resumable, chain-on-block.

For each (product, FY, agency) Full file that is new or newer than the
manifest's copy: download -> convert to typed parquet -> upload to HF at the stable
partition key -> record in the manifest. The manifest is saved after every file,
so a chained run (fresh runner IP) resumes exactly where this one stopped.

The CDN locks an IP out after ~15-20 files (validated 2026-05-31), so on the
first IP_BLOCKED we stop and print CHAIN_NEEDED; the workflow then dispatches a
fresh run. R2 mirroring is deferred (HF-only for now).

    python -m usaspending_archive.backfill                 # drain next slice
    python -m usaspending_archive.backfill --max-files 15  # cap per run
    python -m usaspending_archive.backfill --agency 097    # one agency
"""
from __future__ import annotations

import argparse
import datetime
import os
import tempfile
import urllib.error
from pathlib import Path

import duckdb

from . import manifest
from .archive_index import FIRST_ARCHIVE_FY, ArchiveListingEmpty, PRODUCTS, ArchiveFile, current_fy, full_file_name, list_archive
from .convert import csv_to_parquet
from .fetch import FORBIDDEN, IP_BLOCKED, NOT_FOUND, download_zip, extract_csvs
from .publish import publish_to_hf

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "metadata" / "manifest.json"
HF_REPO = os.environ.get("HF_REPO", "abigailhaddad/usaspending-bulk-awards")


# Every cycle re-ingests the current FY and this many prior FYs ...
RECENT_PRIOR_FYS = 2
# ... plus this many older FYs, rotating by calendar month (the source publishes
# about monthly), so the whole back-catalog is re-ingested every ~9 months.
ROTATING_OLDER_FYS = 2


def _default_fiscal_years(now: datetime.datetime | None = None) -> set[str]:
    """The normal refresh window: current FY + RECENT_PRIOR_FYS prior FYs, plus
    ROTATING_OLDER_FYS older FYs chosen by calendar month.

    2026-12-01: this was current + prior FY only. Measured against the 20261106
    cycle, that left FY2025 Assistance two cycles behind (manifest 20260906) and
    FY2024 four behind (20260706), and those slices really had changed, not just
    been repackaged: FY2024 agency 086 contracts had 29 transaction keys replaced
    and $1.85M more obligations; FY2025 agency 020 assistance had 2 fewer rows and
    $259K less. Older years change too (FY2023 agency 020 assistance +$8.7M; rows
    last modified Oct 2026 in FY2019/2021/2022 samples), so a recent-only window
    lets every year past it freeze at whatever cycle last touched it. File
    metadata can't narrow this: the source re-zips every file each cycle (even a
    1,025-byte zero-row file) whether or not the rows changed.
    """
    now = now or datetime.datetime.now(datetime.timezone.utc)
    fy = current_fy(now)
    window = {fy - k for k in range(RECENT_PRIOR_FYS + 1)}
    older = list(range(FIRST_ARCHIVE_FY, fy - RECENT_PRIOR_FYS))
    if older and ROTATING_OLDER_FYS > 0:
        slots = -(-len(older) // ROTATING_OLDER_FYS)  # ceil
        slot = (now.year * 12 + now.month - 1) % slots
        window.update(older[slot * ROTATING_OLDER_FYS:(slot + 1) * ROTATING_OLDER_FYS])
    return {str(y) for y in window}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-files", type=int, default=200)
    ap.add_argument("--agency", default=None)
    ap.add_argument("--product", choices=["Contracts", "Assistance"], default=None)
    ap.add_argument("--fiscal-years", default=None,
                    help="Comma-separated FYs to limit to, e.g. '2025,2026'. "
                         "Blank = the normal refresh window (current + 2 prior FYs, "
                         "plus 2 older FYs rotating by month; see _default_fiscal_years). "
                         "Pass 'all' for a full-catalog re-ingest.")
    ap.add_argument("--print-window", action="store_true",
                    help="Print the default refresh window (comma-separated FYs) and "
                         "exit; refresh.yml uses it to pick the serve years to rebuild.")
    ap.add_argument("--stalled-hops", type=int, default=0,
                    help="Consecutive earlier hops of this chain that were IP-blocked "
                         "before ingesting anything (refresh.yml carries it; 0 by hand).")
    ap.add_argument("--max-stalled-hops", type=int, default=MAX_STALLED_HOPS)
    args = ap.parse_args()

    if args.print_window:
        print(",".join(sorted(_default_fiscal_years())))
        return 0

    # Blank -> the default window; 'all' -> no filter. Bounding here keeps one
    # cycle's re-ingest to ~5 of the ~21 fiscal years (every file is new each
    # cycle, so without a bound every run would re-ingest the whole catalog).
    if args.fiscal_years and args.fiscal_years.strip().lower() == "all":
        fy_filter = None
    elif args.fiscal_years:
        fy_filter = {y.strip() for y in args.fiscal_years.split(",") if y.strip()}
    else:
        fy_filter = _default_fiscal_years()
    if fy_filter is not None:
        print(f"limiting to fiscal years: {','.join(sorted(fy_filter))}")

    from huggingface_hub import HfApi
    api = HfApi(token=os.environ["HF_TOKEN"])
    api.create_repo(HF_REPO, repo_type="dataset", exist_ok=True, private=True)

    m = manifest.load(MANIFEST)
    try:
        files = list_archive(fy_filter, products=[args.product] if args.product else PRODUCTS)
    except ArchiveListingEmpty as e:
        # Nothing was ingested and nothing is damaged (the manifest and the HF raw
        # layer keep their last good state), so end green; the marker is in run.log
        # and the step summary. A partial gap still raises and fails the run.
        print(f"UPSTREAM_LISTING_EMPTY: {e}. The archive API returned an empty file list; nothing ingested this run.")
        print("processed 0, 0 changed files remain")
        return 0
    # An agency we have published before but the API no longer names would
    # otherwise just stop being refreshed.
    #
    # 2026-12-22: compare only what this run LISTED. The old check subtracted the
    # agencies of the listed (product, fiscal years) from every agency in the whole
    # manifest, so a run limited to --fiscal-years 2027 (or one --product) reported
    # nearly every agency as dropped, failed refresh.yml's MISSING_FILES step and kept
    # issue #25 open. A stand-in (recent.py, source custom_download) is not an archive
    # file, so the listing not naming it is expected.
    #
    # 2026-12-24: and only a (product, fiscal year) the listing has files for. The
    # current fiscal year can have none (list_archive allows only that one), while
    # the manifest keeps the agency files it had before they were withdrawn, which
    # reported all 112 of them as dropped on every run.
    listed_ids = {manifest.logical_id(x) for x in files}
    listed_years = {k.rsplit("/", 1)[0] for k in listed_ids}
    dropped = sorted({
        k.split("/")[2] for k, v in m.items()
        if k.rsplit("/", 1)[0] in listed_years
        and (v or {}).get("source") != "custom_download"
        and k not in listed_ids})
    if dropped:
        print(f"MISSING_FILES: agencies in the manifest but not in the API's list: {', '.join(dropped)}")
    todo = manifest.changed(files, m)
    if args.agency:
        todo = [f for f in todo if f.agency_code == args.agency]
    # newest fiscal years first — recent spending is what most analyses want
    todo.sort(key=lambda f: f.fiscal_year, reverse=True)
    total_todo = len(todo)
    # Missing files never get staged, so they must not eat the --max-files slice
    # (else the same dead files fill every run's slice and nothing progresses); the
    # loop below stops once max_files files are staged instead.
    print(f"{total_todo} changed files; processing up to {min(total_todo, args.max_files)} this run; HF repo {HF_REPO}")

    con = duckdb.connect()
    done = 0
    blocked = False
    missing: list[str] = []
    error: Exception | None = None
    # Download + convert a batch locally, then push it as ONE HF commit. HF rate-limits
    # commits (429), so one-commit-per-file does NOT scale — one commit per run does.
    # Everything is wrapped so an unexpected error still reaches the summary lines
    # and the manifest stays consistent; _chain_decision then refuses to chain on a
    # non-IP error (2026-11-09) instead of re-dispatching into the same failure.
    try:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            staged: list[tuple[Path, str, object, dict, str]] = []  # (parquet, key, file, info, etag)
            for f in todo:
                if len(staged) >= args.max_files:
                    break
                got = download_zip(f.url)
                if got == FORBIDDEN:
                    got = _explain_403(f)
                if isinstance(got, str):
                    print(f"{f.key}  -> {got}")
                    if got == IP_BLOCKED:
                        blocked = True
                        break
                    if got == NOT_FOUND:
                        missing.append(f.key)
                    continue
                zp, etag = got
                csvs = extract_csvs(zp, tmp / manifest.logical_id(f).replace("/", "_"))
                parquet = tmp / (manifest.logical_id(f).replace("/", "_") + ".parquet")
                info = csv_to_parquet(csvs, parquet, con)
                staged.append((parquet, manifest.parquet_key(f), f, info, etag))
                print(f"{manifest.parquet_key(f):55s} {info['rows']:>9,} rows  {info['bytes']/1e6:6.1f}MB")
                zp.unlink(missing_ok=True)
                for c in csvs:
                    c.unlink(missing_ok=True)

            if staged:
                publish_to_hf([(p, k) for p, k, _, _, _ in staged], HF_REPO,
                              batch_size=len(staged))  # single commit for the whole run
                now = datetime.datetime.now(datetime.timezone.utc).isoformat()
                for _, _, f, info, etag in staged:
                    manifest.record(m, f, etag=etag, rows=info["rows"], parquet_bytes=info["bytes"],
                                    updated_at=now)
                manifest.save(MANIFEST, m)
                done = len(staged)
    except Exception as exc:
        error = exc
        print(f"ERROR (progress through last commit is saved): {exc}")

    # Missing files stay in `changed` forever; counting them as remaining made
    # every run print CHAIN_NEEDED and re-dispatch endlessly. refresh.yml fails
    # the run on MISSING_FILES once the drain is over.
    remaining = total_todo - done - len(missing)
    print(f"\nprocessed {done}, {remaining} changed files remain")
    if missing:
        print(f"MISSING_FILES: {len(missing)} expected files are not there (not counted as remaining): "
              f"{', '.join(missing[:20])}")
    return _chain_decision(blocked=blocked, error=error, done=done, remaining=remaining,
                           stalled_hops=args.stalled_hops, max_stalled_hops=args.max_stalled_hops)


def _explain_403(f: ArchiveFile) -> str:
    """The API names this exact file -> we are being refused (IP_BLOCKED, chain to a
    fresh runner). It names another file or none -> ours isn't there (NOT_FOUND).
    The API itself answering 403 is the same block (2027-01-01/02: it raised here,
    so the run threw away the files it had staged and did not chain)."""
    try:
        listed = full_file_name(f.award_type, f.fiscal_year, f.agency_id)
    except urllib.error.HTTPError as e:
        if e.code != 403:
            raise
        return IP_BLOCKED
    return IP_BLOCKED if listed == f.key else NOT_FOUND


# 2026-11-10 (ported from the unmerged 2026-10-23 PR #2): an IP block chains for a
# fresh runner, but a block that never lifts -- every hop blocked before its first
# file -- would chain forever, each hop green. Cap consecutive zero-progress blocked
# hops. A long --fiscal-years all re-ingest is many hops, but each makes progress.
MAX_STALLED_HOPS = 3


def _chain_decision(*, blocked: bool, error: Exception | None, done: int, remaining: int,
                    stalled_hops: int = 0, max_stalled_hops: int = MAX_STALLED_HOPS) -> int:
    """Print CHAIN_NEEDED only when a fresh run can make progress; return the exit code.

    2026-11-09: this used to chain whenever files remained -- including after an
    unexpected exception. A deterministic error (a column typed DOUBLE that fails
    the same file every time) then looped: 93 runs in about an hour, each failing
    on its first file and dispatching the next, every one reported green. Now:
      - IP block                             -> chain (fresh runner, fresh IP); exit 0,
        unless this is the (max_stalled_hops+1)th hop in a row blocked before any
        file landed -> no chain; exit 1
      - any other error                      -> no chain; exit 1 so the run fails loudly
      - progress made, files left (max_files) -> chain; exit 0
      - no progress, no block, files left    -> no chain; exit 1 (would loop)
    """
    if error is not None and not blocked:
        print(f"::error::backfill stopped on an error, not an IP block -- not chaining: {error}")
        return 1
    if blocked and done == 0 and stalled_hops + 1 > max_stalled_hops:
        print(f"::error::IP-blocked before any file landed on {stalled_hops + 1} hops in a row "
              f"(cap {max_stalled_hops}) -- not chaining")
        return 1
    if blocked or (remaining > 0 and done > 0):
        print("CHAIN_NEEDED")
        return 0
    if remaining > 0:
        print("::error::no file was ingested and the run was not IP-blocked -- not chaining")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
