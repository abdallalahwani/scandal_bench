"""Deduplicate the monthly register independently of transaction and PSC activity."""
from collections import Counter
import csv
from datetime import date
from hashlib import sha256
import io
import json
from pathlib import Path
import shutil
import sqlite3

from . import DAY, _read, packed


def iso(text):
    try:
        return date.fromisoformat('-'.join(reversed(text.split('/')))).isoformat()
    except ValueError:
        return None


def build(root: Path):
    if shutil.disk_usage(root).free < 204 << 30:
        raise RuntimeError('Insufficient headroom')
    out = root/'register.sqlite'
    if out.exists():
        raise FileExistsError(out)
    temp = root/'register.building'
    with temp.open('xb'):
        pass
    db = sqlite3.connect(temp)
    parts = []
    try:
        db.execute('PRAGMA cache_size=-131072')
        db.execute('''CREATE TABLE register(
            id TEXT PRIMARY KEY, status TEXT, category TEXT, country TEXT,
            incorporated TEXT, part INTEGER, ordinal INTEGER, copies INTEGER
        ) WITHOUT ROWID''')
        for i in range(1,8):
            base = f'BasicCompanyData-{DAY}-part{i}_7'
            meta = json.loads((root/(base+'.json')).read_bytes())
            if meta['file'] != base+'.csv':
                raise ValueError('Crosswalk partition mismatch')
            raw = _read(root/meta['file'],meta['sha256'],120 << 20)
            rows = csv.reader(io.TextIOWrapper(io.BytesIO(raw), newline=''))
            sql = '''INSERT INTO register VALUES (?,?,?,?,?,?,?,1)
                     ON CONFLICT(id) DO UPDATE SET copies=copies+1'''
            before = db.total_changes
            db.executemany(sql, ((key,status,category,country,iso(inc),i,int(ordinal))
                                 for key,status,category,country,inc,ordinal in rows))
            if db.total_changes-before != meta['counts']['rows']:
                raise ValueError('Register count mismatch')
            parts.append(meta)
            db.commit()
            print(i,db.total_changes,flush=True)
        registered,duplicate,active,unknown = db.execute('''SELECT count(*),sum(copies>1),
            sum(copies=1 AND status='Active'),sum(incorporated IS NULL) FROM register''').fetchone()
        result = dict(parts=parts, registered=registered, duplicate_keys=duplicate,
                      active_unique=active, unknown_dates=unknown,
                      rejected_rows=sum(m['counts']['rejected'] for m in parts))
    finally:
        db.close()
    temp.replace(out)
    result['sha256'] = digest(out)
    with (root/'register.json').open('x') as f:
        f.write(packed(result)+'\n')
    print({k:v for k,v in result.items() if k!='parts'})


def digest(path):
    h = sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def lookup(root, keys, output):
    """Persist only unique corporate endpoint matches. No status inference."""
    dbpath = root/'register.sqlite'
    receipt = json.loads((root/'register.json').read_bytes())
    if digest(dbpath) != receipt['sha256']:
        raise ValueError('Register pin mismatch')
    db = sqlite3.connect(dbpath.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)
    reasons = Counter()
    try:
        with output.open('x') as out:
            for key in sorted(keys):
                row = db.execute('''SELECT incorporated,status,category,part,ordinal,copies
                                     FROM register WHERE id=?''',(key[7:],)).fetchone()
                if not row:
                    reasons['missing_key'] += 1
                elif row[5] != 1:
                    reasons['ambiguous_key'] += 1
                elif not row[0]:
                    reasons['unknown_incorporation'] += 1
                elif not row[2] or row[2] in {'Limited Partnership','Scottish Partnership'}:
                    reasons['unsupported_form'] += 1
                else:
                    reasons['active' if row[1]=='Active' else 'other_status'] += 1
                    out.write(packed([key,*row[:5]])+'\n')
    finally:
        db.close()
    return dict(file=output.name, sha256=digest(output), coverage=reasons, register=receipt)


if __name__ == '__main__':
    import sys
    build(Path(sys.argv[1]))
