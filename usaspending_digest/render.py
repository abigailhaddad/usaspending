"""The email, in Markdown, from facts.compute(). Every number is read from the facts dict; the only arithmetic here is
differences between two facts (this release minus the previous one) and the shares in the note."""
from __future__ import annotations

import datetime as dt

from . import releases
from .methods import footer

LEAD_MIN_DOLLARS = 1e9       # a dollar change must move at least $1 billion...
LEAD_MIN_DOLLAR_BASE = 250e6  # ...from at least $250 million, so the ratio means something
LEAD_MIN_COUNT = 100         # a count change must move at least 100...
LEAD_MIN_COUNT_BASE = 20     # ...from at least 20
PRODUCT_WORDS = {"contracts": "contract", "assistance": "assistance"}
PRODUCT_TITLE = {"contracts": "Contracts", "assistance": "Grants, loans and other assistance"}


def money(x: float) -> str:
    """$12.3 billion, $845.2 million, $12,345. Sign is left to the sentence."""
    x = abs(x)
    if x >= 1e9:
        return f"${x / 1e9:,.1f} billion"
    if x >= 1e6:
        return f"${x / 1e6:,.1f} million"
    return f"${x:,.0f}"


def signed(x: float) -> str:
    return ("-" if x < 0 else "") + money(x)


def n(x: int) -> str:
    return f"{x:,}"


def the(agency: str) -> str:
    """'Department of Defense' -> 'the Department of Defense'; names that are already a proper noun on their own
    ('NASA'-style acronyms) don't occur in USAspending's toptier names, so always add it."""
    return agency if agency.lower().startswith("the ") else f"the {agency}"


def date_label(d: str) -> str:
    x = dt.date.fromisoformat(d)
    return f"{x:%B} {x.day}, {x.year}"


def ym_label(ym: str) -> str:
    return dt.date(int(ym[:4]), int(ym[5:7]), 1).strftime("%B %Y")


def subject(f: dict) -> str:
    return f"USAspending's {releases.month_label(f['datestamp'])} award data is out"


def _measures(f: dict) -> list[tuple[str, float, float, str]]:
    """(phrase, now, before, kind) candidates for the lead; kind is 'dollars' or 'count'."""
    c, p = f["cur"], f["prev"]
    out = []
    for prod in ("contracts", "assistance"):
        w = PRODUCT_WORDS[prod]
        out += [(f"new {w} obligations", c[prod]["net"], p[prod]["net"], "dollars"),
                (f"{w} deobligations", -c[prod]["deobligated"], -p[prod]["deobligated"], "dollars"),
                (f"new {w} awards", c[prod]["new_awards"]["n"], p[prod]["new_awards"]["n"], "count")]
        for x in agency_changes(f, prod)[:1] + agency_changes(f, prod, falling=True)[:1]:
            out.append((f"new {w} obligations at {the(x['agency'])}", x["now"], x["before"], "dollars"))
    out.append(("contract terminations", c["contracts"]["terminations"]["n"], p["contracts"]["terminations"]["n"],
                "count"))
    return out


def agency_changes(f: dict, prod: str, falling: bool = False) -> list[dict]:
    """Agencies by change in net new obligations, biggest rise first (or biggest fall first)."""
    cur, prev = f["cur"][prod]["by_agency"], f["prev"][prod]["by_agency"]
    rows = []
    for code in set(cur) | set(prev):
        a, b = cur.get(code, {}).get("net", 0.0), prev.get(code, {}).get("net", 0.0)
        rows.append({"code": code, "agency": f["agency_names"].get(code, code), "now": a, "before": b, "diff": a - b})
    rows.sort(key=lambda r: (r["diff"] if falling else -r["diff"], r["code"]))
    return [r for r in rows if (r["diff"] < 0 if falling else r["diff"] > 0)]


def leader(by_agency: dict) -> str | None:
    """The agency code with the most net new obligations."""
    best = sorted(by_agency.items(), key=lambda kv: (-kv[1]["net"], kv[0]))
    return best[0][0] if best and best[0][1]["net"] > 0 else None


def _fmt(x: float, kind: str) -> str:
    return money(x) if kind == "dollars" else n(int(x))


def lead(f: dict) -> str:
    """The largest relative change among changes above the floors."""
    m, pm = releases.month_label(f["datestamp"]), releases.month_name(f["prev_datestamp"])
    if not f["comparable"]:
        return (f"USAspending's {m} award data is out. The mirror has no copy of an earlier release to measure the "
                f"{pm} release's changes against, so there are no comparisons this month.")
    cands = []
    for i, (ph, a, b, kind) in enumerate(_measures(f)):
        lo, hi = min(a, b), max(a, b)
        floor_d, floor_b = ((LEAD_MIN_DOLLARS, LEAD_MIN_DOLLAR_BASE) if kind == "dollars"
                            else (LEAD_MIN_COUNT, LEAD_MIN_COUNT_BASE))
        if lo >= floor_b and hi - lo >= floor_d:
            cands.append((hi / lo, -i, ph, a, b, kind))   # a tie goes to the measure listed first
    if not cands:
        return f"USAspending's {m} award data is out, with no large changes from the {pm} release."
    _, _, ph, a, b, kind = max(cands, key=lambda c: (c[0], c[1]))
    return (f"The biggest change in USAspending's {m} award data: {ph}, {_fmt(a, kind)}, "
            f"{'up' if a > b else 'down'} from {_fmt(b, kind)} in the {pm} release." + year_end_note(f))


