"""The email, in Markdown, from facts.compute(). Every number is read from the facts dict; the only arithmetic here is
differences between two facts (this release minus the previous one) and the shares in the note."""
from __future__ import annotations

import datetime as dt

from topic_mail import footer, how_url

from . import releases
from .methods import SLUG
from .text import REPO, TEXT, count, t

LEAD_MIN_DOLLARS = 1e9       # the lead's change must move at least $1 billion
PRODUCT_WORDS = TEXT["product_word"]
PRODUCT_TITLE = TEXT["product_title"]
AND = TEXT["and"]


def money(x: float) -> str:
    """$12.3 billion, $845.2 million, $12,345. Sign is left to the sentence."""
    x = abs(x)
    if x >= 1e9:
        return t("billions", x=f"{x / 1e9:,.1f}")
    if x >= 1e6:
        return t("millions", x=f"{x / 1e6:,.1f}")
    return f"${x:,.0f}"


def signed(x: float) -> str:
    return ("-" if x < 0 else "") + money(x)


def n(x: int) -> str:
    return f"{x:,}"


def the(agency: str) -> str:
    """'Department of Defense' -> 'the Department of Defense'; names that are already a proper noun on their own
    ('NASA'-style acronyms) don't occur in USAspending's toptier names, so always add it."""
    return agency if agency.lower().startswith("the ") else t("the_agency", agency=agency)


def date_label(d: str) -> str:
    x = dt.date.fromisoformat(d)
    return f"{x:%B} {x.day}, {x.year}"


def ym_label(ym: str) -> str:
    return dt.date(int(ym[:4]), int(ym[5:7]), 1).strftime("%B %Y")


def subject(f: dict) -> str:
    return t("subject", month=releases.month_label(f["datestamp"]))


def _measures(f: dict) -> list[tuple[str, float, float, tuple]]:
    """(phrase, now, before, which) dollar candidates for the lead. `which` names the fact, so the bullets can leave
    out what the lead already says: ("net", product), ("deob", product) or ("agency", product, code)."""
    c, p = f["cur"], f["prev"]
    out = []
    for prod in ("contracts", "assistance"):
        w = PRODUCT_WORDS[prod]
        out += [(t("measure_new_obligations", w=w), c[prod]["net"], p[prod]["net"], ("net", prod)),
                (t("measure_deobligations", w=w), -c[prod]["deobligated"], -p[prod]["deobligated"], ("deob", prod))]
        for x in agency_changes(f, prod)[:1] + agency_changes(f, prod, falling=True)[:1]:
            out.append((t("measure_agency_obligations", w=w, agency=the(x["agency"])), x["now"], x["before"],
                        ("agency", prod, x["code"])))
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


def lead_pick(f: dict) -> tuple | None:
    """The lead's (phrase, now, before, which): the largest dollar change from the previous release, of at least
    LEAD_MIN_DOLLARS. None when nothing is comparable or nothing moved that much."""
    if not f["comparable"]:
        return None
    cands = [(abs(a - b), -i, (ph, a, b, which)) for i, (ph, a, b, which) in enumerate(_measures(f))
             if abs(a - b) >= LEAD_MIN_DOLLARS]
    return max(cands, key=lambda c: (c[0], c[1]))[2] if cands else None   # a tie goes to the measure listed first


def lead(f: dict) -> str:
    """The largest dollar change, with one number: the change itself."""
    m, pm = releases.month_label(f["datestamp"]), releases.month_name(f["prev_datestamp"])
    if not f["comparable"]:
        return t("lead_not_comparable", month=m, prev_month=pm)
    pick = lead_pick(f)
    if pick is None:
        return t("lead_no_change", month=m, prev_month=pm)
    ph, a, b, _ = pick
    return t("lead", month=releases.month_name(f["datestamp"]), measure=ph,
             direction=TEXT["up"] if a > b else TEXT["down"], diff=money(abs(a - b)), prev_month=pm,
             note=year_end_note(f))


def year_end_note(f: dict) -> str:
    """Month-to-month changes swing around the fiscal year's end (Sept. 30); say so when either release is the first
    after it, since there is no year-earlier release to compare with."""
    if releases.ds_date(f["prev_datestamp"]).month == 10:
        return t("year_end_prev", prev_month=releases.month_name(f["prev_datestamp"]))
    if releases.ds_date(f["datestamp"]).month == 10:
        return t("year_end_this")
    return ""


