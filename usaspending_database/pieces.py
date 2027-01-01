"""Load account files (A, B, C) and subawards from USAspending's download API, one fiscal year at a time.

Each year is requested, downloaded, converted to Parquet (all columns as text), checked against the row count
the site reports, and uploaded. A year with a marker in _done/download/ is skipped, so a rerun picks up where
the last one stopped. One request at a time.
"""
import csv
import datetime
import io
import json
import re
import shutil
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
from huggingface_hub import HfApi

from build import CARD, DROP, MAIN

API = 'https://api.usaspending.gov/api/v2/'
DROP_CSV = re.compile(r'highly_compensated|_zip|postal')  # on top of build.DROP
FIRST_YEAR = {'accounts': 2017, 'subawards': 2011}
POLL_SECONDS = 60
GIVE_UP_SECONDS = 12 * 3600


def call(path, body=None):
    request = urllib.request.Request(API + path, data=json.dumps(body).encode() if body else None,
                                     headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.load(response)


def latest_periods():
    """Latest published submission period of each fiscal year."""
    now = datetime.datetime.now(datetime.timezone.utc)
    latest = {}
    for row in call('references/submission_periods/')['available_periods']:
        revealed = datetime.datetime.fromisoformat(row['submission_reveal_date'].replace('Z', '+00:00'))
        if revealed <= now:
            year = row['submission_fiscal_year']
            latest[year] = max(latest.get(year, 0), row['submission_fiscal_month'])
    return latest


def account_request(year, period):
    types = ['account_balances', 'object_class_program_activity', 'award_financial']
    return 'download/accounts/', {'account_level': 'treasury_account',
                                  'filters': {'fy': str(year), 'period': str(period), 'submission_types': types}}


def subaward_request(year):
    return 'bulk_download/awards/', {'filters': {
        'sub_award_types': ['procurement', 'grant'], 'date_type': 'action_date',
        'date_range': {'start_date': f'{year - 1}-10-01', 'end_date': f'{year}-09-30'},
        'agencies': [{'type': 'awarding', 'tier': 'toptier', 'name': 'All'}]}}


def generate(path, body):
    """Ask the site to build the file and wait for it."""
    name = call(path, body)['file_name']
    print('requested', name, flush=True)
    deadline = time.time() + GIVE_UP_SECONDS
    while time.time() < deadline:
        time.sleep(POLL_SECONDS)
        status = call('download/status?file_name=' + name)
        if status['status'] == 'finished':
            return status
        if status['status'] == 'failed':
            raise RuntimeError(f'{name}: the site reports failure: {status.get("message")}')
    raise RuntimeError(f'{name}: not ready after {GIVE_UP_SECONDS / 3600:.0f} hours')


def download(url, target):
    with urllib.request.urlopen(url, timeout=600) as response, open(target, 'wb') as out:
        expected = int(response.headers['Content-Length'])
        shutil.copyfileobj(response, out, 1 << 20)
    if target.stat().st_size != expected:
        raise RuntimeError(f'download cut off at {target.stat().st_size} of {expected} bytes')


def table_name(member):
    """File name without the year span, timestamp and part number."""
    stem = re.sub(r'FY\d{4}P\d\d(-P\d\d)?_|All_TAS_|_?\d{4}-\d\d-\d\d_H\d\dM\d\dS\d+', '', Path(member).stem)
    return re.sub(r'_\d+$', '', stem)


def convert(archive, member, target):
    """Write one CSV from the zip as Parquet. Returns rows written and columns left out."""
    with archive.open(member) as source:
        header = next(csv.reader(io.TextIOWrapper(source, 'utf-8-sig')))
    keep = [c for c in header if not (DROP.search(c) or DROP_CSV.search(c))]
    schema = pa.schema([(c, pa.string()) for c in keep])
    rows = 0
    with archive.open(member) as source, pq.ParquetWriter(target, schema, compression='zstd') as writer:
        reader = pacsv.open_csv(
            source, read_options=pacsv.ReadOptions(block_size=64 << 20),
            parse_options=pacsv.ParseOptions(newlines_in_values=True),
            convert_options=pacsv.ConvertOptions(column_types=schema, include_columns=keep, strings_can_be_null=True))
        for batch in reader:
            writer.write_batch(batch)
            rows += batch.num_rows
    return rows, [c for c in header if c not in keep]


def convert_zip(zip_path, out, year, expected_rows):
    """Convert every CSV in the zip into out/<table>/fy<year>-NN.parquet and check the total."""
    parts, total, dropped = {}, 0, set()
    with zipfile.ZipFile(zip_path) as archive:
        for member in sorted(m for m in archive.namelist() if m.endswith('.csv')):
            table = table_name(member)
            parts[table] = parts.get(table, 0) + 1
            (out / table).mkdir(parents=True, exist_ok=True)
            rows, left_out = convert(archive, member, out / table / f'fy{year}-{parts[table]:02d}.parquet')
            total += rows
            dropped.update(left_out)
            print(member, f'{rows:,} rows', flush=True)
    if total != expected_rows:
        raise RuntimeError(f'{total} rows in the files, the site reported {expected_rows}')
    return {'rows': total, 'tables': sorted(parts), 'columns_left_out': sorted(dropped)}


def load(api, marker, path, body, year):
    status = generate(path, body)
    with tempfile.TemporaryDirectory() as folder:
        zip_path, out = Path(folder) / 'file.zip', Path(folder) / 'out'
        out.mkdir()
        download(status['file_url'], zip_path)
        result = convert_zip(zip_path, out, year, status['total_rows'])
        result['generated'] = status['file_name']
        if result['tables']:
            api.upload_folder(repo_id=MAIN, repo_type='dataset', folder_path=out, path_in_repo='download',
                              delete_patterns=[f'{t}/fy{year}-*.parquet' for t in result['tables']])
        api.upload_file(repo_id=MAIN, repo_type='dataset', path_in_repo=marker,
                        path_or_fileobj=json.dumps(result, indent=1).encode())
    print(marker, f'done, {result["rows"]:,} rows', flush=True)


def main():
    api = HfApi()
    api.upload_file(repo_id=MAIN, repo_type='dataset', path_in_repo='README.md', path_or_fileobj=CARD.encode())
    existing = set(api.list_repo_files(MAIN, repo_type='dataset'))
    periods = latest_periods()
    today = datetime.date.today()
    current_year = today.year + (today.month >= 10)  # subawards don't wait for account submissions
    # subawards first: small files, so they are usable soonest
    work = [(f'_done/download/subawards_fy{year}.json', *subaward_request(year), year)
            for year in range(current_year, FIRST_YEAR['subawards'] - 1, -1)]
    work += [(f'_done/download/accounts_fy{year}.json', *account_request(year, periods[year]), year)
             for year in range(max(periods), FIRST_YEAR['accounts'] - 1, -1)]
    for marker, path, body, year in work:
        if marker in existing:
            print(marker, 'already loaded', flush=True)
            continue
        load(api, marker, path, body, year)


if __name__ == '__main__':
    main()
