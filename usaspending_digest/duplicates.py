"""Rows in a release's archive files that are identical to another row, written up so they can be sent to USAspending.

Each release gets reports/duplicates/<datestamp>.csv (one line per copy) and <datestamp>.md (the summary). Kinds:

second_copy  A row whose transaction key is new in this release and that is identical, on award, modification number,
             action date and amount, to another row in this release whose key was in the previous release: two
             copies of one transaction in this release under different keys. USAspending's November 2026 reload
             added 15,567 of these to the FY2026 contracts file (fedspendingtransparency/usaspending-api#4855).
same_key     A transaction key that appears more than once in this release's files.
same_action  Two or more rows new in this release (and not one of the above) identical to each other on award,
             modification number, action date and amount. When both copies of a re-published transaction are new
             in the same release they land here. So do real separate transactions: on 12 November 2026 contract
             groups FPDS had a separate record (transaction number) for each row, and on 12 assistance groups
             USAspending's API lists each row as its own transaction (they differ in the URI part of the key).
rekeyed      A row whose key is new, identical to a previous-release row but to no row in this release with an
             older key: the same transaction under a new key, not two copies. Listed, not counted as a duplicate.

Scope: every All file that carries the release's datestamp, each compared with that file's previous copy: the
email's two fiscal years against the previous release, and any older year USAspending regenerated in the same cycle.

What the email does: rows matching a previous-release row (second_copy or rekeyed) and reload-window rows are left
out of its totals (facts.py: republished; a second_copy row matching only a restated row is counted, and its
in_email_totals says so);
extra same_key copies are left out (one copy is kept); same_action rows are counted unless EXCLUDE_SAME_ACTION says
otherwise, since the evidence above shows many are separate transactions.

ALARM: a release with ALARM_ROWS rows or ALARM_DOLLARS (absolute amounts) identical to another row gets a GitHub
issue (the workflow opens it from out/duplicates_alarm.md). Rows counted for the alarm: second_copy, same_key, and
contract same_action. Assistance same_action rows count only toward the dollars: about 1,400 of them, nearly all $0
HHS rows the API lists as separate transactions, turn up in a normal month.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import duckdb

from .snapshot import AWARD, KEY

EXCLUDE_SAME_ACTION = {"contracts": False, "assistance": False}
ALARM_ROWS = 1000
ALARM_DOLLARS = 1e9
KINDS = ("second_copy", "same_key", "same_action", "rekeyed")
DUPLICATE_KINDS = ("second_copy", "same_key", "same_action")    # rekeyed rows are one transaction, not two copies
LABEL = {
    "second_copy": "New key, identical to another row in this release whose key was in the previous release",
    "same_key": "Same transaction key more than once in this release",
    "same_action": "New rows identical to another new row in this release",
    "rekeyed": "New key, identical to a previous-release row but to no older-key row in this release (re-keyed)",
}
REPO_URL = "https://github.com/abigailhaddad/usaspending"
CSV_COLUMNS = ["release", "product", "kind", "group_id", "copy", "transaction_key", "award_id", "award_unique_key",
               "modification_number", "action_date", "federal_action_obligation", "awarding_agency_code",
               "awarding_agency_name", "recipient_name", "last_modified_date", "source_file", "award_url",
               "in_email_totals", "dropped_by_reload_window"]


def report_path(datestamp: str, ext: str = "md") -> str:
    return f"reports/duplicates/{datestamp}.{ext}"


def report_url(datestamp: str) -> str:
    return f"{REPO_URL}/blob/main/{report_path(datestamp)}"


def _data(p: str, x: str) -> str:
    ident = f"{x}.award_id_piid" if p == "contracts" else f"coalesce({x}.award_id_fain, {x}.award_id_uri)"
    return (f"{x}.{KEY[p]} AS transaction_key, {ident} AS award_id, {x}.{AWARD[p]} AS award_unique_key, "
            f"{x}.modification_number, {x}.action_date, {x}.federal_action_obligation, {x}.awarding_agency_code, "
            f"{x}.awarding_agency_name, {x}.recipient_name, {x}.last_modified_date, {x}.source_file, "
            f"{x}.usaspending_permalink AS award_url")


def _gid(p: str, x: str) -> str:
    return (f"left(md5(concat_ws('|', '{p}', {x}.{AWARD[p]}, {x}.modification_number, {x}.action_date::VARCHAR, "
            f"round({x}.federal_action_obligation, 2)::VARCHAR)), 12)")


def _same(p: str, x: str, y: str) -> str:
    a = AWARD[p]
    return (f"{x}.{a} = {y}.{a} AND {x}.modification_number IS NOT DISTINCT FROM {y}.modification_number "
            f"AND {x}.action_date IS NOT DISTINCT FROM {y}.action_date "
            f"AND round({x}.federal_action_obligation, 2) IS NOT DISTINCT FROM round({y}.federal_action_obligation, 2)")


def build(con: duckdb.DuckDBPyConnection, p: str, t: str, cur: str, prev: str, out: str,
          partners: bool = True) -> str:
    """Temp table `out`: one row per copy, from facts._new's table t (new rows of cur against prev) and {cur}_raw.
    partners=False leaves out the previous-release side of rekeyed groups (prev may have only the key columns)."""
    k = KEY[p]
    order = "source_file, last_modified_date, action_date, federal_action_obligation"   # as facts._new's same_key
    parts = [f"""
        SELECT CASE WHEN n.second_copy THEN 'second_copy' ELSE 'rekeyed' END AS kind, {_gid(p, 'n')} AS
               group_id, 'new key' AS copy, true AS extra, n.counted AS in_email_totals,
               n.reload_window AS dropped_by_reload_window, {_data(p, 'n')}
        FROM {t} n WHERE n.second_copy OR n.cross_release""",
             f"""
        SELECT DISTINCT 'second_copy' AS kind, {_gid(p, 'c')} AS group_id, 'key also in the previous release' AS copy,
               false AS extra, NULL::BOOLEAN AS in_email_totals, NULL::BOOLEAN AS dropped_by_reload_window,
               {_data(p, 'c')}
        FROM {cur}_raw c SEMI JOIN {prev} q ON q.{k} = c.{k}
        SEMI JOIN (SELECT * FROM {t} WHERE second_copy) n ON {_same(p, 'c', 'n')}""",
             f"""
        SELECT 'same_key' AS kind, left(md5('{p}|' || s.{k}), 12) AS group_id,
               CASE WHEN s.rn = 1 THEN 'first copy' ELSE 'same key again' END AS copy, s.rn > 1 AS extra,
               CASE WHEN tk.k IS NULL THEN NULL ELSE s.rn = 1 AND tk.any_counted END AS in_email_totals,
               NULL::BOOLEAN AS dropped_by_reload_window, {_data(p, 's')}
        FROM (SELECT *, row_number() OVER (PARTITION BY {k} ORDER BY {order}) AS rn,
                     count(*) OVER (PARTITION BY {k}) AS kc FROM {cur}_raw) s
        LEFT JOIN (SELECT {k} AS k, bool_or(counted) AS any_counted FROM {t} GROUP BY 1) tk ON tk.k = s.{k}
        WHERE s.kc > 1""",
             f"""
        SELECT 'same_action' AS kind, {_gid(p, 'n')} AS group_id,
               CASE WHEN n.same_action THEN 'identical to another row' ELSE 'kept' END AS copy, n.same_action AS extra,
               n.counted AS in_email_totals, n.reload_window AS dropped_by_reload_window, {_data(p, 'n')}
        FROM {t} n WHERE n.in_same_group"""]
    if partners:
        parts.append(f"""
        SELECT DISTINCT 'rekeyed' AS kind, {_gid(p, 'q')} AS group_id, 'previous release' AS copy,
               false AS extra, NULL::BOOLEAN AS in_email_totals, NULL::BOOLEAN AS dropped_by_reload_window,
               {_data(p, 'q')}
        FROM {prev} q SEMI JOIN (SELECT * FROM {t} WHERE cross_release AND NOT second_copy) n ON {_same(p, 'q', 'n')}""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE {out} AS
        SELECT '{p}' AS product, * FROM ({' UNION ALL BY NAME '.join(parts)})""")
    return out


def summary(con: duckdb.DuckDBPyConnection, table: str) -> dict:
    """kind -> rows identical to another row (the extra copies), their net and absolute dollars, groups, and how
    many of those rows the email counted."""
    rows = con.execute(f"""SELECT kind, count(*) FILTER (WHERE extra), coalesce(sum(federal_action_obligation)
            FILTER (WHERE extra), 0), coalesce(sum(abs(federal_action_obligation)) FILTER (WHERE extra), 0),
            count(DISTINCT group_id), count(*) FILTER (WHERE extra AND in_email_totals),
            coalesce(sum(federal_action_obligation) FILTER (WHERE extra AND in_email_totals), 0)
        FROM {table} GROUP BY 1""").fetchall()
    got = {r[0]: {"n": int(r[1]), "net": float(r[2]), "gross": float(r[3]), "groups": int(r[4]),
                  "n_counted": int(r[5]), "net_counted": float(r[6])} for r in rows}
    zero = {"n": 0, "net": 0.0, "gross": 0.0, "groups": 0, "n_counted": 0, "net_counted": 0.0}
    return {kind: got.get(kind, dict(zero)) for kind in KINDS}


def alarm(by_product: dict[str, dict]) -> tuple[int, float]:
    """(rows, absolute dollars) the alarm compares with ALARM_ROWS and ALARM_DOLLARS. by_product: product ->
    summary()."""
    rows = sum(s[k]["n"] for p, s in by_product.items() for k in ("second_copy", "same_key"))
    rows += by_product.get("contracts", {}).get("same_action", {}).get("n", 0)
    gross = sum(s[k]["gross"] for s in by_product.values() for k in DUPLICATE_KINDS)
    return rows, gross


def is_alarm(rows: int, gross: float) -> bool:
    return rows >= ALARM_ROWS or gross >= ALARM_DOLLARS


# ── the report ───────────────────────────────────────────────────────────

def collect(con: duckdb.DuckDBPyConnection, plan: dict) -> str:
    """Temp table dups_report over every scope: the email's years (facts.changes already built dups_cur_<p>) and
    each extra year. Returns its name."""
    from . import facts   # facts imports this module
    tables = []
    for p in ("contracts", "assistance"):
        tables.append(f"dups_cur_{p}")
        for xp, fy in plan.get("extra", []):
            if xp == p:
                t = facts._new(con, p, f"xcur_{p}{fy}", f"xprev_{p}{fy}", f"x{fy}")
                tables.append(build(con, p, t, f"xcur_{p}{fy}", f"xprev_{p}{fy}", f"dups_x{fy}_{p}"))
    con.execute("CREATE OR REPLACE TEMP TABLE dups_report AS "
                + " UNION ALL BY NAME ".join(f"SELECT * FROM {t}" for t in tables))
    return "dups_report"


def _money(x: float) -> str:
    return ("-" if x < 0 else "") + f"${abs(x):,.2f}"


def _files(plan: dict) -> list[str]:
    """One line per file compared: this release's file and the copy it was compared with."""
    from . import releases
    from .snapshot import archive_name
    out = []
    pairs = [(p, fy, ("cur", p, fy), ("prev", p, fy)) for p in releases.PRODUCTS for fy in plan["fys"]]
    pairs += [(p, fy, ("xcur", p, fy), ("xprev", p, fy)) for p, fy in plan.get("extra", [])]
    for p, fy, c, q in pairs:
        cc, qq = plan["copies"].get(c), plan["copies"].get(q)
        if not cc or not cc.commit:
            continue
        line = f"- {archive_name(cc)} ([copy]({releases.HF_URL}/blob/{cc.commit}/{releases.path(p, fy)}), {cc.rows:,} rows)"
        if qq and qq.commit:
            line += (f", compared with {archive_name(qq)} ([copy]({releases.HF_URL}/blob/{qq.commit}/"
                     f"{releases.path(p, fy)}), {qq.rows:,} rows)")
        elif qq:
            line += f", compared with no earlier file (FY{fy} had not started at {qq.datestamp})"
        out.append(line)
    return out