def _move(a: float, b: float, pm: str, kind: str = "dollars") -> str:
    d = a - b
    if (kind == "dollars" and abs(d) < 0.5) or d == 0:
        return t("same_as", prev_month=pm)
    return t("moved", direction=TEXT["up"] if d > 0 else TEXT["down"], amount=_fmt(abs(d), kind), prev_month=pm)


def _award_line(x: dict) -> str:
    sub = t("award_sub", sub=x["sub_agency"]) if x.get("sub_agency") and x["sub_agency"] != x["agency"] else ""
    what = t("award_what", what=x["what"]) if x.get("what") else ""
    return t("award_line", recipient=x["recipient"], url=x["url"], amount=money(x["amount"]), agency=the(x["agency"]),
             sub=sub, id=x["id"], what=what)


def bullets(f: dict) -> list[str]:
    """Changes from the previous release; standing facts (which agency obligated the most) only when they changed.
    The lead's change is not repeated here, and rows USAspending re-published are said where their product's total
    is."""
    c, p, comp = f["cur"], f["prev"], f["comparable"]
    pm = releases.month_name(f["prev_datestamp"])
    pick = lead_pick(f) if comp else None
    said = pick[3] if pick else None
    lead_diff = pick[1] - pick[2] if pick else None
    out: list[str] = []
    for prod in ("contracts", "assistance"):
        x = c[prod]
        move = t("bullet_move", move=_move(x["net"], p[prod]["net"], pm)) if comp and said != ("net", prod) else ""
        r = x["republished"]
        rep = t("bullet_republished", n=n(r["n"]), w=PRODUCT_WORDS[prod], amount=signed(r["net"])) if r["n"] else ""
        out.append(t("bullet_product", title=PRODUCT_TITLE[prod], net=money(x["net"]), n=n(x["n"]), move=move,
                     deob=money(x["deobligated"])) + rep)
    for prod in ("contracts", "assistance"):
        x = c[prod]["new_awards"]
        move = t("bullet_new_awards_move", move=_move(x["n"], p[prod]["new_awards"]["n"], pm, "count")) if comp else ""
        top = c[prod].get("top_awards") or []
        top = (t("bullet_biggest") + "\n" + "\n".join(f"    - {_award_line(a)}" for a in top)) if top else ""
        out.append(t("bullet_new_awards", w=PRODUCT_WORDS[prod], n=n(x["n"]), move=move, amount=money(x["amount"]),
                     top=top))
    if comp:
        parts = []
        for prod in ("contracts", "assistance"):
            def is_lead(r: dict) -> bool:   # the lead's agency, or one whose change is the lead's whole change
                return bool(said) and said[1] == prod and (said[2:] == (r["code"],) or abs(r["diff"] - lead_diff) < 0.5)
            up = [r for r in agency_changes(f, prod) if not is_lead(r)][:1]
            down = [r for r in agency_changes(f, prod, falling=True) if not is_lead(r)][:1]
            big = max(up + down, key=lambda r: (abs(r["diff"]), r["code"]), default=None)
            if big:
                parts.append(t("agency_change", w=PRODUCT_WORDS[prod], agency=the(big["agency"]),
                               direction=TEXT["up"] if big["diff"] > 0 else TEXT["down"], diff=money(abs(big["diff"])),
                               to=t("agency_change_to", now=money(big["now"])) if big["now"] >= 0 else ""))
        if parts:
            out.append(t("bullet_agency_changes", parts="; ".join(parts)))
    tm = c["contracts"]["terminations"]
    if tm["n"] or (comp and p["contracts"]["terminations"]["n"]):
        move = t("bullet_move", move=_move(tm["n"], p["contracts"]["terminations"]["n"], pm, "count")) if comp else ""
        deob = t("terminations_deob", amount=money(tm["net"])) if tm["net"] < 0 else ""
        big = tm.get("largest")
        largest = (t("terminations_largest", id=big["id"], url=big["url"], recipient=big["recipient"],
                     agency=the(big["agency"]), amount=money(big["amount"])) if big else "")
        out.append(t("bullet_terminations", n=n(tm["n"]), move=move, deob=deob, largest=largest))
    if comp:
        for prod in ("contracts", "assistance"):
            now, before = leader(c[prod]["by_agency"]), leader(p[prod]["by_agency"])
            if now and before and now != before:
                names = f["agency_names"]
                out.append(t("bullet_leader", w=PRODUCT_WORDS[prod], now=the(names.get(now, now)),
                             amount=money(c[prod]["by_agency"][now]["net"]), before=the(names.get(before, before)),
                             prev_month=pm))
    return out


