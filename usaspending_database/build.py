"""Read USAspending's Postgres dump without a database server and write it to Hugging Face as Parquet.

One public dataset with the named tables, personal and DUNS columns dropped. Other tables are not copied.
Account, session and request-log tables are only counted.
A table already uploaded for the same dump is skipped, so a failed run can be started again.

Nothing printed here may contain a data value: the logs are public.
"""
import decimal
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

import raw_copy

MAIN = 'abigailhaddad/usaspending-database'
MAIN_TABLES = """
rpt.award_search rpt.transaction_search_fpds rpt.transaction_search_fabs rpt.subaward_search rpt.recipient_lookup
rpt.recipient_profile rpt.parent_award rpt.summary_state_view rpt.covid_faba_spending
public.agency public.appropriation_account_balances public.award_category public.budget_authority
public.bureau_title_lookup public.cgac public.disaster_emergency_fund_code public.federal_account
public.financial_accounts_by_awards public.financial_accounts_by_program_activity_object_class public.frec
public.frec_map public.gtas_sf133_balances public.historical_appropriation_account_balances public.naics
public.object_class public.office public.overall_totals public.psc public.ref_city_county_state_code
public.ref_country_code public.ref_population_cong_district public.ref_population_county
public.ref_program_activity public.references_cfda public.references_definition
public.reporting_agency_missing_tas public.reporting_agency_overview public.reporting_agency_tas
public.state_data public.submission_attributes public.subtier_agency public.toptier_agency
public.treasury_appropriation_account
""".split()
PRIVATE_COUNT_ONLY = re.compile(r'auth_user|session|apirequestlog|admin_log|download_job$')
# Dropped: DUNS numbers, executive names and pay, street and foreign addresses, ZIP+4, phone, fax, email
DROP = re.compile(r'duns|high_comp|officer_\d_|compensation_q|address_line|_street|zip4|zip_4|zip_last4|phone|fax|'
                  r'e_?mail|foreign_descr|foreign_posta|recipient_unique_id$|recipient_uniqu$|parent_unique_ide$')
DROP_EXACT = {('public.submission_attributes', 'history'),
              # nine-digit ZIPs despite the names
              ('rpt.subaward_search', 'legal_entity_zip'), ('rpt.subaward_search', 'sub_legal_entity_zip'),
              ('rpt.subaward_search', 'place_of_performance_zip'), ('rpt.subaward_search', 'sub_place_of_performance_zip')}

ESCAPE = re.compile(r'\\([0-7]{1,3}|x[0-9A-Fa-f]{1,2}|.)', re.S)
NAMED = {'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t', 'v': '\v'}
BATCH_CHARS = 100_000_000
PART_BYTES = 1_000_000_000
MIN_MB_PER_SECOND = 8  # slower than this and the machine costs more than the run is allowed to

CARD = """---
license: other
pretty_name: USAspending database tables
---
Tables from USAspending.gov's monthly Postgres database dump, as Parquet, one folder per table.
`_done/<table>.json` gives the dump file, row count and money totals for each table. A table with no such file
is not loaded yet.

`download/` holds account files (A, B and C) and subawards from the site's download API, not from the dump:
one file per table and fiscal year, all columns as text. `_done/download/` gives the row count for each year
loaded. ZIP and postal code columns are left out there too.

Left out: DUNS numbers, executive names and pay, street addresses, ZIP+4, phone, fax and email columns, and the
site's own account and log tables. Business names and addresses dated before April 4, 2022 may come from
Dun & Bradstreet; see https://fpds.gov/help/DnB.htm before reusing them in bulk.
"""


class BadColumn(Exception):
    pass


def unescape(field):
    if field == r'\N':
        return None
    if '\\' not in field:
        return field

    def one(match):
        s = match.group(1)
        if s[0] in '01234567':
            return chr(int(s, 8))
        if s[0] == 'x' and len(s) > 1:
            return chr(int(s[1:], 16))
        return NAMED.get(s, s)
    return ESCAPE.sub(one, field)


