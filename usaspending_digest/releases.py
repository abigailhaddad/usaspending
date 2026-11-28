"""What "a release" is, and where each release's files are on Hugging Face.

USAspending regenerates its Award Data Archive about once a month, every file stamped with that cycle's date
(e.g. FY2026_All_Contracts_Full_20261106.zip). The mirror (usaspending_archive/backfill.py) checks daily, converts
each changed file to Parquet and overwrites it at a fixed path on Hugging Face, so the dataset's git history keeps
every earlier cycle's copy. metadata/manifest.json records, for the copy now on Hugging Face, the archive datestamp
and the Parquet size in bytes; its own git history does the same for every earlier copy.

A release is one archive datestamp. The digest reads only the all-agency files ("All") of the two fiscal years the
mirror refreshes every cycle: the fiscal year the release date falls in and the one before (release_fys). A release
is on the mirror once all four files (contracts and assistance, both years) carry its datestamp in the manifest.

Each copy is matched to its Hugging Face commit by exact Parquet size (manifest bytes == Hugging Face file size),
never by date alone; a copy with no exact match is an error, not a guess.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

HF_REPO = "abigailhaddad/usaspending-bulk-awards"
HF_URL = f"https://huggingface.co/datasets/{HF_REPO}"
PRODUCTS = ("contracts", "assistance")
ROOT = Path(__file__).resolve().parent.parent
MANIFEST = "metadata/manifest.json"


def fy_of(d: dt.date) -> int:
    """Federal fiscal year: October 1 starts the next year's."""
    return d.year + 1 if d.month >= 10 else d.year


def ds_date(datestamp: str) -> dt.date:
    return dt.date(int(datestamp[:4]), int(datestamp[4:6]), int(datestamp[6:8]))


def release_fys(datestamp: str) -> tuple[int, int]:
    """The prior and current fiscal year of the release date: the two the mirror refreshes every cycle."""
    fy = fy_of(ds_date(datestamp))
    return (fy - 1, fy)


def path(product: str, fy: int) -> str:
    return f"{product}/fiscal_year={fy}/agency=All/part.parquet"


def manifest_key(product: str, fy: int) -> str:
    return f"{product}/{fy}/All"


def file_url(product: str, fy: int, commit: str) -> str:
    """Raw download URL of one copy (Hugging Face's resolve endpoint pinned to a commit)."""
    return f"{HF_URL}/resolve/{commit}/{path(product, fy)}"


def browse_url(product: str, fy: int) -> str:
    return f"{HF_URL}/blob/main/{path(product, fy)}"


def month_label(datestamp: str) -> str:
    return ds_date(datestamp).strftime("%B %Y")


def month_name(datestamp: str) -> str:
    return ds_date(datestamp).strftime("%B")


def edition(datestamp: str) -> str:
    """The post's date: the first of the release month (data-stories treats this topic as monthly)."""
    return f"{datestamp[:4]}-{datestamp[4:6]}-01"


def months_apart(a: str, b: str) -> int:
    return (int(a[:4]) * 12 + int(a[4:6])) - (int(b[:4]) * 12 + int(b[4:6]))


# ── the manifest and its history ─────────────────────────────────────────

def manifest_now(root: Path = ROOT) -> dict:
    return json.loads((root / MANIFEST).read_text())


def manifest_history(root: Path = ROOT, since_days: int = 200) -> list[dict]:
    """Every committed version of the manifest from the past `since_days` days, oldest first, plus the working copy.
    Needs the repository's history (actions/checkout with fetch-depth: 0)."""
    since = (dt.date.today() - dt.timedelta(days=since_days)).isoformat()
    shas = subprocess.run(["git", "-C", str(root), "log", "--reverse", f"--since={since}", "--format=%H", "--",
                           MANIFEST], check=True, capture_output=True, text=True).stdout.split()
    out = []
    for sha in shas:
        txt = subprocess.run(["git", "-C", str(root), "show", f"{sha}:{MANIFEST}"], check=True,
                             capture_output=True, text=True).stdout
        out.append(json.loads(txt))
    out.append(manifest_now(root))
    return out


def copies(history: list[dict], product: str, fy: int) -> dict[str, dict]:
    """datestamp -> the last manifest entry recorded for that file with that datestamp (a re-upload within one cycle
    replaces the earlier one)."""
    out: dict[str, dict] = {}
    for m in history:
        e = m.get(manifest_key(product, fy))
        if e and e.get("datestamp"):
            out[e["datestamp"]] = e
    return out


def all_datestamps(history: list[dict], fys) -> list[str]:
    """Every datestamp any of these years' All files carried, sorted."""
    return sorted({ds for p in PRODUCTS for fy in fys for ds in copies(history, p, fy)})


def newest_release(manifest: dict) -> str | None:
    """The newest datestamp that all four All files of its own two fiscal years carry in the current manifest."""
    stamps = sorted({e.get("datestamp") for k, e in manifest.items() if k.endswith("/All") and e.get("datestamp")},
                    reverse=True)
    for ds in stamps:
        if all((manifest.get(manifest_key(p, fy)) or {}).get("datestamp") == ds
               for p in PRODUCTS for fy in release_fys(ds)):
            return ds
    return None


def reached_mirror(manifest: dict, datestamp: str) -> dt.datetime | None:
    """When the last of the release's four files reached Hugging Face (manifest updated_at)."""
    ts = []
    for p in PRODUCTS:
        for fy in release_fys(datestamp):
            e = manifest.get(manifest_key(p, fy)) or {}
            if e.get("datestamp") != datestamp or not e.get("updated_at"):
                return None
            ts.append(dt.datetime.fromisoformat(e["updated_at"]))
    return max(ts)


