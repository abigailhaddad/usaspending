"""The email, in Markdown, from facts.compute(). Every number is read from the facts dict; the only arithmetic here is
differences between two facts (this release minus the previous one) and the shares in the note."""
from __future__ import annotations

import datetime as dt
import re

from topic_mail import footer, how_url

from . import releases
from .methods import SLUG
from .rounding import round_money_parts
from .text import REPO, TEXT, TOPIC, count, t

LEAD_MIN_DOLLARS = 1e9       # the lead's change must move at least $1 billion
PRODUCT_WORDS = TEXT["product_word"]
PRODUCT_TITLE = TEXT["product_title"]
AND = TEXT["and"]


# Words kept in capitals when an ALL-CAPS name or description is put in title case (2026-11-30): legal forms,
# common acronyms and contractor names that are acronyms. A word with no vowel, a digit or a "." stays as written.
KEEP_UPPER = frozenset("""LLC LLP LP PC PLLC PA NA USA US IT AI JV DBA II III IV VI VII VIII IX XI HHS VA DOD DOE NASA
NIH FDA CDC EPA DHS ICE GSA SBA UN NATO AECOM SAIC CACI BAE KBR ICF MITRE RTX GE IBM CDW SAP HP BAH SOS AIDS HIV
STEM TV ID MRO OEM IDIQ ADP UPS DLA NAVSEA FY RN MD MRI CT PPE COVID HVAC""".split())
SMALL = frozenset({"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"})


def _word(w: str, first: bool) -> str:
    m = re.fullmatch(r"([(\"]*)(.*?)([),;:\"]*)", w)
    lead, core, tail = m.groups()
    if not core:
        return w
    acro_in_parens = "(" in lead and ")" in tail and len(core) <= 8    # "(UNMISS)", "(PPV)": an acronym stays
    if (acro_in_parens or core in KEEP_UPPER or core.rstrip(".") in KEEP_UPPER or "." in core.rstrip(".") or any(ch.isdigit() for ch in core)
            or not set(core) & set("AEIOUY")):
        out = core
    elif not first and core.lower() in SMALL:
        out = core.lower()
    elif "-" in core:
        parts = core.split("-")
        acro = any(x and not set(x) & set("AEIOUY") for x in parts)   # "SGL-HCI": a pair of acronyms
        out = "-".join(x if acro and len(x) <= 3 else _word(x, True) for x in parts)
    elif "/" in core:
        out = "/".join(_word(x, True) for x in core.split("/"))
    elif "'" in core:
        a, b = core.split("'", 1)
        out = _word(a, first) + "'" + (b.lower() if len(b) <= 1 else _word(b, True))
    elif core.startswith("MC") and len(core) > 3:
        out = "Mc" + core[2:].capitalize()
    else:
        out = core.capitalize()
    return lead + out + tail


def title_case(s: str | None) -> str:
    """An ALL-CAPS recipient name or product/program description in title case ("IT CONCEPTS, INC." -> "IT Concepts,
    Inc.", "MCKESSON CORPORATION" -> "McKesson Corporation"); text that already has lower case is left alone.
    2026-11-30: USAspending's names and descriptions came through in capitals."""
    s = " ".join(str(s or "").split())
    if not s or s != s.upper():
        return s
    return " ".join(_word(w, i == 0) for i, w in enumerate(s.split(" ")))


def what_label(what: str | None) -> str:
    """A top award's product (contracts: the PSC description) or program (assistance: "93.568 LOW-INCOME HOME ENERGY
    ASSISTANCE", the Assistance Listing number and title), in title case and without the bare listing number: the
    program's title, or "Assistance Listing 93.568" when there is no title."""
    w = " ".join(str(what or "").split())
    m = re.fullmatch(r"(\d{2}\.\d{3})\s*(.*)", w)
    if m:
        return title_case(m.group(2)) if m.group(2) else t("aln_number", number=m.group(1))
    return title_case(w)


DESCRIPTION_MAX_CHARS = 170
# Descriptions that say nothing about the award (checked against the data's text, case and punctuation aside).
VAGUE = frozenset("""see statement of work|see the statement of work|see sow|see attached|see attachment|see scope of work|
see the scope of work|see pws|see the pws|n/a|na|none|tbd|tba|not available|not applicable|unknown|award|contract|
purchase order|delivery order|task order|base award|new award|miscellaneous|various|supplies|services""".replace("\n", "").split("|"))


def is_vague(desc: str | None) -> bool:
    d = " ".join(str(desc or "").lower().split()).strip(" .,;:-_*")
    return len(d) < 4 or d in VAGUE


def description_label(desc: str | None) -> str:
    """An award's own description in readable case (title_case leaves mixed-case text alone), cut at a word if it runs
    past DESCRIPTION_MAX_CHARS, with no closing full stop (the sentence adds one)."""
    d = title_case(str(desc or "").strip().rstrip(".")).strip()
    return shorten(d, DESCRIPTION_MAX_CHARS).replace('"', "'")