def arrow_type(sql):
    if sql in ('integer', 'bigint', 'smallint'):
        return pa.int64()
    if sql == 'boolean':
        return pa.bool_()
    if sql == 'date':
        return pa.date32()
    if sql == 'timestamp with time zone':
        return pa.timestamp('us', tz='UTC')
    if sql == 'timestamp without time zone':
        return pa.timestamp('us')
    match = re.fullmatch(r'numeric\((\d+),(\d+)\)', sql)
    if match:
        return pa.decimal128(int(match[1]), int(match[2]))
    if sql == 'numeric':
        return pa.decimal128(38, 10)
    return pa.string()


def schema_of(dump_dir):
    """{table: {column: sql type}} from the dump's own CREATE TABLE statements."""
    sql = subprocess.run(['pg_restore', '--schema-only', '-f', '-', dump_dir], capture_output=True, text=True,
                         check=True).stdout
    tables = {}
    for match in re.finditer(r'^CREATE (?:UNLOGGED )?TABLE (\S+) \((.*?)^\)', sql, re.S | re.M):
        columns = {}
        for line in match[2].split('\n'):
            line = line.strip().rstrip(',')
            if line and not line.startswith(('CONSTRAINT', 'CHECK')):
                name, rest = line.split(' ', 1)
                columns[name.strip('"')] = re.sub(r' (NOT NULL|DEFAULT .*|COLLATE .*|GENERATED .*)', '', rest)
        tables[match[1].replace('"', '')] = columns
    return tables


