"""Basic company status lookup. The monthly register is not a graph layer."""
import csv
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
from zipfile import ZipFile

from .registry import BASE, DAY, MAX_BYTES


def project(blob, output):
    counts = dict(rows=0, rejected=0)
    with ZipFile(BytesIO(blob)) as archive:
        if len(archive.infolist()) != 1 or archive.infolist()[0].file_size > 2 << 30:
            raise ValueError('Unexpected company archive')
        member = archive.namelist()[0]
        counts['member'] = member
        with TextIOWrapper(archive.open(member), encoding='utf-8-sig', newline='') as buf:
            reader = csv.reader(buf)
            fields = [s.strip() for s in next(reader)]
            indexes = [fields.index(k) for k in ('CompanyNumber', 'CompanyStatus',
                       'CompanyCategory', 'CountryOfOrigin', 'IncorporationDate')]
            for i, row in enumerate(reader, 2):
                if i > 1500002:
                    raise ValueError('Company row cap')
                if len(row) != len(fields):
                    counts['rejected'] += 1
                    continue
                key, status, category, country, inc = (row[j].strip() for j in indexes)
                if not row[indexes[0]].isascii() or not re.fullmatch('[A-Z0-9]{8}', key) or any(
                        len(s) > 128 or not s.isprintable() for s in (status, category, country)):
                    counts['rejected'] += 1
                    continue
                if not re.fullmatch('[0-9]{2}/[0-9]{2}/[0-9]{4}', inc):
                    inc = ''
                output.writerow([key, status, category, country, inc, i])
                counts['rows'] += 1
    if not counts['rows']:
        raise ValueError('Empty company archive')
    return counts


def fetch(root: Path, part: int):
    name = f'BasicCompanyData-{DAY}-part{part}_7.zip'
    if part not in range(1, 8) or f'href="{name}"' not in (root/'company-list.html').read_text():
        raise ValueError('Unlisted company partition')
    path = root / (name[:-4]+'.csv')
    manifest = path.with_suffix('.json')
    if manifest.exists():
        meta = json.loads(manifest.read_bytes())
        if meta['sha256'] != sha256(path.read_bytes()).hexdigest() or meta['url'] != BASE+name:
            raise ValueError('Company cache mismatch')
        return
    if shutil.disk_usage(root).free < 202 << 30:
        raise RuntimeError('Disk limit')
    blob = subprocess.check_output(['curl', '-fsS', '--max-time', '180', '--max-filesize',
                                    str(MAX_BYTES), BASE+name])
    partial = path.with_suffix('.partial')
    with partial.open('w',newline='') as out:
        counts = project(blob, csv.writer(out))
    meta = dict(url=BASE+name, bytes=len(blob), raw_sha256=sha256(blob).hexdigest(),
                sha256=sha256(partial.read_bytes()).hexdigest(), file=path.name, counts=counts,
                retrieved=datetime.now(timezone.utc).isoformat())
    partial.replace(path)
    tmp = manifest.with_suffix('.tmp')
    tmp.write_text(json.dumps(meta, sort_keys=True)+'\n')
    tmp.replace(manifest)
    print(part, counts, flush=True)
    time.sleep(1)


if __name__ == '__main__':
    import sys
    for index in range(1,8):
        fetch(Path(sys.argv[1]), index)