def note(f: dict) -> str:
    """What "new" means, late reporting, and what was set aside."""
    ds, pds = f["datestamp"], f["prev_datestamp"]
    fys = AND.join(str(y) for y in f["fys"])
    c = f["cur"]["contracts"]
    months = [m for m in c.get("by_month", []) if m["n"]]
    span = ""
    if months:
        top = max(months, key=lambda m: (m["net"], m["month"]))
        span = t("note_months", first=ym_label(months[0]["month"]), last=ym_label(months[-1]["month"]),
                 top=ym_label(top["month"]))
    out = t("note_new", date=date_label(releases.ds_date(ds).isoformat()), fys=fys,
            prev_date=date_label(releases.ds_date(pds).isoformat()), months=span)
    if f["comparable"]:
        out += t("note_comparison", prev_month=releases.month_name(pds))
    out += duplicate_note(f)
    gone =[(prod, f["cur"][prod]["removed"]) for prod in ("contracts", "assistance")]
    gone = [(prod, g) for prod, g in gone if g["n"] >= 1000 or abs(g["net"]) >= 1e9]
    if gone:
        out += t("note_gone", items=AND.join(t("note_gone_item", n=n(g["n"]), w=PRODUCT_WORDS[prod], amount=signed(g["net"]))
                                             for prod, g in gone), prev_month=releases.month_name(pds))
    return out


def duplicate_note(f: dict) -> str:
    """Within-release duplicates (duplicates.py) and the link to the duplicates report. Empty when there are none."""
    out = ""
    dup = [(prod, f["cur"][prod].get("duplicates", {}).get("same_key", {})) for prod in ("contracts", "assistance")]
    dup = [(prod, d) for prod, d in dup if d.get("n")]
    if dup:
        out += t("note_same_key", items=AND.join(t("note_rows", n=n(d["n"]), w=PRODUCT_WORDS[prod], amount=signed(d["net"]))
                                                 for prod, d in dup))
    same = [(prod, f["cur"][prod].get("duplicates", {}).get("same_action", {})) for prod in ("contracts", "assistance")]
    same = [(prod, d) for prod, d in same if d.get("n_counted")]
    if same:
        out += t("note_same_action", items=AND.join(
            t("note_rows", n=n(d["n_counted"]), w=PRODUCT_WORDS[prod], amount=signed(d["net_counted"])) for prod, d in same))
    rep = f.get("duplicates_report")
    if rep:
        kinds = ("second_copy", "same_key", "same_action")
        rows = sum(s[k]["n"] for s in rep["by_product"].values() for k in kinds)
        net = sum(s[k]["net"] for s in rep["by_product"].values() for k in kinds)
        ex = rep.get("extra", [])
        extra = AND.join(t("note_extra_item", fy=fy, product=prod) for prod, fy in ex)
        where = (t("note_where_extra", extra=extra, files=count("note_files_word", len(ex))) if extra
                 else t("note_where"))
        if rows:
            out += t("note_in_all", where=where, n=n(rows), amount=signed(net), url=rep["url"])
    return out


def files_line(f: dict) -> str:
    links = []
    for prod in ("contracts", "assistance"):
        for fy in f["fys"]:
            commit, _ = f["copies"][f"cur/{prod}/{fy}"]
            if commit:
                links.append(t("files_link", product=prod, fy=fy, url=f"{releases.HF_URL}/blob/{commit}/{releases.path(prod, fy)}"))
    return t("files_line", links=", ".join(links[:-1]), last=links[-1])


def body(f: dict) -> str:
    out = [f"**{t('heading_top')}**", "", lead(f), ""] + [f"- {b}" for b in bullets(f)] + [""]
    out += [f"*{note(f)}*", "", files_line(f), "", footer(how_url(SLUG), REPO, claude=False)]
    return "\n".join(out) + "\n"
