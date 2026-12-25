"""Inert source-boundary and point-time checks. No service access."""
from collections import Counter
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from . import DAY, PINS, _facts, _psc, _transactions, load, packed
from . import companies, crosswalk
from .test_transactions import sample, package, URL, DAY as FTS_DATE
from .transactions import page


def transaction(signed=None, ref='A', status='active'):
    obj = sample()
    obj.pop('bids')
    obj['awards'][0]['status'] = status
    obj['contracts'] = [dict(id='C', awardID=ref, status='active', dateSigned=signed)]
    return page(package([obj]), URL, FTS_DATE)


def encode(part):
    data = (packed([7,'GB-COH:00000001','controls','GB-COH:00000002',
                    '2019-02-02',['voting-rights-50-to-75-percent']])+'\n').encode()
    return dict(file=part+'.jsonl', counts={'controls':1}, raw_sha256='a'*64,
                sha256=sha256(data).hexdigest()), data


class SourceTests(TestCase):
    def test_distinct_outcomes(self):
        stamp = FTS_DATE+'T10:01:01Z'
        for obj, signed in [(transaction(),0), (transaction(stamp),1),
                            (transaction(stamp, 'other'),0),
                            (transaction('2026-12-10T00:00:00Z'),0)]:
            roles = Counter(e.relation for e,_,_ in _transactions(obj,{}))
            self.assertEqual(roles, Counter(supplier_of=1, contracted_with=signed, procures=1))
        for status in ('cancelled','pending'):
            self.assertEqual(list(_transactions(transaction(stamp,status=status),{})), [])

    def test_date_and_identity(self):
        counts = Counter()
        for keys in [{}, {'GB-COH:00000001':'2026-11-03'}]:
            self.assertEqual(list(_transactions(transaction(),{},keys,counts)), [])
        self.assertEqual(counts, Counter(award_unresolved=1, award_incorporation_after_source=1))
        obj = transaction('2026-10-03T00:00:00Z')
        rows = list(_transactions(obj,{}, {'GB-COH:00000001': FTS_DATE},counts))
        self.assertEqual(len(rows),2)
        self.assertEqual(counts['contract_incorporation_after_source'],1)

    def test_distinct_lot_claims(self):
        obj = page(package([sample()]),URL,FTS_DATE)
        seen = {}
        rows = list(_transactions(obj,seen))
        bids = [(e,json.loads(p.locator)) for e,p,_ in rows if e.relation=='bid_for']
        self.assertEqual(len(bids),2)
        self.assertEqual(len({e.target for e,_ in bids}),1)
        self.assertEqual(len({info['bid_id'] for _,info in bids}),2)
        for e,info in bids:
            self.assertEqual((e.start,e.end,e.published), (DAY,DAY,FTS_DATE))
            self.assertIsNone(info['round'])
            self.assertIsNone(info['submitted'])
            self.assertIsNone(info['competitive'])
        self.assertFalse(list(_transactions(obj,seen)))
        obj['rows'][0]['company'] = 'GB-COH:00000003'
        with self.assertRaises(ValueError):
            list(_transactions(obj,seen))

    def test_role_and_point(self):
        meta,data = encode('part')
        (edge,prov,_), = _psc(meta,data)
        self.assertEqual((edge.start,edge.end,edge.published), (DAY,DAY,DAY))
        self.assertEqual(json.loads(prov.locator)['member'],'part.txt')
        self.assertIsNone(json.loads(prov.locator)['direct'])
        with self.assertRaises(ValueError):
            list(_psc(meta,data.replace(b'50-to-75',b'25-to-50')))

    def test_manifest_pin_and_second_pass(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            part,data = encode('part')
            proj = root/part['file']
            proj.write_bytes(data)
            path = root/'fixture.json'
            path.write_text(packed(dict(cutoff=DAY,psc=[part],fts=[],summary={})))
            with self.assertRaises(ValueError):
                load(path)
            with patch.dict(PINS,{path.name:sha256(path.read_bytes()).hexdigest()}):
                s = load(path)
                self.assertEqual(len(list(s.nodes)),2)
                proj.write_bytes(data[:-1])
                with self.assertRaises(ValueError):
                    list(s.facts)
                path.write_bytes(b'{}')
                with self.assertRaises(ValueError):
                    load(path)

    def test_register(self):
        data = io.BytesIO()
        with ZipFile(data,'w') as z:
            z.writestr('part.csv',' CompanyNumber,CompanyStatus,CompanyCategory,CountryOfOrigin,IncorporationDate,CompanyName,Address\n'
                       '00000001,Active,Private Limited Company,United Kingdom,03/03/2008,EXCLUDE,EXCLUDE\nshort\n')
        out = io.StringIO()
        counts = companies.project(data.getvalue(),csv.writer(out))
        self.assertEqual((counts['rows'],counts['rejected']), (1,1))
        self.assertNotIn('EXCLUDE',out.getvalue())
        self.assertEqual(crosswalk.iso('03/03/2008'),'2008-03-03')
        self.assertIsNone(crosswalk.iso('32/12/2025'))


class BoundaryTests(TestCase):
    def test_relocated_and_changed_status(self):
        release = sample()
        obj = page(package([release]), URL, FTS_DATE)
        alt = page(package([{},release]), URL, FTS_DATE)
        seen = {}
        self.assertEqual(len(list(_transactions(obj, seen))),3)
        self.assertFalse(list(_transactions(alt, seen)))
        release['bids']['details'][0]['status'] = 'invalid'
        with self.assertRaises(ValueError):
            list(_transactions(page(package([release]), URL, FTS_DATE), seen))

    def test_event_vs_future_period(self):
        later = '2027-01-03T00:00:00Z'
        release = sample()
        release['bids']['details'][0]['date'] = later
        award = release['awards'][0]
        award.update(status='active',date=later)
        counters = Counter()
        rows = list(_transactions(page(package([release]),URL,FTS_DATE),{},None,counters))
        self.assertEqual(counters,Counter(bid_after_publication=1,award_after_publication=1))
        self.assertEqual([r[0].relation for r in rows],['bid_for','procures'])
        award.update(date=release['date'],contractPeriod={'startDate':later})
        self.assertIn('supplier_of',[e.relation for e,_,_ in
            _transactions(page(package([release]),URL,FTS_DATE),{})])

    def test_strict_ascii_and_mixed_rights(self):
        from .registry import project, number
        from .test_registry import row
        self.assertIsNone(number('ſc012345'))
        self.assertIsNone(number('\u00a0SC012345'))
        self.assertEqual(number(' sc012345 '),'GB-COH:SC012345')
        r = row()
        r['data']['natures_of_control'].append('ownership-of-shares-75-to-100-percent')
        p = project(r,2,Counter())
        self.assertEqual(p[2],'controls')
        self.assertEqual(len(p[-1]),2)

    def test_incomplete_and_guard_gaps(self):
        from . import complete
        psc = [dict(file=f'psc-snapshot-{DAY}_{i}of33.jsonl',sha256='a',raw_sha256='b',strict=dict(sha256='a',raw_sha256='b')) for i in range(1,34)]
        for m in psc[31:]:
            m.update(sha256=sha256(b'').hexdigest(),counts=dict(other=1))
        days = [f'2026-11-{i:02}' for i in range(1,31)]
        parts = [dict(file=f'BasicCompanyData-{DAY}-part{i}_7.csv') for i in range(1,8)]
        meta = dict(crosswalk=dict(register=dict(parts=parts)),psc=psc,
                    fts=[dict(file=d+'-0000.json') for d in days],
                    summary=dict(fts_days=days,pagination_verified=True,fts_pages=30))
        self.assertTrue(complete(meta))
        self.assertFalse(complete(dict(meta,fts=meta['fts'][:-1])))
        self.assertFalse(complete(dict(meta,psc=[dict(psc[0],strict={})]+psc[1:])))
        self.assertFalse(complete(dict(meta,crosswalk=dict(register=dict(parts=[parts[0]]*7)))))
        self.assertFalse(complete(dict(meta,psc=psc[:15])))
        self.assertFalse(complete(dict(meta,psc=[psc[0]]*33)))
        meta['summary']['fts_days'] = days[:4]
        self.assertFalse(complete(meta))

    def test_changed_membership_or_eligibility(self):
        for key in ('tenderers','suppliers','roles','lot'):
            r = sample()
            seen = {}
            list(_transactions(page(package([r]),URL,FTS_DATE),seen))
            if key=='tenderers':
                r['bids']['details'][0][key].append(dict(id='2'))
            elif key=='suppliers':
                r['awards'][0][key].clear()
            elif key=='roles':
                r['parties'][1]['roles'].clear()
            else:
                r['tender']['lots'].clear()
            with self.assertRaises(ValueError):
                list(_transactions(page(package([r]),URL,FTS_DATE),seen))

    def test_equivalent_offsets_and_fractional_instants(self):
        from .transactions import stamp
        self.assertEqual(stamp('2026-11-03T01:30:00.1200+02:00'),'2026-11-02T23:30:00.12Z')
        self.assertEqual(stamp('2026-11-01T23:30:00-01:00'),'2026-11-02T00:30:00Z')
        for value, valid in [('2027-01-01T00:00:00+00:00',False),
                             ('2026-11-02T11:00:00.000000001Z',False),
                             ('2026-11-01T23:00:00-13:00',False),
                             ('2026-11-03T00:00:00+13:00',True),
                             ('2026-11-02T10:59:59.9+00:00',True)]:
            r=sample()
            r['date']='2026-11-02T12:00:00+01:00'
            r['bids']['details'][0]['date']=value
            r['awards'][0].update(status='active',date=value)
            obs=list(_transactions(page(package([r]),URL,FTS_DATE),{}))
            self.assertEqual(len(obs),4 if valid else 2)
            self.assertEqual(len(list(_transactions(transaction(value),{}))),3 if valid else 2)

    def test_invalid_vs_missing_dates(self):
        for value in ('2026-02-30T00:00:00Z','2026-11-02T00:00:00+00:99','',None):
            r=sample()
            r['bids']['details'][0]['date']=value
            r['awards'][0].update(status='active',date=value)
            obj=page(package([r]),URL,FTS_DATE)
            self.assertEqual(obj['counts']['bid_invalid_date'],1)
            self.assertEqual(obj['counts']['bid_unknown_date'],1)
            self.assertEqual(obj['counts']['award_invalid_date'],1)
            self.assertEqual(len(list(_transactions(obj,{}))),2)
            self.assertEqual(transaction(value)['counts']['invalid_signature'],1)
