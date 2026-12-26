"""Print a Hugging Face Job's stage and log."""
import os

from huggingface_hub import HfApi

api = HfApi(token=os.environ['HF_TOKEN'])
job_id = os.environ['JOB_ID']
print('stage:', api.inspect_job(job_id=job_id).status.stage)
for line in api.fetch_job_logs(job_id=job_id, tail=200):
    print(line)
