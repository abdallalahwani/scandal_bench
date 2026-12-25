"""Private checkpoint inventory. Explicit partial coverage, no wildcard reads in load()."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from . import DAY, _facts, complete, packed
from .transactions import url_for, check_url, PAGE
from .registry import VOTES, SHARES, BASE


def inventory(root: Path, parts, days, crosswalk=None, *, strict=False):
    if parts not in range(1,34) or not days or sorted(set(days)) != days:
        raise ValueError('Invalid partition declaration')
    psc = []
    totals = Counter()
    for i in range(1,parts+1):
        name = f'psc-snapshot-{DAY}_{i}of33'
        meta = json.loads((root/(name+'.json')).read_bytes())
        if meta['file'] != name+'.jsonl' or meta['observed'] != DAY:
            raise ValueError('Registry metadata mismatch')
        if meta['url'] != BASE+name+'.zip':
            raise ValueError('PSC authority')
        if strict and i <= 31:
            audit = json.loads((root/(name+'.audit')).read_bytes())
            if (any(audit[k] != meta[k] for k in ('sha256','raw_sha256'))
                    or sum(audit['dispositions'].values()) != sum(meta['counts'].values())
                    or audit['counts']['ascii'] + len(audit['excluded']) != sum(
                        meta['counts'].get(k,0) for k in ('controls','registered_psc','reported_share_interest'))):
                raise ValueError('PSC audit mismatch')
            meta['strict'] = audit
        totals.update(meta['counts'])
        psc.append(meta)
    fts = []
    releases = Counter()
    for day in days:
        url = url_for(day)
        seen = set()
        for i in range(1000):
            check_url(url,day)
            if url in seen:
                raise ValueError('Duplicate page URL')
            seen.add(url)
            path = root/'fts'/f'{day}-{i:04}.json'
            if path.stat().st_size > PAGE:
                raise ValueError('FTS page cap')
            data = path.read_bytes()
            page = json.loads(data)
            if page['url'] != url or page['version'] != '1.1':
                raise ValueError('FTS chain mismatch')
            releases.update(page['counts'])
            fts.append(dict(file=path.name, sha256=sha256(data).hexdigest(),
                            raw_sha256=page['sha256'], url=url, bytes=page['bytes']))
            if 'release_guards' in page:
                fts[-1]['guards'] = len(page['release_guards'])
            url = page['next']
            if url is None:
                break
        else:
            raise ValueError('Incomplete day')
    summary = dict(pagination_verified=True, psc_parts=parts, psc_rows=sum(totals.values()), psc_counts=totals,
                   fts_days=days, fts_pages=len(fts), fts_counts=releases)
    meta = dict(cutoff=DAY, psc=psc, fts=fts, summary=summary)
    if crosswalk:
        from .crosswalk import lookup
        endpoints = {key for e,_,_ in _facts(root,meta)
                     for key in (e.source,e.target) if key.startswith('GB-COH:')}
        meta['crosswalk'] = lookup(root, endpoints, crosswalk)
        summary['registered'] = meta['crosswalk']['register']['registered']
        summary['crosswalk'] = meta['crosswalk']['coverage']
    else:
        summary['provisional'] = True
    summary['provisional'] = not complete(meta)
    summary['excluded_release_guard_gap'] = sum('guards' not in p for p in fts)
    summary['catalogues'] = {p:sha256((root/p).read_bytes()).hexdigest()
                             for p in ('psc-list.html','company-list.html')}
    counts = Counter()
    exclusions = Counter()
    companies, controlled, procurement, bidders = set(), set(), set(), set()
    rights_counts = Counter()
    for e, pin, family in _facts(root,meta,exclusions):
        counts[e.relation] += 1
        if family == 'CompaniesHouse':
            companies.update((e.source,e.target))
            bands = json.loads(pin.locator)['rights']
            if VOTES.intersection(bands) and SHARES.intersection(bands):
                rights_counts['both_majority_votes_and_share_band'] += 1
            if e.relation == 'controls':
                controlled.add(e.target)
        elif e.relation in ('bid_for','supplier_of'):
            procurement.add(e.source)
            if e.relation == 'bid_for':
                bidders.add(e.source)
    summary.update(facts=counts, overlapping_rights=rights_counts, exclusions=exclusions, registry_endpoints=len(companies),
                   procurement_companies=len(procurement), bidders=len(bidders),
                   graph_companies=len(companies | procurement),
                   joined_companies=len(companies & procurement),
                   controlled_companies=len(controlled & procurement),
                   controlled_bidders=len(controlled & bidders))
    return meta


def save(path, meta):
    raw = (packed(meta)+'\n').encode()
    with path.open('xb') as out:
        out.write(raw)
    print(path.name, sha256(raw).hexdigest(), meta['summary'])
