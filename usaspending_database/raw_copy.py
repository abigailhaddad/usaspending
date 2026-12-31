"""Copy the dump zip, in parts, to a private Hugging Face dataset, for a download too slow to do on the build machine.

A dropped connection means starting again from the first byte: the file host takes no range requests.
The dump holds personal data, so the copy stays private and is deleted once every table is loaded.

Nothing printed here may contain a data value: the logs are public.
"""
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from huggingface_hub import HfApi, hf_hub_download

EXTRA = 'abigailhaddad/usaspending-database-extra'
PART_BYTES = 2_000_000_000
READ_BYTES = 8 * 1024 * 1024


def part_name(dump, number):
    return f'raw/{dump}/part-{number:04d}'


def manifest_name(dump):
    return f'raw/{dump}/manifest.json'


def require_private(api):
    if not api.repo_info(EXTRA, repo_type='dataset').private:
        sys.exit(f'{EXTRA} is not private; stopping before copying anything')


def open_dump(url):
    try:
        return urllib.request.urlopen(url, timeout=600)
    except urllib.error.HTTPError as error:
        sys.exit(f'{url} answered {error.code}; stopping')


def write_part(response, path):
    written = 0
    with open(path, 'wb') as f:
        while written < PART_BYTES and (chunk := response.read(min(READ_BYTES, PART_BYTES - written))):
            f.write(chunk)
            written += len(chunk)
    return written


def upload_part(api, path, name):
    api.upload_file(repo_id=EXTRA, repo_type='dataset', path_or_fileobj=path, path_in_repo=name)
    path.unlink()


def copy_dump(api, url, work):
    dump = url.rsplit('/', 1)[1]
    response = open_dump(url)
    size, done, number, start = int(response.headers['Content-Length']), 0, 0, time.time()
    print(f'{dump}: {size / 1e9:.1f} GB', flush=True)
    with ThreadPoolExecutor(max_workers=1) as uploader:  # uploads in the background so reading does not pause
        uploading = None
        while done < size:
            path = work / f'part-{number:04d}'
            written = write_part(response, path)
            if not written:
                break
            if uploading:
                uploading.result()
            uploading = uploader.submit(upload_part, api, path, part_name(dump, number))
            done, number = done + written, number + 1
            speed = done / (time.time() - start)
            print(f'{done / 1e9:.1f} GB, {speed / 1e6:.2f} MB/s, {(size - done) / speed / 3600:.1f} hours left', flush=True)
        if uploading:
            uploading.result()
    if done != size:
        sys.exit(f'download cut off at {done} of {size} bytes; stopping')
    manifest = json.dumps({'url': url, 'size': size, 'parts': number}).encode()
    api.upload_file(repo_id=EXTRA, repo_type='dataset', path_or_fileobj=manifest, path_in_repo=manifest_name(dump))
    print('copy complete', flush=True)


def assemble(dump, target):
    """Rebuild the zip from its parts, deleting each part's local file once appended."""
    manifest = json.loads(Path(hf_hub_download(EXTRA, manifest_name(dump), repo_type='dataset')).read_text())
    with open(target, 'wb') as out:
        for number in range(manifest['parts']):
            part = Path(hf_hub_download(EXTRA, part_name(dump, number), repo_type='dataset',
                                        local_dir=target.parent / 'parts'))
            with open(part, 'rb') as f:
                shutil.copyfileobj(f, out, READ_BYTES)
            part.unlink()
    if target.stat().st_size != manifest['size']:
        sys.exit(f'the copy is {target.stat().st_size} bytes, not {manifest["size"]}; stopping')


def delete_copy(api, dump):
    api.delete_folder(path_in_repo=f'raw/{dump}', repo_id=EXTRA, repo_type='dataset')
    api.super_squash_history(EXTRA, repo_type='dataset')  # or the deleted parts stay in history
    print('raw copy deleted', flush=True)


def main():
    api = HfApi()
    require_private(api)
    work = Path('/tmp/work')
    work.mkdir(parents=True, exist_ok=True)
    copy_dump(api, os.environ['DUMP_URL'], work)


if __name__ == '__main__':
    main()
