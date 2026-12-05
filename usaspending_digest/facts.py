"""Every number in the email, computed with DuckDB from the mirror's copies of USAspending's archive files.
Nothing is estimated or modelled.

Unit: one row is one transaction (a contract action or an assistance action), identified by USAspending's
transaction unique key. Dollars are `federal_action_obligation`, the amount that transaction obligated; a negative
amount is a deobligation. Loans and loan guarantees carry no obligation in that field (their face value and subsidy
cost are separate columns), so they add nothing to the dollar totals.

"New in a release": a transaction in that release's files whose key was not in the previous release's files, minus
"republished" rows, which are either (a) dropped by the serve layer's reload-window rule (compact_serve.
RELOAD_WINDOWS: a contract row last modified inside a window whose award/modification/date/amount group has an
older copy; each window checked against FPDS) or (b) a new key that repeats a previous-release row on award,
modification number, action date and amount. USAspending sometimes re-publishes a transaction under a new key (in
November 2026, about 15,600 FY2026 Defense contract rows, and about 19,200 in FY2025, which this doesn't read);
counting those as new would count the money twice. Also left out: extra copies of a transaction key that appears more than once in the release (one copy is kept). New rows
identical to another new row (award, modification, date, amount) are counted; duplicates.py explains why and writes
every such row to the duplicates report.

Every comparison is between two releases' new transactions (this release's against the previous release's), each
measured against the release before it: the same stage. Agencies are grouped by awarding agency code.
"""
from __future__ import annotations

import duckdb

from . import duplicates
from .snapshot import AWARD, KEY

TOP_AWARDS = 3
TERMINATIONS = ("E", "F", "X")   # FPDS action types: terminate for default, for convenience, for cause