def year_end_note(f: dict) -> str:
    """Month-to-month changes swing around the fiscal year's end (Sept. 30); say so when either release is the first
    after it, since there is no year-earlier release to compare with."""
    if releases.ds_date(f["prev_datestamp"]).month == 10:
        return (f" The {releases.month_name(f['prev_datestamp'])} release was the first after the fiscal year ended "
                "Sept. 30, so changes from it partly reflect year-end spending.")
    if releases.ds_date(f["datestamp"]).month == 10:
        return (" This is the first release after the fiscal year ended Sept. 30, so changes partly reflect year-end "
                "spending.")
    return ""


def _move(a: float, b: float, pm: str, kind: str = "dollars") -> str:
    d = a - b
    if (kind == "dollars" and abs(d) < 0.5) or d == 0:
        return f"the same as the {pm} release"
    return f"{'up' if d > 0 else 'down'} {_fmt(abs(d), kind)} from the {pm} release"


def _award_line(x: dict) -> str:
    sub = f" ({x['sub_agency']})" if x.get("sub_agency") and x["sub_agency"] != x["agency"] else ""
    what = f"; {x['what']}" if x.get("what") else ""
    return f"[{x['recipient']}]({x['url']}): {money(x['amount'])} from {the(x['agency'])}{sub}, {x['id']}{what}"


def bullets(f: dict) -> list[str]:
    """Changes from the previous release; standing facts (which agency obligated the most) only when they changed."""
    c, p, comp = f["cur"], f["prev"], f["comparable"]
    pm = releases.month_name(f["prev_datestamp"])
    out: list[str] = []
    for prod in ("contracts", "assistance"):
        x = c[prod]
        b = f"**{PRODUCT_TITLE[prod]}:** {money(x['net'])} obligated in {n(x['n'])} new transactions"
        if comp:
            b += f", {_move(x['net'], p[prod]['net'], pm)}"
        b += f". That is net of {money(x['deobligated'])} in deobligations."
        out.append(b)
    for prod in ("contracts", "assistance"):
        x = c[prod]["new_awards"]
        b = f"**New {PRODUCT_WORDS[prod]} awards:** {n(x['n'])}"
        if comp:
            b += f" ({_move(x['n'], p[prod]['new_awards']['n'], pm, 'count')})"
        b += f", obligating {money(x['amount'])} so far."
        top = c[prod].get("top_awards") or []
        if top:
            b += " The biggest:\n" + "\n".join(f"    - {_award_line(t)}" for t in top)
        out.append(b)
    if comp:
        parts = []
        for prod in ("contracts", "assistance"):
            up, down = agency_changes(f, prod)[:1], agency_changes(f, prod, falling=True)[:1]
            big = max(up + down, key=lambda r: (abs(r["diff"]), r["code"]), default=None)
            if big:
                parts.append(f"{PRODUCT_WORDS[prod]} obligations at {the(big['agency'])}, "
                             f"{'up' if big['diff'] > 0 else 'down'} {money(abs(big['diff']))} to {money(big['now'])}"
                             if big["now"] >= 0 else
                             f"{PRODUCT_WORDS[prod]} obligations at {the(big['agency'])}, "
                             f"{'up' if big['diff'] > 0 else 'down'} {money(abs(big['diff']))}")
        if parts:
            out.append("**Biggest agency changes:** " + "; ".join(parts) + ".")
    t = c["contracts"]["terminations"]
    if t["n"] or (comp and p["contracts"]["terminations"]["n"]):
        b = f"**Contract terminations:** {n(t['n'])} actions terminating a contract for convenience, default or cause"
        if comp:
            b += f", {_move(t['n'], p['contracts']['terminations']['n'], pm, 'count')}"
        if t["net"] < 0:
            b += f", deobligating {money(t['net'])} net"
        big = t.get("largest")
        if big:
            b += f". Largest: [{big['id']}]({big['url']}), {big['recipient']}, {the(big['agency'])}, {money(big['amount'])}"
        out.append(b + ".")
    if comp:
        for prod in ("contracts", "assistance"):
            now, before = leader(c[prod]["by_agency"]), leader(p[prod]["by_agency"])
            if now and before and now != before:
                names = f["agency_names"]
                out.append(f"**Most new {PRODUCT_WORDS[prod]} obligations:** {the(names.get(now, now))} "
                           f"({money(c[prod]['by_agency'][now]['net'])}), taking over from "
                           f"{the(names.get(before, before))}, which led in the {pm} release.")
    return out


