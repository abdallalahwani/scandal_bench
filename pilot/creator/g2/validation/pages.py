"""Audit local projected procurement pages against an external date domain."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from .evidence import day, require
from .registry import _file, _unique


def pages(root, dates, *, pins=None):
    dates = tuple(map(day, dates))
    require(dates and sorted(set(dates)) == list(dates), "date domain")
    root = Path(root)
    measured = {}
    totals = Counter()
    for d in dates:
        url = ("https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
               f"?updatedFrom={d}T00:00:00&updatedTo={d}T23:59:59&limit=100")
        wanted = url
        seen = set()
        files = sorted(root.glob(d+"-*.json"))
        require(files and len(files) <= 1000, "missing day or page overflow")
        for i, path in enumerate(files):
            require(path.name == f"{d}-{i:04}.json" and wanted and wanted not in seen, "page chain")
            seen.add(wanted)
            require(_file(path).stat().st_size <= 16 << 20, "oversized projection")
            raw = path.read_bytes()
            measured[path.name] = sha256(raw).hexdigest()
            obj = json.loads(raw, object_pairs_hook=_unique)
            require(obj["url"] == wanted and obj["version"] == "1.1" and
                    re.fullmatch("[0-9a-f]{64}", obj["sha256"]), "page provenance")
            wanted = obj["next"]
            require(wanted is None or re.fullmatch(re.escape(url)+r"&cursor=[a-zA-Z0-9%_+/=-]{1,1024}",
                                                    wanted), "wrong cursor")
            c = obj["counts"]
            require(all(type(v) is int and v >= 0 for v in c.values())
                    and c["releases"] <= 100, "page counts")
            keys, counts = set(), Counter()
            for row in obj["rows"]:
                kind = row["kind"]
                require(kind in ("bid", "award") and row["event"] == row["ocid"]+":"+row["lot"]
                        and re.fullmatch("GB-COH:[A-Z0-9]{8}", row["company"]), "event identity")
                section = "bids/details" if kind == "bid" else "awards"
                index = re.fullmatch(r"/releases/(\d+)/"+section+r"/\d+", row["pointer"])
                require(index and int(index[1]) < c["releases"] and
                        row["pointer"] not in keys, "locator")
                keys.add(row["pointer"])
                base = f"/releases/{index[1]}/"
                require(re.fullmatch(base+r"parties/[0-9]+/(?:identifier|additionalIdentifiers/[0-9]+)", row["identifier"]) and
                        re.fullmatch(base+r"tender/lots/[0-9]+", row["lot_pointer"]), "mismatched release")
                require(row["status"] in (("valid",) if kind == "bid" else ("pending","active")),
                        "status")
                counts[kind+"_retained"] += 1
                if kind == "award":
                    for contract in row["contracts"]:
                        require(re.fullmatch(base+r"contracts/[0-9]+", contract["pointer"]),
                                "contract pointer")
                    counts["linked_active_contracts"] += len(row["contracts"])
                    if row["status"] == "active":
                        totals["active_awards"] += 1
                        totals["with_signed_contract"] += int(any(
                            v.get("signed") for v in row["contracts"]))
            for k in ("bid_retained", "award_retained", "linked_active_contracts"):
                require(counts[k] == c.get(k, 0), "projected row counts")
            totals.update(counts)
            totals["releases"] += c["releases"]
        require(wanted is None, "incomplete day")
    require(pins is None or pins == measured, "projection inventory")
    return dict(days=len(dates), pages=len(measured), counts=dict(totals),
                pins=measured, externally_pinned=pins is not None)
