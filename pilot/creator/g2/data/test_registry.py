from collections import Counter
import io
import json
from unittest import TestCase
from zipfile import ZipFile

from .registry import extract, number, project


def row():
    return {'company_number': 'SC012345', 'data': {
        'kind': 'corporate-entity-person-with-significant-control',
        'identification': {'country_registered': 'England & Wales',
                           'place_registered': 'Companies House',
                           'registration_number': '00001234'},
        'name': 'must not persist', 'address': {'street': 'must not persist'},
        'notified_on': '2020-03-03',
        'natures_of_control': ['voting-rights-50-to-75-percent']}}


class Projection(TestCase):
    def test_identity(self):
        self.assertEqual(number(' sc012345 '), 'GB-COH:SC012345')
        for key in ('1234', '１２３４５６７８', '00000000', 1234, 'XX000000'):
            self.assertIsNone(number(key))
        for key, val in [('registration_number','SC012345'), ('country_registered','US'),
                         ('place_registered', 'Elsewhere')]:
            r = row()
            r['data']['identification'][key] = val
            self.assertIsNone(project(r, 1, Counter()))

    def test_distinct_rights(self):
        for basis, expected in [('voting-rights-75-to-100-percent', 'controls'),
                                ('ownership-of-shares-75-to-100-percent','reported_share_interest'),
                                ('voting-rights-25-to-50-percent', 'registered_psc'),
                                ('voting-rights-75-to-100-percent-as-firm', 'registered_psc')]:
            r = row()
            r['data']['natures_of_control'] = [basis]
            self.assertEqual(project(r, 7, Counter())[:5],
                             [7, 'GB-COH:00001234', expected, 'GB-COH:SC012345', '2020-03-03'])

    def test_exclusions(self):
        for key, value in [('kind','individual-person-with-significant-control'),
                           ('ceased', True), ('ceased_on','2020-07-09'),
                           ('notified_on', '2026-12-25'), ('notified_on',None)]:
            r = row()
            r['data'][key] = value
            self.assertIsNone(project(r, 2, Counter()))

    def test_archive(self):
        r = row()
        r['data']['kind'] = 'individual-person-with-significant-control'
        blob = io.BytesIO()
        with ZipFile(blob,'w') as z:
            z.writestr('test.txt','\n'.join(map(json.dumps,[r,row(),row()])))
        buf = io.StringIO()
        self.assertEqual(extract(blob.getvalue(),'test.zip',buf), {'controls':2,'other':1})
        self.assertNotIn('must not persist',buf.getvalue())
        self.assertEqual([json.loads(x)[0] for x in buf.getvalue().splitlines()], [2,3])
        with self.assertRaises(ValueError):
            extract(blob.getvalue(),'wrong.zip',buf)