# ── Hugging Face history ─────────────────────────────────────────────────

@dataclass(frozen=True)
class Version:
    commit: str
    date: dt.datetime
    size: int


def hf_versions(product: str, fy: int, max_versions: int = 24) -> list[Version]:
    """Every copy of one All file in the dataset's history, newest first: ask for the file's last commit, then ask
    again at the commit before that one, and so on."""
    from huggingface_hub import HfApi
    api = HfApi()
    commits = api.list_repo_commits(HF_REPO, repo_type="dataset")
    idx = {c.commit_id: i for i, c in enumerate(commits)}
    out, rev = [], commits[0].commit_id
    while rev and len(out) < max_versions:
        info = api.get_paths_info(HF_REPO, [path(product, fy)], repo_type="dataset", revision=rev, expand=True)
        if not info or not getattr(info[0], "last_commit", None):
            break
        lc = info[0].last_commit
        out.append(Version(lc.oid, lc.date, int(info[0].size)))
        i = idx[lc.oid] + 1
        rev = commits[i].commit_id if i < len(commits) else None
    return out


def match(entry: dict, versions: list[Version]) -> Version:
    """The Hugging Face copy for one manifest entry: same byte size. Several copies of one size: the newest one not
    older than the manifest's updated_at minus a day. None or an ambiguous match is an error."""
    same = [v for v in versions if v.size == int(entry["parquet_bytes"])]
    if not same:
        raise LookupError(f"no Hugging Face copy of {entry['parquet_key']} with {entry['parquet_bytes']} bytes "
                          f"(datestamp {entry['datestamp']})")
    if len(same) > 1:
        up = dt.datetime.fromisoformat(entry["updated_at"])
        same = [v for v in same if abs((v.date - up).total_seconds()) < 86400]
        if len(same) != 1:
            raise LookupError(f"{len(same)} copies of {entry['parquet_key']} match datestamp {entry['datestamp']}")
    return same[0]


@dataclass(frozen=True)
class Copy:
    product: str
    fy: int
    datestamp: str
    commit: str | None     # None: the file did not exist yet (a fiscal year that had not started)
    rows: int


def plan(datestamp: str, history: list[dict], versions: dict[tuple[str, int], list[Version]]) -> dict:
    """The copies a digest of `datestamp` needs: this release (cur), the previous one (prev), and the one before that
    (prev2, for the previous release's own changes). All three use this release's two fiscal years, so every
    comparison covers the same transactions.

    prev is the datestamp just before this one among those files. "extra" lists other years' files that carry this
    datestamp (extra_fys), each with its own previous copy (roles xcur, xprev); a problem there goes in
    extra_problems (the duplicates report lists it) and doesn't stop the email. A fiscal year with no file at prev or prev2 counts
    as empty only if that year had not started by then; otherwise the mirror missed a cycle and that comparison is
    marked unavailable."""
    fys = release_fys(datestamp)
    stamps = all_datestamps(history, fys)
    if datestamp not in stamps:
        raise LookupError(f"{datestamp} is not in the manifest history")
    i = stamps.index(datestamp)
    prev = stamps[i - 1] if i >= 1 else None
    prev2 = stamps[i - 2] if i >= 2 else None
    out = {"datestamp": datestamp, "fys": fys, "prev": prev, "prev2": prev2, "copies": {}, "problems": []}
    for role, ds in (("cur", datestamp), ("prev", prev), ("prev2", prev2)):
        if ds is None:
            out["problems"].append(f"no {role} release in the manifest history")
            continue
        later = {"prev": datestamp, "prev2": prev}.get(role)
        if later and months_apart(later, ds) > 1:
            out["problems"].append(f"{role} release {ds} is more than one month before {later}")
        for p in PRODUCTS:
            for fy in fys:
                c = copies(history, p, fy).get(ds)
                if c is None:
                    if ds_date(ds) < dt.date(fy - 1, 10, 1):
                        out["copies"][(role, p, fy)] = Copy(p, fy, ds, None, 0)
                    else:
                        out["problems"].append(f"no {p} FY{fy} copy for {role} release {ds}")
                    continue
                v = match(c, versions[(p, fy)])
                out["copies"][(role, p, fy)] = Copy(p, fy, ds, v.commit, int(c.get("rows") or 0))
    out["extra"], out["extra_problems"] = [], []
    for p, fy in extra_fys(datestamp, history):
        hist = copies(history, p, fy)
        earlier = sorted(d for d in hist if d < datestamp)
        try:
            if not earlier or (p, fy) not in versions:
                raise LookupError(f"no earlier {p} FY{fy} copy to compare {datestamp}'s with")
            got = {role: (ds, match(hist[ds], versions[(p, fy)])) for role, ds in (("xcur", datestamp),
                                                                                  ("xprev", earlier[-1]))}
        except LookupError as e:
            out["extra_problems"].append(str(e))
            continue
        for role, (ds, v) in got.items():
            out["copies"][(role, p, fy)] = Copy(p, fy, ds, v.commit, int(hist[ds].get("rows") or 0))
        out["extra"].append((p, fy))
    return out


def extra_fys(datestamp: str, history: list[dict]) -> list[tuple[str, int]]:
    """(product, fiscal year) of All files outside the release's two years that also carry its datestamp: USAspending
    sometimes regenerates an older year in the same cycle (FY2025 in November 2026). Only the duplicates report reads
    them."""
    fys = release_fys(datestamp)
    keys = {k for m in history for k in m if k.endswith("/All")}
    out = []
    for p in PRODUCTS:
        for fy in sorted(int(k.split("/")[1]) for k in keys if k.startswith(p + "/")):
            if fy not in fys and datestamp in copies(history, p, fy):
                out.append((p, fy))
    return out