def about(x: dict, prod: str) -> str:
    """One sentence on what an award is: its own description (the first transaction's description in the data) and its
    category (contracts: product or service code; assistance: program), each in readable case. A description that
    says nothing ("SEE THE STATEMENT OF WORK") is quoted and the category is offered as the clue; no description at all
    says so."""
    label = what_label(x.get("what"))
    desc = (x.get("description") or "").strip()
    c = prod == "contracts"
    if not desc:
        return t("about_none", desc="", category=t("none_category_contracts" if c else "none_category_assistance",
                                                   label=label) if label else "")
    if is_vague(desc):
        return t("about_vague", desc=description_label(desc),
                 category=t("vague_category_contracts" if c else "vague_category_assistance", label=label) if label else "")
    return t("about_informative", desc=description_label(desc),
             category=t("category_contracts" if c else "category_assistance", label=label) if label else "")


def money(x: float) -> str:
    """$12.3 billion, $845 million, $4.7 million, $12,345 (rounding.py has the rule). Sign is left to the sentence."""
    x = abs(x)
    if x >= 1e6:
        _, num, unit = round_money_parts(x)
        return t("billions" if unit == "B" else "millions", x=num)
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


SUBJECT_MAX_CHARS = 70   # as federal-ja-documents' subjects
# Words a shortened subject should not end on (federal-ja-documents render._DANGLING).
_DANGLING = frozenset({"a", "an", "and", "or", "of", "the", "for", "on", "in", "to", "at", "by", "with", "under",
                       "after", "from", "as", "its", "their", "while", "amid", "up", "down"})


def shorten(s: str, n: int) -> str:
    """s cut at a word boundary to at most n characters, ending in an ellipsis, without a dangling small word or
    punctuation at the cut (federal-ja-documents render._shorten)."""
    if len(s) <= n:
        return s
    words = s[: n - 1].rsplit(" ", 1)[0].split(" ")
    while len(words) > 1 and (words[-1].lower().strip(",;:-") in _DANGLING or not words[-1].strip(",;:-")):
        words.pop()
    return " ".join(words).rstrip(",;:-–— ") + "…"


def subject(f: dict) -> str:
    """'<topic>: $2.2 billion contract to Tote Services, LLC' (2026-12-04): the topic name and the top item (the
    largest new award, lead_award), with its amount and recipient, the recipient cut at a word if the subject would
    pass SUBJECT_MAX_CHARS. With no new award, the 2026-11-30 form: '<topic>: HHS assistance obligations up $264.8
    billion', the largest change (lead_pick) in a few words, with its one number; no date or month. The first that fits in
    SUBJECT_MAX_CHARS of: the agency's full name, its short name (text.yaml subject_agency_short), the short name
    without "obligations"; else that last one with the agency name cut at a word, so the number stays. With no
    lead: the topic name and subject_no_lead."""
    top = lead_award(f)
    if top is not None:
        prod, a = top
        words = {"topic": TOPIC, "amount": money(a["amount"]), "w": TEXT["award_noun"][prod]}
        recipient = title_case(a["recipient"])
        s = t("subject_award", recipient=recipient, **words)
        if len(s) > SUBJECT_MAX_CHARS:      # first drop a closing legal form ("Corporation"), then cut at a word
            recipient = re.sub(r"[, ]+(?:Corporation|Corp\.?|Incorporated|Inc\.?|LLC|L\.L\.C\.|Company|Co\.)$", "", recipient)
            s = t("subject_award", recipient=recipient, **words)
        if len(s) > SUBJECT_MAX_CHARS:
            room = SUBJECT_MAX_CHARS - (len(s) - len(recipient))
            s = t("subject_award", recipient=shorten(recipient, max(room, 2)), **words)
        return s
    pick = lead_pick(f)
    if pick is None:
        return t("subject_no_lead", topic=TOPIC)
    _, a, b, which = pick
    w = PRODUCT_WORDS[which[1]]
    words = {"topic": TOPIC, "direction": TEXT["up"] if a > b else TEXT["down"], "diff": money(abs(a - b))}
    if which[0] == "net":
        return shorten(t("subject", what=t("subject_net", w=w), **words), SUBJECT_MAX_CHARS)
    if which[0] == "deob":
        return shorten(t("subject", what=t("subject_deob", w=w), **words), SUBJECT_MAX_CHARS)
    name = f["agency_names"].get(which[2], which[2])
    short = TEXT["subject_agency_short"].get(name, name)
    for what in (t("subject_agency", agency=name, w=w), t("subject_agency", agency=short, w=w),
                 t("subject_agency_compact", agency=short, w=w)):
        s = t("subject", what=what, **words)
        if len(s) <= SUBJECT_MAX_CHARS:
            return s
    room = SUBJECT_MAX_CHARS - (len(s) - len(short))   # characters left for the agency name
    return t("subject", what=t("subject_agency_compact", agency=shorten(short, max(room, 2)), w=w), **words)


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
    """The largest new award, in plain words (lead_award). With no new award in the data, the old opening: the largest
    dollar change from the previous release (swing_lead)."""
    top = lead_award(f)
    if top is None:
        return swing_lead(f)
    prod, a = top
    key = "lead_award" if f.get("prev_datestamp") else "lead_award_first"
    return t(key, month=releases.month_name(f["datestamp"]), amount=money(a["amount"]), w=TEXT["award_noun"][prod],
             recipient=title_case(a["recipient"]), url=a["url"], agency=the(a["agency"]), sub=_sub(a),
             date=date_label(a["action_date"]), prev_month=releases.month_name(f["prev_datestamp"]),
             about=about(a, prod))


