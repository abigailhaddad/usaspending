"""Build (and optionally send) this topic's email (topic name and wording: text.yaml) for the newest archive release.

    python -m usaspending_digest.run --mode dry-run --out out/              # newest release, files only
    python -m usaspending_digest.run --release 20261106 --mode draft --example --preview-to you@example.org

With no --release this is the scheduled job: it does nothing unless the newest release on the mirror (all four
files it reads carry that archive datestamp in metadata/manifest.json) is newer than every month in
posts/usaspending/ and its last file reached the mirror in the past MAX_AGE_DAYS days. mode=send is refused for
anything else: an --example, a --release that isn't that one, or an old release. --mode dry-run writes out/ only;
draft saves a Buttondown draft; send sends to the topic's subscribers.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from topic_mail import posts

from . import duplicates, facts, releases, render, snapshot
from .methods import SLUG
from .text import TOPIC, t

MAX_AGE_DAYS = 14


def log(x) -> None:
    print(json.dumps(x, default=str), file=sys.stderr)


def build(datestamp: str, cache: Path, root: Path, out: Path) -> dict:
    history = releases.manifest_history(root)
    fys = releases.release_fys(datestamp)
    want = [(p, fy) for p in releases.PRODUCTS for fy in fys] + releases.extra_fys(datestamp, history)
    versions = {(p, fy): releases.hf_versions(p, fy) for p, fy in want}
    plan = releases.plan(datestamp, history, versions)
    log({"release": datestamp, "prev": plan["prev"], "prev2": plan["prev2"], "problems": plan["problems"],
         "extra": plan["extra"], "extra_problems": plan["extra_problems"],
         "copies": {f"{r}/{p}/{fy}": c.commit for (r, p, fy), c in plan["copies"].items()}})
    con = snapshot.connect()
    snapshot.views(con, plan, cache)
    f = facts.compute(con, plan)
    d = duplicates.write(con, plan, root, out)
    log({k: v for k, v in d.items() if k != "by_product"})
    f["duplicates_report"] = {"url": duplicates.report_url(datestamp), "alarm": d["alarm"],
                              "by_product": d["by_product"], "extra": plan["extra"]}
    return {"facts": f, "subject": render.subject(f), "body": render.body(f), "edition": releases.edition(datestamp)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="usaspending-digest")
    ap.add_argument("--release", help="archive datestamp YYYYMMDD to build (default: the newest, scheduled-job rules)")
    ap.add_argument("--mode", choices=["dry-run", "draft", "send"], default="dry-run")
    ap.add_argument("--out", type=Path, default=Path("out"))
    ap.add_argument("--cache", type=Path, default=Path("scratch/digest_cache"))
    ap.add_argument("--root", type=Path, default=releases.ROOT, help="repo root holding posts/ and the manifest")
    ap.add_argument("--preview-to", action="append", default=[])
    ap.add_argument("--example", action="store_true",
                    help="label the draft as an example (subject and edition), so it never counts as the real one")
    a = ap.parse_args(argv)
    if a.preview_to and a.mode != "draft":
        ap.error("--preview-to needs --mode draft (a test copy of a draft, never a send)")
    if a.example and a.mode == "send":
        ap.error("--example never sends; use --mode draft")
    manifest = releases.manifest_now(a.root)
    newest = releases.newest_release(manifest)
    ds = a.release or newest
    if not ds:
        log({"no_release": None})
        return 0 if not a.release else 1
    posted = [w[:4] + w[5:7] for w in posts.posted_weeks(a.root, SLUG, monthly=True)]   # YYYYMM of each month sent
    is_posted = bool(posted and ds[:6] <= posted[-1])
    up = releases.reached_mirror(manifest, ds)
    age = (dt.datetime.now(dt.timezone.utc) - up).days if up else None
    log({"newest_release": newest, "release": ds, "posted": posted[-3:], "reached_mirror": up, "age_days": age})
    if not a.release and is_posted:
        log({"nothing_to_do": f"{ds} already posted"})
        return 0
    if not a.release and (age is None or age > MAX_AGE_DAYS):
        log({"nothing_to_do": f"{ds} reached the mirror {age} days ago (over {MAX_AGE_DAYS}); not a new release"})
        return 0
    if a.mode == "send" and (ds != newest or is_posted or age is None or age > MAX_AGE_DAYS):
        ap.error(f"refusing to send {ds}: only the newest release ({newest}), unsent and under "
                 f"{MAX_AGE_DAYS} days old, is ever sent")

    a.out.mkdir(parents=True, exist_ok=True)
    e = build(ds, a.cache, a.root, a.out)
    (a.out / f"{ds}_facts.json").write_text(json.dumps(e["facts"], indent=1, default=str))
    (a.out / f"{ds}_usaspending.md").write_text(e["subject"] + "\n\n" + e["body"])
    log({"file": str(a.out / f"{ds}_usaspending.md")})
    if a.mode != "dry-run":
        from topic_mail import send
        subject = (t("example_prefix") if a.example else "") + e["subject"]
        edition = e["edition"] + ("-example" if a.example else "")
        r = send(TOPIC, subject[:250], e["body"], edition=edition, mode=a.mode, preview_to=a.preview_to or None)
        log({"topic": TOPIC, "edition": edition, **{x: r.get(x) for x in ("action", "id", "status")}})
        if a.mode == "send" and not a.example and posts.was_sent(r):
            p = posts.write_post(a.root, TOPIC, SLUG, e["edition"], e["subject"], e["body"])
            log({"post": str(p)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
