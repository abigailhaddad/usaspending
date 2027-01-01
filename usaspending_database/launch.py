"""Start speedtest.py, raw_copy.py or build.py as a Hugging Face Job.

Mode auto (the daily schedule) runs the speed test and, the first time it is fast enough, starts the full build.
It starts a full run only once, because the budget covers one. A failed build is restarted by hand with mode=build.
While the download is slow, mode=copy saves the dump to a private dataset first. Once that copy is complete, the next
auto run builds from it (mode=build_copy).
Mode pieces runs pieces.py: account files and subawards from the download API, without the dump.
With no url given, the dump is the newest full one that USAspending lists.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

from huggingface_hub import HfApi

import raw_copy

# script, machine, hard stop. The timeout caps the bill: cpu-basic $0.01/hour, cpu-xl $1/hour.
MODES = {'speedtest': ('speedtest.py', 'cpu-basic', '30m'),
         'check': ('build.py', 'cpu-basic', '15m'),
         'build': ('build.py', 'cpu-xl', '16h'),
         'copy': ('raw_copy.py', 'cpu-basic', '6d'),  # at most $1.44
         'build_copy': ('build.py', 'cpu-xl', '16h'),
         'pieces': ('pieces.py', 'cpu-basic', '6d')}  # at most $1.44

MAIN = 'abigailhaddad/usaspending-database'
LIST_URL = 'https://api.usaspending.gov/api/v2/bulk_download/list_database_download_files/'
MIN_MB_PER_SECOND = 8  # the same floor build.py stops itself at
# seconds to follow a job's log. A full run outlasts a GitHub job, so watch its start only; mode=status reads it later.
WATCH_SECONDS = {'speedtest': 40 * 60, 'check': 40 * 60, 'build': 15 * 60, 'copy': 10 * 60, 'build_copy': 15 * 60, 'pieces': 10 * 60}


def latest_dump_url():
    with urllib.request.urlopen(LIST_URL, timeout=60) as response:
        return json.load(response)['full_download_file']['url']


def started(api, kind):
    return any(path.startswith('_started/') and path.endswith(f'.{kind}.txt')
               for path in api.list_repo_files(MAIN, repo_type='dataset'))


def finished_copy(api):
    """The dump url of a complete private copy, or None."""
    for path in api.list_repo_files(raw_copy.EXTRA, repo_type='dataset'):
        if path.endswith('/manifest.json'):
            manifest = api.hf_hub_download(raw_copy.EXTRA, path, repo_type='dataset')
            with open(manifest) as f:
                return json.load(f)['url']
    return None


def start_job(api, mode):
    script, flavor, timeout = MODES[mode]
    sha = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
    repo = 'https://github.com/' + os.environ['GITHUB_REPOSITORY']
    setup = ('apt-get update -qq && apt-get install -qq -y git postgresql-client >/dev/null && '
             'pip install -q huggingface_hub==2.8.0 pyarrow duckdb && '
             f'git clone -q {repo} /tmp/code && git -C /tmp/code checkout -q {sha} && '
             f'python -u /tmp/code/usaspending_database/{script}')
    job = api.run_job(image='python:3.12', command=['bash', '-c', setup],
                      env={'DUMP_URL': os.environ['DUMP_URL'], 'MINUTES': '20',
                           'CHECK_ONLY': str(mode == 'check').lower(), 'FROM_COPY': str(mode == 'build_copy').lower()},
                      secrets={} if mode == 'speedtest' else {'HF_TOKEN': os.environ['HF_TOKEN']},
                      flavor=flavor, timeout=timeout)
    print('job id', job.id, job.url, flush=True)
    return job


def watch_job(api, job, seconds):
    deadline = time.time() + seconds
    while (stage := str(api.inspect_job(job_id=job.id).status.stage)) in ('SCHEDULING', 'RUNNING') and time.time() < deadline:
        time.sleep(30)
    lines = list(api.fetch_job_logs(job_id=job.id))
    for line in lines:
        print(line)
    print('stage:', stage)
    return stage, lines


def final_speed(lines):
    speeds = [float(match[1]) for line in lines if (match := re.search(r'([\d.]+) MB/s', line))]
    if not speeds:
        sys.exit('the speed test printed no speed')
    return speeds[-1]


def start_marker(mode):
    kind = 'copy' if mode == 'copy' else 'build'
    return f"_started/{os.environ['DUMP_URL'].rsplit('/', 1)[1]}.{kind}.txt"


def run_mode(api, mode):
    job = start_job(api, mode)
    if mode in ('build', 'copy', 'build_copy'):
        api.upload_file(repo_id=MAIN, repo_type='dataset', path_in_repo=start_marker(mode),
                        path_or_fileobj=job.id.encode())
    stage, lines = watch_job(api, job, WATCH_SECONDS[mode])
    if stage in ('ERROR', 'CANCELED'):
        sys.exit(1)
    return stage, lines


def run_auto(api):
    if started(api, 'build'):
        print('a full run was already started; nothing to do')
        return
    if url := finished_copy(api):
        os.environ['DUMP_URL'] = url
        run_mode(api, 'build_copy')
        return
    if os.environ['SPEEDTEST'] != 'true':
        print('no complete copy yet; the speed test runs once a day')
        return
    stage, lines = run_mode(api, 'speedtest')
    if stage != 'COMPLETED':
        sys.exit(f'the speed test did not finish: {stage}')
    speed = final_speed(lines)
    if speed < MIN_MB_PER_SECOND:
        print(f'{speed} MB/s is under {MIN_MB_PER_SECOND}; not starting the full run')
        return
    print(f'{speed} MB/s; starting the full run')
    run_mode(api, 'build')


def main():
    api = HfApi(token=os.environ['HF_TOKEN'])
    mode = os.environ['MODE']
    if mode == 'build_copy':
        os.environ['DUMP_URL'] = finished_copy(HfApi()) or sys.exit('there is no complete copy to build from')
    if not os.environ['DUMP_URL']:
        os.environ['DUMP_URL'] = latest_dump_url()
    print('dump', os.environ['DUMP_URL'], flush=True)
    if mode == 'auto':
        run_auto(api)
    else:
        run_mode(api, mode)


if __name__ == '__main__':
    main()