def markdown(con: duckdb.DuckDBPyConnection, plan: dict, table: str, top: int = 25) -> tuple[str, dict, bool]:
    """The summary page; also returns {product: summary} and whether the alarm is raised."""
    from . import releases
    ds = plan["datestamp"]
    by_product = {}
    for p in releases.PRODUCTS:
        con.execute(f"CREATE OR REPLACE TEMP VIEW _dp AS SELECT * FROM {table} WHERE product = '{p}'")
        by_product[p] = summary(con, "_dp")
    rows, gross = alarm(by_product)
    raised = is_alarm(rows, gross)
    d = releases.ds_date(ds)
    out = [f"# Rows identical to another row in USAspending's award data archive dated {d:%B} {d.day}, {d.year}", ""]
    if raised:
        out += [f"**Large batch:** {rows:,} rows identical to another row (second copies, repeated keys and contract "
                f"rows repeating another new row), {_money(gross)} in absolute amounts. The threshold is "
                f"{ALARM_ROWS:,} rows or {_money(ALARM_DOLLARS)}.", ""]
    out += ["Files checked (all-agency Full files from files.usaspending.gov/award_data_archive, as copied to "
            "huggingface.co/datasets/abigailhaddad/usaspending-bulk-awards):", ""] + _files(plan) + [""]
    if plan.get("extra_problems"):
        out += ["Not checked: " + "; ".join(plan["extra_problems"]) + ".", ""]
    out += ["Two rows are \"identical\" here when they have the same award (USAspending award unique key), "
            "modification number, action date and federal action obligation (to the cent), or the same transaction "
            "unique key. Other columns may differ.", "",
            "## Summary", "",
            "| Kind | Product | Groups | Rows identical to another row | Their obligations (net) | Of those, counted "
            "as new by the email |",
            "|---|---|---:|---:|---:|---:|"]
    for kind in DUPLICATE_KINDS:
        for p in releases.PRODUCTS:
            s = by_product[p][kind]
            out.append(f"| {LABEL[kind]} | {p} | {s['groups']:,} | {s['n']:,} | {_money(s['net'])} | "
                       f"{s['n_counted']:,} |")
    out += ["", "Rows identical to another row: the copies after the first in each group (for second copies, the "
            "row with the new key; for rows repeating another new row, every row but the lowest key). The CSV lists "
            "every copy, including the first.", ""]
    rk = [(p, by_product[p]["rekeyed"]) for p in releases.PRODUCTS if by_product[p]["rekeyed"]["n"]]
    if rk:
        out += ["Also listed in the CSV, but not duplicates: " + " and ".join(
            f"{s['n']:,} {p} rows ({_money(s['net'])})" for p, s in rk) + " with a new transaction key that are "
            "identical to a row in the previous release, where no row in this release has the older key and the "
            "same values: one transaction under a new key (kind `rekeyed`).", ""]
    rl = con.execute(f"SELECT count(*), coalesce(sum(federal_action_obligation), 0) FROM {table} "
                     "WHERE extra AND kind = 'same_action' AND dropped_by_reload_window").fetchone()
    if rl[0]:
        out += [f"{rl[0]:,} of the rows repeating another new row ({_money(rl[1])}) are contract rows last "
                "modified inside a known reload window (USAspending's November 2026 reload, "
                "fedspendingtransparency/usaspending-api#4855), where both copies are new in this release.", ""]
    ag = con.execute(f"""SELECT kind, product, coalesce(awarding_agency_name, awarding_agency_code, '(none)'),
            count(*), sum(federal_action_obligation) FROM {table} WHERE extra AND kind <> 'rekeyed'
        GROUP BY ALL ORDER BY sum(abs(federal_action_obligation)) DESC, count(*) DESC LIMIT 30""").fetchall()
    if ag:
        out += ["## By awarding agency", "", "| Kind | Product | Agency | Rows | Obligations (net) |",
                "|---|---|---|---:|---:|"]
        out += [f"| {k} | {p} | {a} | {n:,} | {_money(v or 0)} |" for k, p, a, n, v in ag]
        out += [""]
    groups = con.execute(f"""SELECT kind, product, group_id, any_value(award_id), any_value(award_url),
            any_value(modification_number), any_value(action_date), max(abs(federal_action_obligation)) amt,
            any_value(federal_action_obligation), string_agg(transaction_key || ' (' || source_file || ')', '; '
                ORDER BY extra, transaction_key)
        FROM {table} WHERE kind <> 'rekeyed' GROUP BY 1, 2, 3 ORDER BY amt DESC, 1, 2, 3 LIMIT {top}""").fetchall()
    if groups:
        out += [f"## Largest groups (up to {top}; every group is in the CSV)", "",
                "| Kind | Product | Award | Modification | Action date | Amount | Copies (transaction key, file) |",
                "|---|---|---|---|---|---:|---|"]
        for k, p, _, aid, url, mod, adate, _, amt, keys in groups:
            award = f"[{aid}]({url})" if url else (aid or "")
            out.append(f"| {k} | {p} | {award} | {mod or ''} | {adate} | {_money(amt or 0)} | {keys} |")
        out += [""]
    out += ["## The full list", "",
            f"[{ds}.csv]({ds}.csv): one line per copy. Columns: " + ", ".join(CSV_COLUMNS) + ". `copy` says which "
            "copy it is; `in_email_totals` whether the USAspending awards email counted it as new (blank for rows "
            "that were not new); `dropped_by_reload_window` marks contract rows the dataset's serve layer drops "
            "(the November 2026 reload rule).", "",
            "## What the email did with them", "",
            "The monthly email (Federal Data Stories, USAspending awards) leaves second copies, re-keyed rows and "
            "extra copies of a repeated key out of its totals. It counts rows that repeat another new row, since "
            "FPDS and USAspending's API list many of them as separate transactions, and says how many there are.",
            ""]
    return "\n".join(out), by_product, raised


