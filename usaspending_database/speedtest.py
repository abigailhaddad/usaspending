"""Read part of a database dump and print the speed. Saves nothing. One request, no retries."""
import os
import sys
import time
import urllib.error
import urllib.request

url = os.environ['DUMP_URL']
limit = float(os.environ['MINUTES']) * 60
try:
    response = urllib.request.urlopen(url, timeout=120)
except urllib.error.HTTPError as error:
    sys.exit(f'{url} answered {error.code}; stopping')

size = int(response.headers['Content-Length'])
print(f'{url}: {size / 1e9:.1f} GB', flush=True)
start = last = time.time()
done = 0
while chunk := response.read(8 * 1024 * 1024):
    done += len(chunk)
    now = time.time()
    if now - last >= 60 or now - start >= limit:
        speed = done / (now - start)
        print(f'{done / 1e9:.2f} GB, {speed / 1e6:.2f} MB/s, whole file in {size / speed / 3600:.1f} hours', flush=True)
        last = now
    if now - start >= limit:
        break