def copy_lines(dump_dir, table):
    schema, name = table.split('.')
    proc = subprocess.Popen(['pg_restore', '-a', '-n', schema, '-t', name, '-f', '-', dump_dir],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return proc, io.TextIOWrapper(proc.stdout, encoding='utf-8', newline='\n')


def convert(dump_dir, table, columns, out_dir, drop, as_text=(), partial=False):
    """Write one table to out_dir/part-NNNNN.parquet; return rows and the money totals, checked against the files."""
    proc, text = copy_lines(dump_dir, table)
    for line in text:
        if line.startswith('COPY '):
            header = [c.strip().strip('"') for c in line[line.index('(') + 1:line.rindex(')')].split(',')]
            break
    else:
        raise RuntimeError(f'{table}: no COPY statement')
    keep = [(i, c) for i, c in enumerate(header)
            if columns[c] != 'tsvector' and not (drop and (DROP.search(c) or (table, c) in DROP_EXACT))]
    types = {c: pa.string() if c in as_text else arrow_type(columns[c]) for _, c in keep}
    out_schema = pa.schema(list(types.items()))
    money = [c for _, c in keep if pa.types.is_decimal(types[c])]
    totals = {c: decimal.Decimal(0) for c in money}
    context = decimal.Context(prec=60)
    out_dir.mkdir(parents=True, exist_ok=True)
    buffers = [[] for _ in keep]
    rows = chars = part = 0
    ended = False
    writer = None

    def flush():
        nonlocal writer, part, chars
        arrays = []
        for (_, column), values in zip(keep, buffers):
            strings = pa.array(values, pa.string())
            kind = types[column]
            try:
                if kind == pa.string():
                    arrays.append(strings)
                elif kind == pa.bool_():
                    if set(values) - {'t', 'f', None}:
                        raise ValueError
                    arrays.append(pc.equal(strings, 't'))
                else:
                    arrays.append(strings.cast(kind))
            except (pa.ArrowException, ValueError):
                raise BadColumn(column) from None
            if column in totals:
                for value in values:
                    if value is not None:
                        totals[column] = context.add(totals[column], decimal.Decimal(value))
            values.clear()
        if writer is None:
            writer = pq.ParquetWriter(out_dir / f'part-{part:05d}.parquet', out_schema, compression='zstd')
        writer.write_table(pa.Table.from_arrays(arrays, schema=out_schema))
        chars = 0
        if (out_dir / f'part-{part:05d}.parquet').stat().st_size > PART_BYTES:
            writer.close()
            writer, part = None, part + 1

    for line in text:
        if line == '\\.\n':
            ended = True
            break
        if not line.endswith('\n') and partial:
            break
        fields = line[:-1].split('\t')
        if len(fields) != len(header):
            if partial:
                break
            raise RuntimeError(f'{table}: row {rows + 1} has {len(fields)} fields, expected {len(header)}')
        for buffer, (i, _) in zip(buffers, keep):
            buffer.append(unescape(fields[i]))
        rows += 1
        chars += len(line)
        if chars >= BATCH_CHARS:
            flush()
    if chars or (writer is None and part == 0):
        flush()
    if writer:
        writer.close()
    text.read()
    if (proc.wait() or not ended) and not partial:
        raise RuntimeError(f'{table}: pg_restore failed or the table was cut off')

    files = str(out_dir / '*.parquet')
    sums = ''.join(f', sum("{c}"::decimal(38,{types[c].scale}))' for c in money)
    found = duckdb.sql(f"select count(*){sums} from read_parquet('{files}')").fetchall()[0]
    assert found[0] == rows, f'{table}: {found[0]} rows written, {rows} read'
    for column, value in zip(money, found[1:]):
        assert decimal.Decimal(value or 0) == totals[column], f'{table}: total of {column} differs'
    return {'rows': rows, 'columns': len(keep), 'totals': {c: str(v) for c, v in totals.items()},
            'kept_as_text': sorted(as_text)}


def one_table(archive, members, work, table, columns, drop):
    """Unpack one table's file, convert it, and delete the unpacked file."""
    dump_dir = work / 'in' / table
    dump_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for member in members:
            with z.open(member) as source, open(dump_dir / Path(member).name, 'wb') as target:
                shutil.copyfileobj(source, target, 16 * 1024 * 1024)
    out = work / 'out' / table
    as_text = set()
    while True:
        try:
            result = convert(str(dump_dir), table, columns, out, drop, as_text)
            break
        except BadColumn as error:  # a value the type can't hold: keep that column as text and start over
            as_text.add(str(error))
            shutil.rmtree(out)
    shutil.rmtree(dump_dir)
    return result


def data_members(dump_dir, names):
    """{table: zip member name of its data file}"""
    listing = subprocess.run(['pg_restore', '-l', dump_dir], capture_output=True, text=True, check=True).stdout
    by_base = {Path(n).name: n for n in names}
    found = {}
    for match in re.finditer(r'^(\d+); \d+ \d+ TABLE DATA (\S+) (\S+)', listing, re.M):
        found[f'{match[2]}.{match[3]}'] = by_base[f'{match[1]}.dat.gz']
    return found


def download(url, target):
    try:
        response = urllib.request.urlopen(url, timeout=300)
    except urllib.error.HTTPError as error:
        sys.exit(f'{url} answered {error.code}; stopping')
    size, done, start, last = int(response.headers['Content-Length']), 0, time.time(), 0
    with open(target, 'wb') as f:
        while chunk := response.read(16 * 1024 * 1024):
            f.write(chunk)
            done += len(chunk)
            if time.time() - start > 600 and done / (time.time() - start) < MIN_MB_PER_SECOND * 1e6:
                sys.exit(f'download is at {done / (time.time() - start) / 1e6:.2f} MB/s, under {MIN_MB_PER_SECOND}; stopping')
            if time.time() - last > 300:
                last = time.time()
                print(f'downloaded {done / 1e9:.1f} of {size / 1e9:.1f} GB, {done / (last - start + 1) / 1e6:.1f} MB/s', flush=True)
    if done != size:
        sys.exit(f'download cut off at {done} of {size} bytes; stopping')


def main():
    from huggingface_hub import HfApi, hf_hub_download
    from huggingface_hub.errors import HfHubHTTPError
    url = os.environ['DUMP_URL']
    dump = url.rsplit('/', 1)[1]
    api = HfApi()
    api.create_repo(MAIN, repo_type='dataset', private=False, exist_ok=True)
    api.update_repo_settings(MAIN, repo_type='dataset', private=False)
    api.upload_file(repo_id=MAIN, repo_type='dataset', path_in_repo='README.md', path_or_fileobj=CARD.encode())
    if os.environ.get('CHECK_ONLY') == 'true':
        print('public dataset is ready')
        return
    existing = set(api.list_repo_files(MAIN, repo_type='dataset'))

    work = Path('/tmp/work')
    work.mkdir(parents=True, exist_ok=True)
    archive = work / dump
    from_copy = os.environ.get('FROM_COPY') == 'true'
    if from_copy:
        raw_copy.assemble(dump, archive)
    else:
        download(url, archive)

    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        toc_dir = work / 'toc'
        toc_dir.mkdir()
        toc = next(n for n in names if Path(n).name == 'toc.dat')
        (toc_dir / 'toc.dat').write_bytes(z.read(toc))
        schema = schema_of(str(toc_dir))
        members = data_members(str(toc_dir), names)

        for table in sorted(members):  # account and log tables: rows counted, nothing stored or shown
            if PRIVATE_COUNT_ONLY.search(table):
                (toc_dir / Path(members[table]).name).write_bytes(z.read(members[table]))
                proc, text = copy_lines(str(toc_dir), table)
                inside = rows = 0
                for line in text:
                    if inside and line.startswith('\\.'):
                        break
                    rows += inside
                    inside = inside or line.startswith('COPY ')
                proc.kill()
                print(f'check {table}: {rows} rows', flush=True)

    jobs, missing = [], []
    for table in MAIN_TABLES:
        if table not in members or table not in schema:
            missing.append(table)
            continue
        marker = f'_done/{table}.json'
        if marker in existing:
            done = json.loads(Path(hf_hub_download(MAIN, marker, repo_type='dataset')).read_text())
            if done['dump'] == dump:
                print(f'{table}: already uploaded', flush=True)
                continue
        jobs.append(table)
    print('not in this dump:', missing, flush=True)
    print('not named anywhere, so not copied:',
          sorted(set(members) - set(MAIN_TABLES)), flush=True)
    jobs.sort(key=lambda t: -zipfile.ZipFile(archive).getinfo(members[t]).file_size)

    failed = []
    with ProcessPoolExecutor(max_workers=12) as pool:
        running = {pool.submit(one_table, archive, [toc, members[t]], work, t, schema[t], True): t for t in jobs}
        for future in as_completed(running):
            table = running[future]
            try:
                result = future.result()
                out = work / 'out' / table
                api.upload_folder(repo_id=MAIN, repo_type='dataset', folder_path=out, path_in_repo=table,
                                  delete_patterns='*.parquet', commit_message=f'{table} from {dump}')
                api.upload_file(repo_id=MAIN, repo_type='dataset', path_in_repo=f'_done/{table}.json',
                                path_or_fileobj=json.dumps({'dump': dump, **result}, indent=1).encode())
                shutil.rmtree(out)
                print(f'{table}: {result["rows"]:,} rows uploaded, checked', flush=True)
            except HfHubHTTPError as error:
                if error.response is not None and error.response.status_code in (403, 429):
                    pool.shutdown(wait=False, cancel_futures=True)
                    sys.exit(f'{table}: Hugging Face answered {error.response.status_code}; stopping')
                failed.append(table)
                print(f'{table}: FAILED {type(error).__name__}', flush=True)
            except Exception as error:  # keep going, so one bad table doesn't waste the run
                failed.append(table)
                message = str(error) if isinstance(error, (RuntimeError, AssertionError)) else ''
                print(f'{table}: FAILED {type(error).__name__} {message}', flush=True)
    if failed or missing:
        sys.exit(f'failed: {failed}, not in this dump: {missing}')
    api.super_squash_history(MAIN, repo_type='dataset')  # no old versions kept
    print('all tables done')
    if from_copy:
        raw_copy.delete_copy(api, dump)


if __name__ == '__main__':
    main()
