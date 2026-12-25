"""Bounded raw pin replay to validate ASCII eligibility before final use."""
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import time
from zipfile import ZipFile
from .registry import BASE, DAY, MAX_BYTES, project


def verify(root, part):
    if part not in range(1,32):
        raise ValueError('Only parts containing corporate assertions')
    stem = f'psc-snapshot-{DAY}_{part}of33'
    receipt = root / (stem+'.audit')
    if receipt.exists():
        return
    meta = json.loads((root/(stem+'.json')).read_bytes())
    data = (root/(stem+'.jsonl')).read_bytes()
    if sha256(data).hexdigest() != meta['sha256'] or shutil.disk_usage(root).free < 202 << 30:
        raise ValueError('Invalid projection or disk limit')
    url = BASE+stem+'.zip'
    if url != meta['url']:
        raise ValueError('Invalid source')
    raw = subprocess.check_output(['curl','-fsS','--max-filesize',str(MAX_BYTES),'--max-time','180',url])
    if sha256(raw).hexdigest() != meta['raw_sha256'] or len(raw) != meta['bytes']:
        raise ValueError('Archive changed')
    counts = Counter()
    audit = Counter()
    excluded = []
    with ZipFile(BytesIO(raw)) as archive, archive.open(stem+'.txt') as stream:
        rows = iter(map(json.loads, data.splitlines()))
        expected = next(rows, None)
        for i, line in enumerate(stream, 1):
            obj = json.loads(line)
            projection = project(obj, i, counts)
            if expected is None or i != expected[0]:
                if projection:
                    raise ValueError('Unexpected new observation')
                continue
            if projection != expected:
                excluded.append(i)
            else:
                reg = obj['data']['identification']
                value = reg['registration_number']
                audit['ascii'] += 1
                audit['trimmed'] += value != value.strip()
                audit['lowercase'] += value != value.upper()
                audit['authority_suffix'] += reg['place_registered'].strip().lower() != 'companies house'
                audit['ampersand'] += '&' in reg['country_registered']
            expected = next(rows,None)
    if expected or len(excluded) + audit['ascii'] != len(data.splitlines()):
        raise ValueError('Incomplete line replay')
    result = dict(raw_sha256=meta['raw_sha256'], sha256=meta['sha256'],
                  counts=audit, dispositions=counts, excluded=excluded)
    with receipt.open('x') as out:
        out.write(json.dumps(result,sort_keys=True)+'\n')
    print(part, audit, len(excluded), flush=True)
    time.sleep(1)


if __name__ == '__main__':
    import sys
    for index in range(int(sys.argv[2]),int(sys.argv[3])+1):
        verify(Path(sys.argv[1]),index)