def note(f: dict) -> str:
    """What "new" means, late reporting, and what was set aside."""
    ds, pds = f["datestamp"], f["prev_datestamp"]
    fys = " and ".join(str(y) for y in f["fys"])
    c = f["cur"]["contracts"]
    months = [m for m in c.get("by_month", []) if m["n"]]
    out = (f"\"New\" means transactions in USAspending's archive files dated {date_label(releases.ds_date(ds).isoformat())} "
           f"(fiscal years {fys}) that were not in the files dated {date_label(releases.ds_date(pds).isoformat())}. "
           "Agencies report late, and Defense Department contract actions appear after a 90-day delay, so a "
           "release's new transactions are spread over many months")
    if months:
        top = max(months, key=lambda m: (m["net"], m["month"]))
        out += (f": this release's new contract transactions are dated {ym_label(months[0]['month'])} to "
                f"{ym_label(months[-1]['month'])}, with the most dollars dated {ym_label(top['month'])}")
    out += "."
    if f["comparable"]:
        pm, ppm = releases.month_name(pds), "the release before it"
        out += (f" Each comparison is with the {pm} release's new transactions, measured the same way against "
                f"{ppm}, so both are at the same stage.")
    rep = [(prod, f["cur"][prod]["republished"]) for prod in ("contracts", "assistance")]
    rep = [(prod, r) for prod, r in rep if r["n"]]
    if rep:
        out += (" Not counted as new: " + " and ".join(f"{n(r['n'])} {PRODUCT_WORDS[prod]} rows ({money(r['net'])})"
                                                        for prod, r in rep)
                + " that USAspending re-published under new IDs, repeating another row on award, modification, "
                  "date and amount.")
    out += duplicate_note(f)
    gone =[(prod, f["cur"][prod]["removed"]) for prod in ("contracts", "assistance")]
    gone = [(prod, g) for prod, g in gone if g["n"] >= 1000 or abs(g["net"]) >= 1e9]
    if gone:
        out += (" " + " and ".join(f"{n(g['n'])} {PRODUCT_WORDS[prod]} transactions (net {signed(g['net'])})"
                                   for prod, g in gone)
                + f" in the {releases.month_name(pds)} files are gone from this release's.")
    return out


def duplicate_note(f: dict) -> str:
    """Within-release duplicates (duplicates.py) and the link to the duplicates report. Empty when there are none."""
    out = ""
    dup = [(prod, f["cur"][prod].get("duplicates", {}).get("same_key", {})) for prod in ("contracts", "assistance")]
    dup = [(prod, d) for prod, d in dup if d.get("n")]
    if dup:
        out += (" Also not counted: " + " and ".join(f"{n(d['n'])} {PRODUCT_WORDS[prod]} rows ({signed(d['net'])})"
                                                     for prod, d in dup)
                + " repeating a transaction ID that appears more than once in this release's files.")
    same = [(prod, f["cur"][prod].get("duplicates", {}).get("same_action", {})) for prod in ("contracts", "assistance")]
    same = [(prod, d) for prod, d in same if d.get("n_counted")]
    if same:
        out += (" Counted, though identical to another new row on award, modification, date and amount: "
                + " and ".join(f"{n(d['n_counted'])} {PRODUCT_WORDS[prod]} rows ({signed(d['net_counted'])})"
                               for prod, d in same) + ".")
    rep = f.get("duplicates_report")
    if rep:
        kinds = ("second_copy", "same_key", "same_action")
        rows = sum(s[k]["n"] for s in rep["by_product"].values() for k in kinds)
        net = sum(s[k]["net"] for s in rep["by_product"].values() for k in kinds)
        extra = " and ".join(f"FY{fy} {prod}" for prod, fy in rep.get("extra", []))
        where = (f"this release's files (including the {extra} file{'s' if ' and ' in extra else ''}, which USAspending "
                 "also regenerated and the totals above don't cover)" if extra else "this release's files")
        if rows:
            out += (f" In all, {where} have {n(rows)} rows ({signed(net)}) identical to another row; "
                    f"each is listed in the [duplicates report]({rep['url']}).")
    return out


def files_line(f: dict) -> str:
    links = []
    for prod in ("contracts", "assistance"):
        for fy in f["fys"]:
            commit, _ = f["copies"][f"cur/{prod}/{fy}"]
            if commit:
                links.append(f"[{prod} FY{fy}]({releases.HF_URL}/blob/{commit}/{releases.path(prod, fy)})")
    return ("**The files:** " + ", ".join(links[:-1]) + " and " + links[-1] + " on Hugging Face, copies of "
            "USAspending's [Award Data Archive](https://files.usaspending.gov/award_data_archive/).")


def body(f: dict) -> str:
    out = [lead(f), ""] + [f"- {b}" for b in bullets(f)] + [""]
    out += [f"*{note(f)}*", "", files_line(f), "", f"*{footer()}*"]
    return "\n".join(out) + "\n"
