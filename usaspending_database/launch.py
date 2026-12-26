"""Start speedtest.py or build.py as a Hugging Face Job."""
import os
import subprocess
import sys
import time

from huggingface_hub import HfApi

# script, machine, hard stop. The timeout caps the bill: cpu-basic $0.01/hour, cpu-xl $1/hour.
MODES = {'speedtest': ('speedtest.py', 'cpu-basic', '30m'),
         'check': ('build.py', 'cpu-basic', '15m'),
         'build': ('build.py', 'cpu-xl', '16h')}

mode = os.environ['MODE']
script, flavor, timeout = MODES[mode]
sha = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
repo = 'https://github.com/' + os.environ['GITHUB_REPOSITORY']
setup = ('apt-get update -qq && apt-get install -qq -y git postgresql-client >/dev/null && '
         'pip install -q huggingface_hub==2.8.0 pyarrow duckdb && '
         f'git clone -q {repo} /tmp/code && git -C /tmp/code checkout -q {sha} && '
         f'python -u /tmp/code/usaspending_database/{script}')

api = HfApi(token=os.environ['HF_TOKEN'])
job = api.run_job(image='python:3.12', command=['bash', '-c', setup],
                  env={'DUMP_URL': os.environ['DUMP_URL'], 'MINUTES': '20',
                       'CHECK_ONLY': str(mode == 'check').lower()},
                  secrets={} if mode == 'speedtest' else {'HF_TOKEN': os.environ['HF_TOKEN']},
                  flavor=flavor, timeout=timeout)
print('job id', job.id, job.url, flush=True)

# A full run outlasts a GitHub job, so watch the start only; database_status.yml reads it later.
deadline = time.time() + (15 * 60 if mode == 'build' else 40 * 60)
while (stage := str(api.inspect_job(job_id=job.id).status.stage)) in ('SCHEDULING', 'RUNNING') and time.time() < deadline:
    time.sleep(30)
for line in api.fetch_job_logs(job_id=job.id):
    print(line)
print('stage:', stage)
sys.exit(1 if stage in ('ERROR', 'CANCELED') else 0)
