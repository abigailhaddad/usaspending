"""Start the speed test as a Hugging Face Job and print its log."""
import os
import sys
import time
from pathlib import Path

from huggingface_hub import HfApi

api = HfApi(token=os.environ['HF_TOKEN'])
job = api.run_job(
    image='python:3.12',
    command=['python', '-c', Path(__file__).with_name('speedtest.py').read_text()],
    env={'DUMP_URL': os.environ['DUMP_URL'], 'MINUTES': os.environ['MINUTES']},
    flavor='cpu-basic',
    timeout='30m',
)
print('job', job.url, flush=True)
while (stage := str(api.inspect_job(job_id=job.id).status.stage)) in ('SCHEDULING', 'RUNNING'):
    time.sleep(30)
for line in api.fetch_job_logs(job_id=job.id):
    print(line)
print('finished:', stage)
sys.exit(0 if stage == 'COMPLETED' else 1)
