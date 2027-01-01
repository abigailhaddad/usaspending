"""Read the dump zip front to back and log where each member sits. Saves no table data."""
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import zlib
from pathlib import Path

LIST_URL = 'https://api.usaspending.gov/api/v2/bulk_download/list_database_download_files/'
LOCAL_HEADER = b'PK\x03\x04'
CENTRAL_HEADER = b'PK\x01\x02'
CHUNK = 1 << 20


class Stream:
    def __init__(self, raw):
        self.raw = raw
        self.buffer = b''
        self.position = 0

    def read(self, count):
        while len(self.buffer) < count:
            chunk = self.raw.read(CHUNK)
            if not chunk:
                raise EOFError(f'download cut off after {self.position + len(self.buffer)} bytes')
            self.buffer += chunk
        out, self.buffer = self.buffer[:count], self.buffer[count:]
        self.position += count
        return out

    def push_back(self, data):
        self.buffer = data + self.buffer
        self.position -= len(data)


def zip64_size(extra):
    """Compressed size from the zip64 extra field of a local header."""
    while extra:
        tag, length = struct.unpack('<HH', extra[:4])
        if tag == 1:
            return struct.unpack('<QQ', extra[4:20])[1]
        extra = extra[4 + length:]
    raise ValueError('member is over 4 GB but has no zip64 field')


def skip_descriptor(stream):
    """Discard the data descriptor by moving to the next header."""
    seen = stream.read(12)
    while seen[-4:] not in (LOCAL_HEADER, CENTRAL_HEADER):
        if len(seen) > 40:
            raise ValueError('no header after data descriptor')
        seen += stream.read(1)
    stream.push_back(seen[-4:])


def read_member(stream, method, size, has_descriptor, sink):
    """Consume one member, writing its content to sink. Returns compressed bytes used."""
    start = stream.position
    if method == 8:
        inflater = zlib.decompressobj(-15)
        while not inflater.eof:
            if not stream.buffer:
                stream.push_back(stream.read(1))
            chunk = stream.read(len(stream.buffer))
            sink.write(inflater.decompress(chunk))
        stream.push_back(inflater.unused_data)
        used = stream.position - start
    elif method == 0 and not has_descriptor:
        left = size
        while left:
            chunk = stream.read(min(left, CHUNK))
            sink.write(chunk)
            left -= len(chunk)
        used = size
    else:
        raise ValueError(f'cannot stream method {method}, descriptor {has_descriptor}')
    if has_descriptor:
        skip_descriptor(stream)
    return used


def members(raw):
    """Yield (name, compressed bytes, end offset, content or None) for each zip member."""
    stream = Stream(raw)
    while stream.read(4) == LOCAL_HEADER:
        _, flags, method, _, _, _, size, _, name_length, extra_length = struct.unpack(
            '<HHHHHIIIHH', stream.read(26))
        name = stream.read(name_length).decode()
        extra = stream.read(extra_length)
        has_descriptor = bool(flags & 8)
        if size == 0xFFFFFFFF:
            size = zip64_size(extra)
        keep = Path(name).name == 'toc.dat'
        sink = io.BytesIO() if keep else open(os.devnull, 'wb')
        used = read_member(stream, method, size, has_descriptor, sink)
        yield name, used, stream.position, sink.getvalue() if keep else None


def table_names(toc):
    """Map data file name to table name, from the dump's table of contents."""
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / 'toc.dat').write_bytes(toc)
        listing = subprocess.run(['pg_restore', '-l', folder], capture_output=True, text=True, check=True).stdout
    names = {}
    for line in listing.splitlines():
        parts = line.split()
        if parts[3:5] == ['TABLE', 'DATA']:
            names[f'{parts[0].rstrip(";")}.dat.gz'] = f'{parts[5]}.{parts[6]}'
    return names


def main():
    time.sleep(int(os.environ.get('WAIT_SECONDS', '0')))
    url = json.load(urllib.request.urlopen(LIST_URL, timeout=120))['full_download_file']['url']
    print('reading', url, flush=True)
    names = {}
    start = time.time()
    with urllib.request.urlopen(url, timeout=600) as response:
        for name, used, end, content in members(response):
            if content is not None:
                names = table_names(content)
                for file_name, table in names.items():
                    print('in contents', file_name, table, flush=True)
            base = Path(name).name
            print(f'passed {base} {names.get(base, "")} {used / 1e6:.1f} MB; ends at {end / 1e9:.3f} GB '
                  f'after {(time.time() - start) / 3600:.2f} h', flush=True)
    print('reached the end of the file list', flush=True)


if __name__ == '__main__':
    sys.exit(main())