def write(con: duckdb.DuckDBPyConnection, plan: dict, root: Path, out_dir: Path) -> dict:
    """Write reports/duplicates/<ds>.md and .csv under root, and out_dir/duplicates_alarm.md when the alarm is
    raised. Returns what run.py logs."""
    ds = plan["datestamp"]
    table = collect(con, plan)
    md, by_product, raised = markdown(con, plan, table)
    md_path, csv_path = root / report_path(ds), root / report_path(ds, "csv")
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(md, encoding="utf-8")
    cols = ", ".join(f"'{ds}' AS release" if c == "release" else c for c in CSV_COLUMNS)
    con.execute(f"""COPY (SELECT {cols} FROM {table}
                          ORDER BY product, kind, group_id, extra, transaction_key, source_file)
                    TO '{csv_path}' (HEADER, DELIMITER ',')""")
    rows, gross = alarm(by_product)
    alarm_path = out_dir / "duplicates_alarm.md"
    if raised:
        out_dir.mkdir(parents=True, exist_ok=True)
        d = dt.date(int(ds[:4]), int(ds[4:6]), int(ds[6:]))
        title = f"USAspending archive {d:%B} {d.day}, {d.year}: {rows:,} rows identical to another row"
        alarm_path.write_text(f"{title}\n\n{rows:,} rows identical to another row, {_money(gross)} in absolute "
                              f"amounts (threshold {ALARM_ROWS:,} rows or {_money(ALARM_DOLLARS)}).\n\n"
                              f"Report: {report_url(ds)}\n\n" + md.split("## By awarding agency")[0], encoding="utf-8")
    elif alarm_path.exists():
        alarm_path.unlink()
    return {"report": str(md_path), "csv": str(csv_path), "alarm": raised, "alarm_rows": rows, "alarm_dollars": gross,
            "by_product": by_product}