def _new(con: duckdb.DuckDBPyConnection, p: str, cur: str, prev: str, tag: str) -> str:
    """Temp table new_<tag>_<p>: rows as published in cur whose key is not in prev, flagged:
    cross_release  repeats a prev row (award, modification, date, amount) under a new key
    second_copy    repeats a row of cur whose key was in prev: two copies of one transaction in this release
    reload_window  dropped from cur by the reload-window rule
    republished    either of those; left out of the totals
    same_key       a second (third...) copy of a key already in this release's rows; left out
    same_action    a second (third...) row of a group of the remaining new rows identical on award, modification, date
                   and amount (in_same_group marks every member; the copy kept is the lowest key, reload-window rows
                   last); left out only where duplicates.EXCLUDE_SAME_ACTION says so
    counted        in the totals"""
    k, a = KEY[p], AWARD[p]
    t = f"new_{tag}_{p}"
    grp = f"{a}, modification_number, action_date, round(federal_action_obligation, 2)"
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE {t} AS
        WITH n AS (SELECT c.* FROM {cur}_raw c ANTI JOIN {prev} q ON q.{k} = c.{k}),
        rep AS (SELECT DISTINCT n.{k} FROM n SEMI JOIN {prev} q
                ON q.{a} = n.{a}
               AND q.modification_number IS NOT DISTINCT FROM n.modification_number
               AND q.action_date IS NOT DISTINCT FROM n.action_date
               AND round(q.federal_action_obligation, 2) IS NOT DISTINCT FROM round(n.federal_action_obligation, 2)),
        sc AS (SELECT DISTINCT n.{k} FROM n SEMI JOIN (SELECT c.* FROM {cur}_raw c SEMI JOIN {prev} q ON q.{k} = c.{k}) o
               ON o.{a} = n.{a}
              AND o.modification_number IS NOT DISTINCT FROM n.modification_number
              AND o.action_date IS NOT DISTINCT FROM n.action_date
              AND round(o.federal_action_obligation, 2) IS NOT DISTINCT FROM round(n.federal_action_obligation, 2)),
        f AS (SELECT n.*, coalesce(n.{k} IN (SELECT {k} FROM rep), false) AS cross_release,
                     coalesce(n.{k} IN (SELECT {k} FROM sc), false) AS second_copy,
                     coalesce(n.{k} NOT IN (SELECT {k} FROM {cur} WHERE {k} IS NOT NULL), false) AS reload_window,
                     row_number() OVER (PARTITION BY n.{k} ORDER BY n.source_file, n.last_modified_date, n.action_date,
                                        n.federal_action_obligation) > 1 AS same_key
              FROM n),
        g AS (SELECT *, NOT cross_release AND NOT second_copy AND NOT same_key AS pool FROM f)
        SELECT * EXCLUDE (pool), cross_release OR reload_window AS republished,
               pool AND count(*) OVER (PARTITION BY pool, {grp}) > 1 AS in_same_group,
               pool AND row_number() OVER (PARTITION BY pool, {grp} ORDER BY reload_window, {k}) > 1 AS same_action
        FROM g""")
    excl = "same_action" if duplicates.EXCLUDE_SAME_ACTION[p] else "false"
    con.execute(f"ALTER TABLE {t} ADD COLUMN counted BOOLEAN")
    con.execute(f"UPDATE {t} SET counted = NOT republished AND NOT same_key AND NOT {excl}")
    return t


def _removed(con, p: str, cur: str, prev: str) -> dict:
    """prev rows whose key is gone from cur and that no cur row repeats (award, modification, date, amount)."""
    k, a = KEY[p], AWARD[p]
    n, s = con.execute(f"""
        WITH g AS (SELECT q.* FROM {prev} q ANTI JOIN {cur} c ON c.{k} = q.{k})
        SELECT count(*), coalesce(sum(federal_action_obligation), 0) FROM g ANTI JOIN {cur} c
          ON c.{a} = g.{a} AND c.modification_number IS NOT DISTINCT FROM g.modification_number
         AND c.action_date IS NOT DISTINCT FROM g.action_date
         AND round(c.federal_action_obligation, 2) IS NOT DISTINCT FROM round(g.federal_action_obligation, 2)
    """).fetchone()
    return {"n": int(n), "net": float(s)}


def _base_filter(p: str) -> str:
    """A transaction that starts an award: contracts modification 0 of an award (not an IDV); assistance an action
    type starting with A ("New award": A, A1, A2) on a non-aggregate record."""
    if p == "contracts":
        return "modification_number = '0' AND contract_award_unique_key LIKE 'CONT_AWD_%'"
    return "action_type_code LIKE 'A%' AND coalesce(record_type_code, '') <> '1'"


def _agency_names(con, views: list[str]) -> dict[str, str]:
    sql = " UNION ALL ".join(f"SELECT awarding_agency_code c, awarding_agency_name n FROM {v}" for v in views)
    rows = con.execute(f"SELECT c, n, count(*) k FROM ({sql}) WHERE c IS NOT NULL GROUP BY 1, 2 "
                       "ORDER BY c, k DESC, n").fetchall()
    out: dict[str, str] = {}
    for c, n, _ in rows:
        out.setdefault(c, n)
    return out


def changes(con: duckdb.DuckDBPyConnection, p: str, cur: str, prev: str, tag: str, full: bool) -> dict:
    """One product's new transactions in `cur` relative to `prev`. full=False skips what only the newest release
    shows (award lists, dated months)."""
    t = _new(con, p, cur, prev, tag)
    a = AWARD[p]
    out: dict = {}
    r = con.execute(f"""SELECT count(*) FILTER (WHERE counted),
        coalesce(sum(federal_action_obligation) FILTER (WHERE counted), 0),
        coalesce(sum(federal_action_obligation) FILTER (WHERE counted AND federal_action_obligation > 0), 0),
        coalesce(sum(federal_action_obligation) FILTER (WHERE counted AND federal_action_obligation < 0), 0),
        count(*) FILTER (WHERE counted AND federal_action_obligation < 0),
        count(*) FILTER (WHERE republished),
        coalesce(sum(federal_action_obligation) FILTER (WHERE republished), 0)
        FROM {t}""").fetchone()
    out.update(n=int(r[0]), net=float(r[1]), obligated=float(r[2]), deobligated=float(r[3]), n_deob=int(r[4]),
               republished={"n": int(r[5]), "net": float(r[6])})
    out["duplicates"] = duplicates.summary(con, duplicates.build(con, p, t, cur, prev, f"dups_{tag}_{p}",
                                                                 partners=full))
    out["cur_rows"] = int(con.execute(f"SELECT count(*) FROM {cur}").fetchone()[0])
    out["prev_rows"] = int(con.execute(f"SELECT count(*) FROM {prev}").fetchone()[0])
    out["removed"] = _removed(con, p, cur, prev)

    # new awards: awards whose starting transaction is new in this release and that had no transaction at all in
    # prev (a starting transaction that turns up late for an award already in prev is not a new award);
    # amount = all their rows in cur
    con.execute(f"""CREATE OR REPLACE TEMP TABLE awards_{tag}_{p} AS
        WITH b AS (SELECT DISTINCT {a} FROM {t} WHERE counted AND {_base_filter(p)}
                   EXCEPT SELECT {a} FROM {prev})
        SELECT c.{a}, sum(c.federal_action_obligation) AS amount FROM {cur} c SEMI JOIN b USING ({a})
        GROUP BY 1""")
    n, s = con.execute(f"SELECT count(*), coalesce(sum(amount), 0) FROM awards_{tag}_{p}").fetchone()
    out["new_awards"] = {"n": int(n), "amount": float(s)}

    rows = con.execute(f"""SELECT awarding_agency_code, count(*), sum(federal_action_obligation) FROM {t}
        WHERE counted AND awarding_agency_code IS NOT NULL GROUP BY 1""").fetchall()
    out["by_agency"] = {c: {"n": int(k), "net": float(v or 0)} for c, k, v in rows}

    if p == "contracts":
        codes = ", ".join(f"'{c}'" for c in TERMINATIONS)
        k, s = con.execute(f"""SELECT count(*), coalesce(sum(federal_action_obligation), 0) FROM {t}
            WHERE counted AND action_type_code IN ({codes})""").fetchone()
        out["terminations"] = {"n": int(k), "net": float(s)}

    if full:
        what = ("b.product_or_service_code_description" if p == "contracts"
                else "b.cfda_number || ' ' || coalesce(b.cfda_title, '')")
        ident = "b.award_id_piid" if p == "contracts" else "coalesce(b.award_id_fain, b.award_id_uri)"
        top = con.execute(f"""
            WITH base AS (SELECT * FROM {t} WHERE counted AND {_base_filter(p)}
                          QUALIFY row_number() OVER (PARTITION BY {a} ORDER BY action_date, {KEY[p]}) = 1)
            SELECT w.{a}, w.amount, {ident}, b.recipient_name, b.awarding_agency_code, b.awarding_agency_name,
                   b.awarding_sub_agency_name, b.action_date, b.usaspending_permalink, {what},
                   coalesce(nullif(trim(b.prime_award_base_transaction_description), ''),
                            nullif(trim(b.transaction_description), ''))
            FROM awards_{tag}_{p} w JOIN base b USING ({a})
            ORDER BY w.amount DESC, w.{a} LIMIT {TOP_AWARDS}""").fetchall()   # description: the award's own, from its first transaction
        out["top_awards"] = [{"award_key": r[0], "amount": float(r[1]), "id": r[2], "recipient": r[3],
                              "agency_code": r[4], "agency": r[5], "sub_agency": r[6], "action_date": str(r[7]),
                              "url": r[8], "what": (r[9] or "").strip(),
                              "description": (r[10] or "").strip()} for r in top]
        rows = con.execute(f"""SELECT strftime(action_date, '%Y-%m'), count(*), sum(federal_action_obligation)
            FROM {t} WHERE counted GROUP BY 1 ORDER BY 1""").fetchall()
        out["by_month"] = [{"month": m, "n": int(k), "net": float(v or 0)} for m, k, v in rows]
        if p == "contracts":
            r = con.execute(f"""SELECT award_id_piid, recipient_name, awarding_agency_name, federal_action_obligation,
                    usaspending_permalink, action_type FROM {t}
                WHERE counted AND action_type_code IN ({codes})
                ORDER BY federal_action_obligation, {KEY[p]} LIMIT 1""").fetchone()
            if r and r[3] < 0:
                out["terminations"]["largest"] = {"id": r[0], "recipient": r[1], "agency": r[2], "amount": float(r[3]),
                                                  "url": r[4], "action_type": r[5]}
    return out


def compute(con: duckdb.DuckDBPyConnection, plan: dict) -> dict:
    """All facts for one release, from the views snapshot.views() made. f["prev"] is None when the previous
    release's own changes can't be measured (the mirror is missing a copy)."""
    f: dict = {"datestamp": plan["datestamp"], "prev_datestamp": plan["prev"], "fys": list(plan["fys"]),
               "copies": {f"{r}/{p}/{fy}": (c.commit, c.datestamp) for (r, p, fy), c in plan["copies"].items()}}
    have = {r for (r, _, _) in plan["copies"]}
    if not plan["prev"] or "prev" not in have:
        raise ValueError(f"no previous release to compare {plan['datestamp']} with: {plan['problems']}")
    f["cur"] = {p: changes(con, p, f"cur_{p}", f"prev_{p}", "cur", True) for p in ("contracts", "assistance")}
    comparable = "prev2" in have and not plan["problems"]
    f["comparable"] = comparable
    f["prev"] = ({p: changes(con, p, f"prev_{p}", f"prev2_{p}", "prev", False) for p in ("contracts", "assistance")}
                 if comparable else None)
    f["agency_names"] = _agency_names(con, ["cur_contracts", "cur_assistance", "prev_contracts", "prev_assistance"])
    return f
