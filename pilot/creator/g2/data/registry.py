"""Project corporate PSC evidence in memory, checkpoint one verified part at a time."""
from collections import Counter
from datetime import date, datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
from zipfile import ZipFile

DAY = '2026-12-25'
BASE = 'https://download.companieshouse.gov.uk/'
MAX_BYTES = 120 << 20
COUNTRIES = {'england', 'wales', 'england and wales', 'scotland',
             'northern ireland', 'united kingdom', 'uk', 'great britain'}
VOTES = {'voting-rights-50-to-75-percent', 'voting-rights-75-to-100-percent'}
SHARES = {'ownership-of-shares-' + band + '-percent'
          for band in ('25-to-50', '50-to-75', '75-to-100')}


def number(value):
    if isinstance(value, str) and value.isascii():
        key = value.strip().upper()
        if re.fullmatch(r'(?:[0-9]{8}|(?:SC|NI|OC|SO|NC)[0-9]{6})', key) and key != '00000000':
            return 'GB-COH:' + key


def project(obj, index, counts):
    """One exclusive role per row. Retain all qualifying bands for overlaps.

    Registry numbers are ASCII, case-insensitive, outer whitespace trimmed.
    No digit padding, transliteration, or prefix inference is permitted.
    """
    d = obj['data']
    if d.get('kind') != 'corporate-entity-person-with-significant-control':
        counts['other'] += 1
        return
    if d.get('ceased_on') or d.get('ceased') is not None and d['ceased'] is not False:
        counts['ceased'] += 1
        return
    reg = d.get('identification') or {}
    country = ' '.join((reg.get('country_registered') or '').casefold().replace('&',' and ').split())
    place = (reg.get('place_registered') or '').strip().casefold()
    ascii_basis = all((reg.get(k) or '').isascii() for k in ('country_registered', 'place_registered'))
    if not ascii_basis or country not in COUNTRIES or place not in {'companies house', 'companies house cardiff', 'companies house, cardiff', 'companies house edinburgh', 'companies house, edinburgh'}:
        counts['unresolved_registry'] += 1
        return
    a, b = number(reg.get('registration_number')), number(obj.get('company_number'))
    if not a or not b or a == b:
        counts['identifier'] += 1
        return
    notice = d.get('notified_on')
    if not isinstance(notice, str) or date.fromisoformat(notice).isoformat() != notice or notice >= DAY:
        counts['date'] += 1
        return
    rights = set(d.get('natures_of_control', []))
    role = 'controls' if rights & VOTES else 'reported_share_interest' if rights & SHARES else 'registered_psc'
    counts[role] += 1
    return [index, a, role, b, notice, sorted(rights & (VOTES | SHARES))]


def extract(blob, filename, out):
    counts = Counter()
    with ZipFile(BytesIO(blob)) as archive:
        member = filename[:-4] + '.txt'
        if archive.namelist() != [member] or archive.getinfo(member).file_size > 1 << 30:
            raise ValueError('Unexpected archive layout')
        with archive.open(member) as stream:
            for i in range(1, 1000002):
                line = stream.readline(1 << 20)
                if not line:
                    break
                if len(line) >= 1 << 20 or i > 1000000:
                    raise ValueError('PSC input limit')
                row = project(json.loads(line), i, counts)
                if row:
                    out.write(json.dumps(row, separators=(',', ':')) + '\n')
    if not counts or sum(counts.values()) != i-1:
        raise ValueError('Incomplete partition')
    return dict(counts)


def fetch(root: Path, part: int):
    if part not in range(1, 34):
        raise ValueError('Invalid part')
    filename = f'psc-snapshot-{DAY}_{part}of33.zip'
    if f'href="{filename}"' not in (root/'psc-list.html').read_text():
        raise ValueError('Unlisted partition')
    target = root / (filename[:-4]+'.jsonl')
    manifest = target.with_suffix('.json')
    if manifest.exists():
        item = json.loads(manifest.read_bytes())
        if item['sha256'] != sha256(target.read_bytes()).hexdigest() or item['url'] != BASE + filename:
            raise ValueError('Cache mismatch')
        return
    if shutil.disk_usage(root).free < 202 << 30:
        raise RuntimeError('Insufficient disk space')
    blob = subprocess.check_output(['curl', '-fsS', '--max-time', '180', '--max-filesize',
                                    str(MAX_BYTES), BASE+filename])
    if not 0 < len(blob) <= MAX_BYTES:
        raise ValueError('Unexpected response length')
    partial = target.with_suffix('.partial')
    with partial.open('w') as out:
        counts = extract(blob, filename, out)
    meta = dict(url=BASE+filename, raw_sha256=sha256(blob).hexdigest(), bytes=len(blob),
                sha256=sha256(partial.read_bytes()).hexdigest(), file=target.name, counts=counts,
                observed=DAY, retrieved=datetime.now(timezone.utc).isoformat())
    partial.replace(target)
    tmp = manifest.with_suffix('.tmp')
    tmp.write_text(json.dumps(meta, sort_keys=True)+'\n')
    tmp.replace(manifest)
    print(part, counts, flush=True)
    time.sleep(1)


if __name__ == '__main__':
    import sys
    for index in range(int(sys.argv[2]), int(sys.argv[3])+1):
        fetch(Path(sys.argv[1]), index)
