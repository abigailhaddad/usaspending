"""What the Hugging Face mirror's contracts files say: which awards exist, which look like a mistyped number's real
one, and which were in an earlier copy but not in a later one.

The all-agency contracts files hold contracts, orders and the contract vehicles (IDVs) in one table, so one column of
each fiscal year answers for all of them. DuckDB reads only the columns named here.

Removals come from the dataset's own history, not the archive's Delta files: a Delta lists deletions for one cycle
only, the API lists only the newest one, and rows that vanish without a deletion record are not in it.
"""
from __future__ import annotations

import datetime as dt

import duckdb
from huggingface_hub import HfApi

from usaspending_digest import releases, snapshot

# A notice and the award it announces can differ by a few weeks.
TWIN_DAYS = 45


def connect(token: str | None) -> duckdb.DuckDBPyConnection:
    """DuckDB, sending the token (if there is one) to huggingface.co only. The dataset is public, so a token isn't
    required; it raises the rate limit."""
    con = snapshot.connect()
    if token:
        con.execute("CREATE SECRET hugging_face (TYPE http, SCOPE 'https://huggingface.co/', BEARER_TOKEN '"
                    + token.replace("'", "''") + "')")
    return con


def norm(column: str) -> str:
    return f"regexp_replace(upper({column}), '[^A-Z0-9]', '', 'g')"


def first_word(column: str) -> str:
    """The first word of a company name, without a leading THE."""
    return f"regexp_extract(replace(regexp_replace(upper({column}), '^THE ', ''), '.', ''), '^[A-Z0-9&-]+')"


def head() -> str:
    """The dataset's newest commit."""
    return HfApi().dataset_info(releases.HF_REPO).sha


def copies_at(commit: str, years: list[int]) -> dict[int, str]:
    """Fiscal year -> the content id of its contracts file as of one dataset commit (years it didn't have are left
    out). Two commits with the same id for a year hold the same file."""
    info = HfApi().get_paths_info(releases.HF_REPO, [releases.path("contracts", fy) for fy in years],
                                  repo_type="dataset", revision=commit)
    ids = {i.path: i.blob_id for i in info}
    return {fy: ids[releases.path("contracts", fy)] for fy in years if releases.path("contracts", fy) in ids}


def numbers_of(con: duckdb.DuckDBPyConnection, files: list[str], offices: set[str]) -> set[str]:
    """Every award number in these files that starts with one of these office codes."""
    con.execute("CREATE OR REPLACE TEMP TABLE offices AS SELECT unnest(?::VARCHAR[]) AS office", [sorted(offices)])
    out: set[str] = set()
    for f in files:
        out |= {n for n, in con.execute(
            f"SELECT DISTINCT n FROM (SELECT {norm('award_id_piid')} AS n FROM read_parquet('{f}')) "
            "WHERE left(n, 6) IN (SELECT office FROM offices)").fetchall()}
    return out


def twins(con: duckdb.DuckDBPyConnection, files: list[str], records: list[dict], named: set[str]) -> dict[str, str]:
    """number -> another award to the same company, signed close in date, that is probably the one meant: the same
    office and value, or a number at most two characters away and a value within a factor of two. An award with its own notice (`named`)
    is a different contract, not a twin."""
    con.execute("CREATE OR REPLACE TEMP TABLE misses (number VARCHAR, awardee VARCHAR, d DATE, amount DOUBLE)")
    con.executemany("INSERT INTO misses VALUES (?, ?, ?, ?)",
                    [[r["number"], r["awardee"], r["award_date"], r["amount"]] for r in records])
    con.execute("CREATE OR REPLACE TEMP TABLE named AS SELECT unnest(?::VARCHAR[]) AS number", [sorted(named)])
    out: dict[str, str] = {}
    for f in files:
        out |= dict(con.execute(f"""
            WITH m AS (SELECT *, {first_word('awardee')} AS word FROM misses),
                 a AS (SELECT {norm('award_id_piid')} AS n, {first_word('recipient_name')} AS word, action_date,
                              potential_total_value_of_award AS value FROM read_parquet('{f}')
                       WHERE modification_number = '0')
            SELECT m.number, min(a.n) FROM a JOIN m ON a.word = m.word AND a.word <> ''
             AND a.action_date BETWEEN m.d - {TWIN_DAYS} AND m.d + {TWIN_DAYS}
            WHERE a.n <> m.number AND a.n NOT IN (SELECT number FROM named)
              AND ((left(a.n, 6) = left(m.number, 6) AND a.value BETWEEN m.amount * 0.98 AND m.amount * 1.02)
                   OR (damerau_levenshtein(a.n, m.number) <= 2 AND a.value BETWEEN m.amount / 2 AND m.amount * 2))
            GROUP BY m.number""").fetchall())
    return out


