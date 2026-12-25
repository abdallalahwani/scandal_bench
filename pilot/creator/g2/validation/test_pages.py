import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .pages import pages


class Pages(unittest.TestCase):
    def test_expected_dates(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            d = "2026-11-01"
            url = ("https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
                   f"?updatedFrom={d}T00:00:00&updatedTo={d}T23:59:59&limit=100")
            second = url+"&cursor=page2"
            def save(i, u, nxt):
                (root/f"{d}-{i:04}.json").write_text(json.dumps(dict(
                    url=u, next=nxt, counts={"releases":0}, rows=[], sha256="1"*64, version="1.1")))
            save(0, url, second)
            with self.assertRaises(ValueError):
                pages(root, [d])
            save(1, second, None)
            self.assertEqual(pages(root, [d])["pages"], 2)
            with self.assertRaises(ValueError):
                pages(root, [d, "2026-11-02"])
            for u,nxt in ((url,None), (second,second), (second,"different")):
                save(1, u, nxt)
                with self.assertRaises(ValueError):
                    pages(root,[d])
