"""Pinned, read-only G2 projections. Intervals denote the observation point only.

A valid named bid is a report, not an independent competition determination.
Framework participation is not evidence of spending, delivery or a call-off.
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from ..schema import Edge, Node, Provenance, Role, Source, packed
from .registry import DAY, VOTES, SHARES, number
from .pins import PINS
from .transactions import stamp

PSC = ('controls', 'reported_share_interest', 'registered_psc')
ROLES = tuple(Role('company', r, 'company') for r in PSC) + (
    Role('company', 'bid_for', 'lot'), Role('company', 'supplier_of', 'lot'),
    Role('buyer', 'procures', 'lot'), Role('buyer', 'contracted_with', 'company'))
KINDS = {r.relation: (r.source_kind, r.target_kind) for r in ROLES}


def _read(path, digest, cap=16 << 20):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > cap:
        raise ValueError('Invalid input path or size')
    with path.open('rb') as stream:
        data = stream.read(cap+1)
    if len(data) > cap or sha256(data).hexdigest() != digest:
        raise ValueError('G2 input pin mismatch')
    return data


def _psc(meta, data):
    member = meta['file'][:-6] + '.txt'
    counts = Counter()
    last = 0
    for raw in data.splitlines():
        line, a, role, b, notified, rights = json.loads(raw)
        expected = ('controls' if VOTES.intersection(rights) else
                    'reported_share_interest' if SHARES.intersection(rights) else 'registered_psc')
        if (line <= last or a == b or expected != role or not notified < DAY
                or any(number(x[7:]) != x for x in (a, b))):
            raise ValueError('Invalid registry projection')
        last = line
        counts[role] += 1
        key = f'PSC:{DAY}:{b}'
        edge = Edge(f'{member}:{line}', a, role, b, DAY, DAY, DAY, (key,))
        locator = packed(dict(member=member, line=line, rights=rights, notified_on=notified,
                              direct=None, observed=DAY, basis='corporate PSC snapshot'))
        yield edge, Provenance(meta['raw_sha256'], locator), 'CompaniesHouse'
    if any(counts[r] != meta['counts'].get(r, 0) for r in PSC):
        raise ValueError('Registry counts mismatch')


def _eligible(keys, endpoints, when, counts, family):
    if keys is None:
        return True
    if any(k not in keys for k in endpoints):
        counts[family + '_unresolved'] += 1
        return False
    if any(keys[k] > when for k in endpoints):
        counts[family + '_incorporation_after_source'] += 1
        return False
    return True


def semantic(row):
    terms = {k:v for k,v in row.items() if k not in {
        'pointer','identifier','lot_pointer','buyer_pointer','contracts'}}
    terms['contracts'] = sorted(packed({k:v for k,v in c.items() if k != 'pointer'})
                                for c in row.get('contracts',()))
    return sha256(packed(terms).encode()).hexdigest()


def _later(a,b):
    # Strip Z before comparing canonical UTC, so .001 follows the whole second.
    return a[:-1] > b[:-1]


def _transactions(page, seen, keys=None, counts=None):
    if counts is None:
        counts = Counter()
    # New projections include semantic digests even for status-filtered releases.
    # Original projected pages lacking these guards have explicitly limited coverage.
    for rid, digest in page.get('release_guards', ()):
        marker = 'release:' + rid
        if seen.setdefault(marker, digest) != digest:
            raise ValueError('Conflicting release status/content')
    for row in page['rows']:
        rid, company, buyer = row['release'], row['company'], row['buyer']
        key = f"FTS:{rid}:{row['kind']}:{row['id']}"
        signature = semantic(row)
        if key in seen:
            if seen[key] != signature:
                raise ValueError('Conflicting release version')
            counts['duplicate_row'] += 1
            continue
        seen[key] = signature
        publication = stamp(row['published'])
        if publication is None:
            counts['invalid_publication'] += 1
            continue
        published = publication[:10]
        if published > DAY or (row['kind'], row['status']) not in {
                ('bid', 'valid'), ('award', 'active')}:
            continue
        event_day = stamp(row['date'])
        if row['date'] is not None and event_day is None:
            counts[row['kind'] + '_invalid_date'] += 1
            continue
        if event_day and _later(event_day, publication):
            counts[row['kind'] + '_after_publication'] += 1
            continue
        when = (event_day or published)[:10]
        if not _eligible(keys, (company,), when, counts, row['kind']):
            continue
        # Isolate each disclosure. No merger of bids across notices or rounds.
        lot = f"FTS:{row['ocid']}:{rid}:{row['lot']}"
        read = 'FTS:' + rid
        record = dict(row, observed=DAY)
        if row['kind'] == 'bid':
            record.update(bid_id=row['id'], sole=True, round=None, competitive=None,
                          submitted=event_day[:10] if event_day else None)
        record.pop('contracts', None)
        def fact(identifier, source, role, target, **extra):
            edge = Edge(identifier, source, role, target, DAY, DAY, published, (read,))
            return edge, Provenance(page['sha256'], packed(dict(record, **extra))), 'FTS'
        role = 'bid_for' if row['kind'] == 'bid' else 'supplier_of'
        yield fact(key, company, role, lot)
        if buyer:
            event = lot + ':buyer'
            if event not in seen:
                seen[event] = buyer
                yield fact(event, buyer, 'procures', lot)
            elif seen[event] != buyer:
                raise ValueError('Conflicting buyer')
            for c in row.get('contracts', ()):
                signed = stamp(c['signed'])
                if c['signed'] is not None and signed is None:
                    counts['invalid_signature'] += 1
                    continue
                if signed and _later(signed, publication):
                    counts['signature_after_publication'] += 1
                    continue
                if signed and _eligible(keys, (company,), signed[:10], counts, 'contract'):
                    yield fact(f"{read}:contract:{c['id']}", buyer, 'contracted_with',
                               company, contract=c)


def _facts(root, meta, counts=None):
    if counts is None:
        counts = Counter()
    keys = None
    if 'crosswalk' in meta:
        cross = meta['crosswalk']
        data = _read(root/cross['file'], cross['sha256'], 128 << 20)
        keys = {k:inc for k, inc, *_ in map(json.loads, data.splitlines())}
        del data
    for part in meta['psc']:
        excluded = set(part.get('strict',{}).get('excluded',()))
        for e,p,f in _psc(part, _read(root/part['file'], part['sha256'])):
            if excluded and int(e.id.rsplit(':',1)[1]) in excluded:
                counts['strict_reprojection'] += 1
                continue
            if keys is None or _eligible(keys, (e.source, e.target),
                                         json.loads(p.locator)['notified_on'], counts, 'psc'):
                yield e,p,f
    seen = {}
    for part in meta['fts']:
        page = json.loads(_read(root/'fts'/part['file'], part['sha256']))
        yield from _transactions(page, seen, keys, counts)


def _nodes(facts):
    seen = set()
    for e, _, _ in facts:
        for key, kind in zip((e.source,e.target), KINDS[e.relation]):
            if key not in seen:
                seen.add(key)
                yield Node(key, kind, key)


def complete(meta):
    """Only the requested partition scope, never full revision coverage."""
    days = [f'2026-11-{i:02}' for i in range(1,31)]
    summary = meta['summary']
    parts = meta.get('crosswalk',{}).get('register',{}).get('parts',())
    if ([p.get('file') for p in parts] != [
            f'BasicCompanyData-{DAY}-part{i}_7.csv' for i in range(1,8)]
            or [m.get('file') for m in meta['psc']] != [
                f'psc-snapshot-{DAY}_{i}of33.jsonl' for i in range(1,34)]
            or summary.get('fts_days') != days or summary.get('pagination_verified') is not True
            or len(meta.get('fts',())) != summary.get('fts_pages')):
        return False
    for m in meta['psc'][31:]:
        if m.get('sha256') != sha256(b'').hexdigest() or any(m.get('counts',{}).get(k) for k in PSC):
            return False
    for m in meta['psc'][:31]:
        audit = m.get('strict',{})
        if any(not m.get(k) or audit.get(k) != m[k] for k in ('sha256','raw_sha256')):
            return False
    pages = Counter(p['file'][:10] for p in meta['fts'])
    return set(pages)==set(days) and [p['file'] for p in meta['fts']] == [
        f'{day}-{i:04}.json' for day in days for i in range(pages[day])]


def load(path: Path) -> Source:
    if path.name not in PINS:
        raise ValueError('Unpinned source')
    digest = PINS[path.name]
    meta = json.loads(_read(path, digest))
    if meta['cutoff'] != DAY:
        raise ValueError('Unexpected cutoff')
    summary = dict(meta['summary'], manifest_sha256=digest, observation_only=True)
    summary['legacy_null_dates_unverified'] = any('guards' not in p for p in meta['fts'])
    summary['provisional'] = not complete(meta)
    summary['excluded_release_guard_gap'] = sum('guards' not in p for p in meta['fts'])
    return Source(DAY, ROLES, _nodes(_facts(path.parent, meta)),
                  _facts(path.parent, meta), summary)