def nearest(con: duckdb.DuckDBPyConnection, files: list[str], records: list[dict]) -> dict[str, str]:
    """number -> the closest different number held by the same company (first word of the name), if it is at most two
    characters away. Offices number in sequence, so a near number alone says little; it is there to be looked at."""
    con.execute("CREATE OR REPLACE TEMP TABLE left_over (number VARCHAR, awardee VARCHAR)")
    con.executemany("INSERT INTO left_over VALUES (?, ?)", [[r["number"], r["awardee"]] for r in records])
    best: dict[str, tuple[int, str]] = {}
    for f in files:
        for number, distance, near in con.execute(f"""
                WITH m AS (SELECT number, {first_word('awardee')} AS word FROM left_over),
                     a AS (SELECT DISTINCT {norm('award_id_piid')} AS n, {first_word('recipient_name')} AS word
                           FROM read_parquet('{f}')),
                     near AS (SELECT number, damerau_levenshtein(n, number) AS distance, n
                              FROM a JOIN m USING (word) WHERE word <> '' AND n <> number)
                SELECT number, distance, min(n) FROM near WHERE distance <= 2 GROUP BY ALL""").fetchall():
            best[number] = min(best.get(number, (3, "")), (distance, near))
    return {number: near for number, (_, near) in best.items()}


def removed(con: duckdb.DuckDBPyConnection, old: str, new: str, min_amount: float, source: str) -> dict[str, dict]:
    """number -> record, for each large award in one fiscal year's old copy with no row in its new copy. The award may
    still have rows in another year, or have come back under a changed key; the later lookups by number settle that."""
    rows = con.execute(f"""
        WITH was AS (SELECT contract_award_unique_key AS k, any_value(award_id_piid) AS piid,
                            any_value(recipient_name) AS awardee, any_value(awarding_office_name) AS office,
                            any_value(awarding_office_code) AS office_code,
                            any_value(awarding_sub_agency_name) AS sub_tier,
                            any_value(awarding_agency_code) AS agency_code, min(action_date) AS d,
                            max(greatest(potential_total_value_of_award, total_dollars_obligated)) AS amount
                     FROM read_parquet('{old}') GROUP BY k HAVING amount >= {min_amount})
        SELECT {norm('piid')}, awardee, office, office_code, sub_tier, agency_code, d, amount
        FROM was ANTI JOIN (SELECT contract_award_unique_key AS k FROM read_parquet('{new}')) USING (k)
        ORDER BY k""").fetchall()
    return {n: {"number": n, "candidates": [n], "kind": "removed", "awardee": awardee or "", "office": office or "",
                "office_code": office_code or "",
                "sub_tier": sub_tier or "", "agency_code": agency_code or "", "award_date": d.isoformat(), "amount": amount, "source": source,
                "note": "", "posted": "", "procurement": []}
            for n, awardee, office, office_code, sub_tier, agency_code, d, amount in rows}


def twin_years(records: list[dict], years: list[int]) -> list[int]:
    """The fiscal years a twin of any of these records could be in."""
    days = [dt.date.fromisoformat(r["award_date"]) + dt.timedelta(days=s) for r in records
            for s in (-TWIN_DAYS, TWIN_DAYS)]
    return sorted({releases.fy_of(d) for d in days} & set(years))