def swing_lead(f: dict) -> str:
    """The largest dollar change, with one number: the change itself."""
    m, pm = releases.month_label(f["datestamp"]), releases.month_name(f["prev_datestamp"])
    if not f["comparable"]:
        return t("lead_not_comparable", month=m, prev_month=pm)
    pick = lead_pick(f)
    if pick is None:
        return t("lead_no_change", month=m, prev_month=pm)
    ph, a, b, _ = pick
    return t("lead", month=releases.month_name(f["datestamp"]), measure=ph,
             direction=TEXT["up"] if a > b else TEXT["down"], diff=money(abs(a - b)), prev_month=pm)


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


def _sub(x: dict) -> str:
    return t("award_sub", sub=x["sub_agency"]) if x.get("sub_agency") and x["sub_agency"] != x["agency"] else ""


def _award_line(x: dict, prod: str) -> str:
    return t("award_line", recipient=title_case(x["recipient"]), url=x["url"], amount=money(x["amount"]),
             agency=the(x["agency"]), sub=_sub(x), id=x["id"], about=about(x, prod))


def lead_award(f: dict) -> tuple[str, dict] | None:
    """(product, award) of the largest new award of the release, contract or assistance (the first of the two on a tie).
    None when neither product has a new award. Not a month-to-month change: those swing with the fiscal year."""
    best = None
    for prod in ("contracts", "assistance"):
        for a in (f["cur"][prod].get("top_awards") or [])[:1]:
            if best is None or a["amount"] > best[1]["amount"]:
                best = (prod, a)
    return best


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
    if pick:
        ph, a, b, _ = pick
        out.append(t("swing", measure=ph, direction=TEXT["up"] if a > b else TEXT["down"], diff=money(abs(a - b)),
                     prev_month=pm, yearend=year_end_note(f)))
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
        # facts.TOP_AWARDS cuts the list: say how many and how many more (Abigail, 2026-12-01: no silent cuts)
        head = (t("bullet_biggest_cut", k=n(len(top)), rest=n(x["n"] - len(top))) if x["n"] > len(top)
                else t("bullet_biggest"))
        lead = lead_award(f)
        def line(a: dict) -> str:   # the top item's award is not described twice
            if lead and lead[0] == prod and lead[1] is a:
                return t("award_line_top", recipient=title_case(a["recipient"]), url=a["url"], amount=money(a["amount"]), id=a["id"])
            return _award_line(a, prod)
        top = (head + "\n" + "\n".join(f"    - {line(a)}" for a in top)) if top else ""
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
        largest = (t("terminations_largest", id=big["id"], url=big["url"], recipient=title_case(big["recipient"]),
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
        if lead_pick(f) is None:       # with a biggest-change item, the caveat is beside it (bullets)
            out += year_end_note(f)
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
        # the same rows and absolute dollars as the report's own headline (duplicates.alarm), so the two agree
        from .duplicates import alarm
        rows, gross = alarm(rep["by_product"])
        ex = rep.get("extra", [])
        extra = AND.join(t("note_extra_item", fy=fy, product=prod) for prod, fy in ex)
        where = (t("note_where_extra", extra=extra, files=count("note_files_word", len(ex))) if extra
                 else t("note_where"))
        if rows:
            out += t("note_in_all", where=where, n=n(rows), amount=money(gross), url=rep["url"])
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
    """2026-12-04: "## Top item" heads the largest new award (lead_award); the biggest change from the previous release
    (lead_pick) is the first item under "Also in this release", with the year-end caveat beside it, and a short line
    says what an award, an obligation and a release are. With no new award in the data, the old opening (the largest
    change) heads the page when one moved $1 billion; with neither the opening line stands alone."""
    heads = lead_award(f) is not None or lead_pick(f) is not None
    out = ([f"## {t('heading_top')}", "", lead(f), "", t("terms"), "", f"## {t('heading_rest')}", ""] if heads
           else [lead(f), "", t("terms"), ""])
    out += [f"- {b}" for b in bullets(f)] + [""]
    out += [f"*{note(f)}*", "", files_line(f), "", footer(how_url(SLUG), REPO, claude=False)]
    return "\n".join(out) + "\n"
