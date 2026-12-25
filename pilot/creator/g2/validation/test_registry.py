from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .registry import registry


class Projection(unittest.TestCase):
    def test_verified_projection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = [f"psc-snapshot-2026-01-02_{i}of2" for i in (1, 2)]
            html = "".join(f'<a href="{n}.zip"></a>' for n in names).encode()
            (root/"psc-list.html").write_bytes(html)
            args = (root, "2026-01-02", 2, sha256(html).hexdigest())
            row = [2, "GB-COH:12345678", "controls", "GB-COH:SC123456", "2026-01-01",
                   ["voting-rights-50-to-75-percent"]]
            def write(name, rows):
                data = "".join(json.dumps(r)+"\n" for r in rows).encode()
                (root/(name+".jsonl")).write_bytes(data)
                item = dict(sha256=sha256(data).hexdigest(), file=name+".jsonl",
                            raw_sha256=sha256(name.encode()).hexdigest(),
                            observed="2026-01-02", counts={"other": 2, "controls": len(rows)},
                            url="https://download.companieshouse.gov.uk/"+name+".zip")
                (root/(name+".json")).write_text(json.dumps(item))
            write(names[0], [])
            write(names[1], [row])
            pins = registry(*args)["manifest_pins"]
            self.assertTrue(registry(*args, manifest_pins=pins)["externally_pinned"])
            for rows in ([row, row], [[*row[:4], "2026-01-02", row[-1]]],
                         [[*row[:-1], ["ownership-of-shares-50-to-75-percent"]]]):
                write(names[1], rows)
                with self.assertRaises(ValueError):
                    registry(*args)
            write(names[1], [])
            with self.assertRaises(ValueError):
                registry(*args, manifest_pins=pins)
            (root/(names[1]+".json")).unlink()
            with self.assertRaises(ValueError):
                registry(*args)

    def test_company_register(self):
        from .registry import registered
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            pins = {}
            for i in range(1, 8):
                name = f"BasicCompanyData-2026-01-02-part{i}_7"
                data = f"{min(i, 5):08d},Active,limited,UK,,2\n".encode()
                (root/(name+".csv")).write_bytes(data)
                meta = json.dumps(dict(raw_sha256=sha256(name.encode()).hexdigest(),
                    url="https://download.companieshouse.gov.uk/"+name+".zip",
                    sha256=sha256(data).hexdigest(), file=name+".csv",
                    counts=dict(rows=1, rejected=0))).encode()
                pins[name] = sha256(meta).hexdigest()
                (root/(name+".json")).write_bytes(meta)
            result = registered(root, "2026-01-02", pins,
                                graph_ids=["GB-COH:00000005", "GB-COH:00000006"])
            self.assertEqual(result, dict(distinct=5, projected=7, duplicates=2, conflicts=0,
                                          rejected=0, graph_keys=2, matched=0, ambiguous=1, missing=1,
                                          all_matched=False, active_unique=4, other_unique=0, duplicate_keys=1))
            for identifier in ("bad","GB-COH:00000005","GB-COH:00000006"):
                with self.assertRaises(ValueError):
                    registered(root, "2026-01-02", pins, graph_ids=[identifier], require_match=True)
            (root/(name+".csv")).write_bytes(b"")
            with self.assertRaises(ValueError):
                registered(root, "2026-01-02", pins)
