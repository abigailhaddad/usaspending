"""Start speedtest.py or build.py as a Hugging Face Job.

Mode auto (the daily schedule) runs the speed test and, the first time it is fast enough, starts the full build.
It starts a full run only once, because the budget covers one. A failed build is restarted by hand with mode=build.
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

# script, machine, hard stop. The timeout caps the bill: cpu-basic $0.01/hour, cpu-xl $1/hour.
MODES = {'speedtest': ('speedtest.py', 'cpu-basic', '30m'),
         'check': ('build.py', 'cpu-basic', '15m'),
         'build': ('build.py', 'cpu-xl', '16h')}

MAIN = 'abigailhaddad/usaspending-database'
LIST_URL = 'https://api.usaspending.gov/api/v2/bulk_download/list_database_download_files/'
MIN_MB_PER_SECOND = 8  # the same floor build.py stops itself at
# seconds to follow a job's log. A full run outlasts a GitHub job, so watch its start only; mode=status reads it later.
WATCH_SECONDS = {'speedtest': 40 * 60, 'check': 40 * 60, 'build': 15 * 60}


def latest_dump_url():
    with urllib.request.urlopen(LIST_URL, timeout=60) as response:
        return json.load(response)['full_download_file']['url']


def full_run_started(api):
    return any(path.startswith('_started/') for path in api.list_repo_files(MAIN, repo_type='dataset'))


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
                           'CHECK_ONLY': str(mode == 'check').lower()},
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


def build_marker():
    return f"_started/{os.environ['DUMP_URL'].rsplit('/', 1)[1]}.txt"


def run_mode(api, mode):
    job = start_job(api, mode)
    if mode == 'build':
        api.upload_file(repo_id=MAIN, repo_type='dataset', path_in_repo=build_marker(),
                        path_or_fileobj=job.id.encode())
    stage, lines = watch_job(api, job, WATCH_SECONDS[mode])
    if stage in ('ERROR', 'CANCELED'):
        sys.exit(1)
    return stage, lines


def run_auto(api):
    if full_run_started(api):
        print('a full run was already started; nothing to do')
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
    if not os.environ['DUMP_URL']:
        os.environ['DUMP_URL'] = latest_dump_url()
    print('dump', os.environ['DUMP_URL'], flush=True)
    if mode == 'auto':
        run_auto(api)
    else:
        run_mode(api, mode)


if __name__ == '__main__':
    main()
