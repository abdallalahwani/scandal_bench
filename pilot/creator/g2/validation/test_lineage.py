from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from .blind import closure
from .lineage import crosscheck, registrations
from .pages import pages


class Lineage(unittest.TestCase):
    def test_fractional_publication_boundary(self):
        from .lineage import _current, _instant
        day = "2026-11-01"
        base = day+"T12:34:56"
        for a,b,allowed in (("",".1",True),(".000000001","",False),
                            (".3",".30000",True),(".300000001",".3",False)):
            row = dict(status="valid",date=base+a+"Z",published=base+b+"Z")
            self.assertIs(_current(row,day),allowed)
        with self.assertRaises(ValueError):
            _instant(base+"+02:00")

    def test_incomplete_final(self):
        from .lineage import _expected
        days = [f"2026-11-{i:02}" for i in range(1,31)]
        m = dict(cutoff="2026-12-25",psc=[{} for i in range(33)],
                 summary=dict(fts_days=days,pagination_verified=True,provisional=False))
        with self.assertRaisesRegex(ValueError, "missing strict audit"):
            next(_expected(None,m,days,33))
        for part in m["psc"][:31]:
            part["strict"] = {}
        with self.assertRaisesRegex(ValueError, "final G2 inventory domain"):
            next(_expected(None,m,days[:-1],33))

    def test_pinned_crosscheck(self):
        with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            root = Path(tmp)
            d = "2026-12-25"
            name = f"psc-snapshot-{d}_1of33"
            a,b = "GB-COH:12345678","GB-COH:SC123456"
            rights = ["voting-rights-50-to-75-percent"]
            raw = json.dumps([1,a,"controls",b,"2025-01-01",rights]).encode()
            meta = dict(file=name+".jsonl",counts={"controls":1},raw_sha256="1"*64,
                        sha256=sha256(raw).hexdigest())
            (root/meta["file"]).write_bytes(raw)
            (root/(name+".json")).write_text(json.dumps(meta))
            fts = root/"fts"
            fts.mkdir()
            url = ("https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
                   f"?updatedFrom={d}T00:00:00&updatedTo={d}T23:59:59&limit=100")
            page = dict(url=url,next=None,counts=dict(releases=1),rows=[],sha256="a"*64,version="1.1")
            path = fts/(d+"-0000.json")
            path.write_text(json.dumps(page))
            item = dict(file=path.name,sha256=sha256(path.read_bytes()).hexdigest(),
                        url=url,raw_sha256=page["sha256"])
            manifest = root/"manifest.json"
            manifest.write_text(json.dumps(dict(cutoff=d,psc=[meta],fts=[item])))
            pin = sha256(manifest.read_bytes()).hexdigest()
            db.executescript("CREATE TABLE meta(key,value); CREATE TABLE inactive_edges(id);"
                             "CREATE TABLE edges(id,source,relation,target,published,reads,"
                             "sha256,family,locator,start,end)")
            db.execute("INSERT INTO meta VALUES('cutoff',?)",(d,))
            loc = dict(member=name+".txt",line=1,rights=rights,notified_on="2025-01-01",
                       direct=None,observed=d,basis="corporate PSC snapshot")
            db.execute("INSERT INTO edges VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (name+".txt:1",a,"controls",b,d,json.dumps(["PSC:"+d+":"+b]),
                        "1"*64,"CompaniesHouse",json.dumps(loc),d,d))
            db.commit()
            with self.assertRaisesRegex(ValueError,"registration binding"):
                crosscheck(db,manifest,pin,[d],1)
            self.assertEqual(crosscheck(db,manifest,pin,[d],1,projection_only=True),{"controls":1})
            for field,value in (("locator",json.dumps(dict(loc,line=2))), ("sha256","2"*64),
                                ("published","2025-01-01"),("start","2025-01-01")):
                db.execute("UPDATE edges SET "+field+"=?",(value,))
                with self.assertRaises(ValueError):
                    crosscheck(db,manifest,pin,[d],1,projection_only=True)
                db.rollback()
            audit = dict(partitions=[dict(part=i,complete=True,work=dict(
                complete=1,skipped=0,truncated=0)) for i in range(8)], retained_sha256=sha256(b"").hexdigest(),active_rows=1,input_rows=1,eligible=1,eligible_dyads=1,
                         collapsed_orientations=0,public_dyads=1,requested=16,selected=1,
                         shortfall=15,closure_pairs=1,collateral=0,retained_rows=0,
                         retained_role=0,excluded={},requested_role="controls")
            r = dict(audit=audit,performance_available=False,generated=0)
            self.assertEqual(closure(db,r)["closure_pairs"],1)
            with self.assertRaises(ValueError):
                closure(db,dict(r,performance_available=True))
            row = dict(kind="bid",company=b,status="valid",ocid="o",lot="l",event="o:l",
                       identifier="/releases/0/parties/1/identifier",
                       lot_pointer="/releases/0/tender/lots/1",pointer="/releases/0/bids/details/0")
            page["counts"]["bid_retained"] = 1
            page["rows"] = [row]
            path.write_text(json.dumps(page))
            pages(fts,[d])
            for key in ("identifier","pointer","lot_pointer"):
                page["rows"] = [dict(row,**{key:row[key]+"/extra"})]
                path.write_text(json.dumps(page))
                with self.assertRaises(ValueError):
                    pages(fts,[d])

    def test_register_crosswalk(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            d = "2026-12-25"
            data = []
            for i in range(1,8):
                name = f"BasicCompanyData-{d}-part{i}_7"
                raw = f"{i:08},Active,Limited,UK,01/01/2020,2\n".encode()
                item = dict(file=name+".csv",sha256=sha256(raw).hexdigest())
                (root/item["file"]).write_bytes(raw)
                (root/(name+".json")).write_text(json.dumps(item))
                data.append(item)
            a,b = "GB-COH:00000001","GB-COH:00000008"
            name = f"psc-snapshot-{d}_1of33"
            raw = json.dumps([1,a,"registered_psc",b,"2025-01-01",[]]).encode()
            pm = dict(file=name+".jsonl",sha256=sha256(raw).hexdigest(),counts={"registered_psc":1})
            (root/pm["file"]).write_bytes(raw)
            (root/(name+".json")).write_text(json.dumps(pm))
            row = [a,"2020-01-01","Active","Limited",1,2]
            cross = dict(file="matches",register=dict(parts=data),coverage=dict(active=1,missing_key=1))
            (root/"fts").mkdir()
            url = ("https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
                   f"?updatedFrom={d}T00:00:00&updatedTo={d}T23:59:59&limit=100")
            base = dict(ocid="o",lot="l",event="o:l",release="r",company=a,published=d+"T00:00:00Z",
                        identifier="/releases/0/parties/1/identifier",date=None,buyer="buyer",
                        lot_pointer="/releases/0/tender/lots/1")
            bid = dict(base,id="b",kind="bid",status="valid",pointer="/releases/0/bids/details/0")
            contract = dict(id="c",signed="2026-11-01T00:00:00Z",pointer="/releases/0/contracts/0")
            award = dict(base,id="a",kind="award",status="active",pointer="/releases/0/awards/0",
                         contracts=[contract])
            pending = dict(award,company="GB-COH:00000002",status="pending",id="p",
                           pointer="/releases/0/awards/1",contracts=[])
            early = dict(bid,id="old",date="2019-01-01T00:00:00Z",pointer="/releases/0/bids/details/1")
            late = dict(bid,id="late",date="2026-12-26T00:00:00Z",pointer="/releases/0/bids/details/2")
            page = dict(url=url,next=None,version="1.1",sha256="a"*64,
                        rows=[early,bid,award,pending,late],release_guards=[["r","e"*64]],
                        counts=dict(releases=1,bid_retained=3,award_retained=2,linked_active_contracts=1))
            raw = json.dumps(page).encode()
            item = dict(file=d+"-0000.json",guards=1,sha256=sha256(raw).hexdigest(),raw_sha256="a"*64,url=url)
            (root/"fts"/item["file"]).write_bytes(raw)
            pm["raw_sha256"] = "f"*64
            (root/(name+".json")).write_text(json.dumps(pm))
            detail = dict(counts=dict(ascii=1),dispositions=pm["counts"],excluded=[],
                          sha256=pm["sha256"],raw_sha256=pm["raw_sha256"])
            (root/(name+".audit")).write_text(json.dumps(detail))
            pm["strict"] = detail
            m = dict(cutoff=d,psc=[pm],fts=[item],crosswalk=cross)
            for line in (3,2):
                row[-1] = line
                raw = json.dumps(row).encode()
                (root/"matches").write_bytes(raw)
                cross["sha256"] = sha256(raw).hexdigest()
                if line==2:
                    self.assertEqual(registrations(root,m),{a:"2020-01-01"})
                else:
                    with self.assertRaises(ValueError):
                        registrations(root,m)
            with self.assertRaises(ValueError):
                registrations(root,dict(m,psc=[dict(pm,file="matches")]))
            manifest = root/"manifest.json"
            manifest.write_text(json.dumps(m))
            pin = sha256(manifest.read_bytes()).hexdigest()
            with closing(sqlite3.connect(":memory:")) as db:
                db.executescript("CREATE TABLE meta(key,value); CREATE TABLE inactive_edges(id);"
                                 "CREATE TABLE observed(source,target);"
                                 "CREATE TABLE edges(id,source,relation,target,published,reads,"
                                 "sha256,family,locator,start,end)")
                db.execute("INSERT INTO meta VALUES('cutoff',?)",(d,))
                l = "FTS:o:r:l"
                proof = dict(bid,bid_id="b",competitive=None,sole=True,round=None,submitted=None)
                award.pop("contracts")
                for key,src,role,dest,loc in (
                    ("FTS:r:bid:b",a,"bid_for",l,proof),(l+":buyer","buyer","procures",l,proof),
                    ("FTS:r:award:a",a,"supplier_of",l,award),
                    ("FTS:r:contract:c","buyer","contracted_with",a,dict(award,contract=contract))):
                    db.execute("INSERT INTO edges VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               (key,src,role,dest,d,'["FTS:r"]',"a"*64,"FTS",
                                json.dumps(dict(loc,observed=d)),d,d))
                    db.execute("INSERT INTO observed VALUES(?,?),(?,?)",(src,dest,dest,src))
                db.commit()
                self.assertEqual(crosscheck(db,manifest,pin,[d],1),
                                 dict(procures=1,bid_for=1,supplier_of=1,contracted_with=1))
                (root/(name+".audit")).write_text(json.dumps(dict(detail,excluded=[1])))
                with self.assertRaisesRegex(ValueError,"strict audit pin"):
                    crosscheck(db,manifest,pin,[d],1)
                (root/(name+".audit")).write_text(json.dumps(detail))
                for sql in ("INSERT INTO observed VALUES('x','y')",
                            "INSERT INTO inactive_edges VALUES('extra')",
                            "UPDATE edges SET published='2025-01-01'",
                            "UPDATE edges SET source='GB-COH:00000008' WHERE relation='bid_for'"):
                    db.execute(sql)
                    with self.assertRaises(ValueError):
                        crosscheck(db,manifest,pin,[d],1)
                    db.rollback()
