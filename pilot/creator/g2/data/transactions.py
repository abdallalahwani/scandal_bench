"""Private FTS OCDS daily projections. Contains public sector information licensed
under the Open Government Licence v3.0. No inference of competition from awards.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from urllib.request import HTTPRedirectHandler, build_opener
from urllib.error import HTTPError

ROOT = None  # Caller supplies an existing private cache directory.
API = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
BLOCK = {"054eb1", "056b24", "04f73a", "050420", "0001b4"}
CAP = 5 << 30
PAGE = 16 << 20
FLOOR = 210 << 30
VERSION = 1


def require(test):
    if not test:
        raise ValueError("invalid FTS partition or limit exceeded")


def token(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value)


def stamp(value):
    """UTC with exact fractional digits. Leap seconds are unsupported."""
    if not isinstance(value,str):
        return None
    m = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2})"
                     r"(?:[.]([0-9]+))?([Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",value)
    if not m:
        return None
    try:
        utc = datetime.fromisoformat(m[1].upper()+m[3].upper()).astimezone(timezone.utc)
    except (ValueError,OverflowError):
        return None
    fraction = (m[2] or '').rstrip('0')
    return utc.isoformat()[:19] + ('.'+fraction if fraction else '') + 'Z'


def unique(items):
    counts = Counter(x.get("id") for x in items)
    return {x["id"]: (i, x) for i, x in enumerate(items)
            if token(x.get("id")) and counts[x["id"]] == 1}


def company(party):
    identifiers = [("/identifier", party.get("identifier", {}))]
    identifiers.extend((f"/additionalIdentifiers/{i}", obj)
                       for i, obj in enumerate(party.get("additionalIdentifiers", [])))
    matches = [(path, obj.get("id")) for path, obj in identifiers if obj.get("scheme") == "GB-COH"]
    if not matches:
        return None
    path, raw = matches[0]
    if (not isinstance(raw, str) or not re.fullmatch(r"(?:[A-Z]{2}|[0-9]{2})[0-9]{6}", raw)
            or any(v != raw for _, v in matches)):
        return None
    if party["id"].startswith("GB-COH-") and party["id"] != "GB-COH-" + raw:
        return None
    return "GB-COH:" + raw, path


def project(release, index, counts):
    ocid = release.get("ocid", "")
    rid = release.get("id", "")
    published = stamp(release.get("date"))
    if not published:
        counts["release_invalid_date" if "date" in release else "release_missing_date"] += 1
    if (rid in {"017263-2026", "017889-2026"} or not re.fullmatch("ocds-h6vhtk-[a-f0-9]{6}", ocid)
            or ocid[-6:] in BLOCK
            or not re.fullmatch("[0-9]{6}-[0-9]{4}", rid) or not published):
        counts["excluded_release"] += 1
        return
    base = f"/releases/{index}"
    parties = unique(release.get("parties", []))
    lots = unique(release.get("tender", {}).get("lots", []))
    buyer = release.get("buyer", {}).get("id")
    if (buyer not in parties or "buyer" not in parties[buyer][1].get("roles", [])
            or not re.fullmatch("GB-PPON-[A-Z0-9-]+", buyer)):
        buyer = None
    common = dict(ocid=ocid, release=rid, published=published, buyer=buyer,
                  buyer_pointer=f"{base}/parties/{parties[buyer][0]}" if buyer else None)
    bids = release.get("bids", {}).get("details", [])
    awards = release.get("awards", [])
    contracts = defaultdict(list)
    for cid, (k, contract) in unique(release.get("contracts", [])).items():
        if contract.get("status") == "active" and token(contract.get("awardID")):
            contracts[contract["awardID"]].append((cid, k, contract))
    if not bids:
        counts["without_bid_details"] += 1
    for kind, entries, section, refs, role in (
        ("bid", bids, "bids/details", "tenderers", "tenderer"),
        ("award", awards, "awards", "suppliers", "supplier"),
    ):
        counts[kind + "_raw"] += len(entries)
        identified = unique(entries)
        counts[kind + "_ambiguous_id"] += len(entries) - len(identified)
        for key, (j, item) in identified.items():
            status = item.get("status")
            if status not in (("valid",) if kind == "bid" else ("active", "pending")):
                counts[kind + "_other_status"] += 1
                continue
            counts[kind + "_" + status] += 1
            when = stamp(item.get("date"))
            if "date" in item and not when:
                counts[kind + "_invalid_date"] += 1
                continue
            if not when:
                counts[kind + "_unknown_date"] += 1
            related = item.get("relatedLots", [])
            members = item.get(refs, [])
            if len(related) != 1 or related[0] not in lots:
                counts[kind + "_unresolved_lot"] += 1
                continue
            if len(members) != 1 or members[0].get("id") not in parties:
                counts[kind + "_unresolved_party"] += 1
                continue
            pi, party = parties[members[0]["id"]]
            identity = company(party)
            if role not in party.get("roles", []) or not identity:
                counts[kind + "_unresolved_company"] += 1
                continue
            corporate, ident = identity
            lot = related[0]
            row = dict(common, kind=kind, id=key, lot=lot, event=ocid + ":" + lot,
                       company=corporate, status=status, date=when,
                       pointer=f"{base}/{section}/{j}", identifier=f"{base}/parties/{pi}{ident}",
                       lot_pointer=f"{base}/tender/lots/{lots[lot][0]}")
            if kind == "award":
                period = item.get("contractPeriod", {})
                row.update(start=stamp(period.get("startDate")), end=stamp(period.get("endDate")),
                           contracts=[])
                for cid, k, contract in contracts.get(key, ()):
                    if "dateSigned" in contract and not stamp(contract["dateSigned"]):
                        counts["invalid_signature"] += 1
                        continue
                    cp = contract.get("period", {})
                    row["contracts"].append(dict(id=cid, signed=stamp(contract.get("dateSigned")),
                        start=stamp(cp.get("startDate")), end=stamp(cp.get("endDate")),
                        pointer=f"{base}/contracts/{k}"))
                    counts["linked_active_contracts"] += 1
            counts[kind + "_retained"] += 1
            yield row


def distinct(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def url_for(day):
    require(date.fromisoformat(day).isoformat() == day and day <= "2026-12-25")
    return f"{API}?updatedFrom={day}T00:00:00&updatedTo={day}T23:59:59&limit=100"


def check_url(url, day):
    require(url == url_for(day) or re.fullmatch(re.escape(url_for(day)) +
            r"&cursor=[a-zA-Z0-9%_+/=-]{1,1024}", url))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("unexpected redirect")


def fetch(url):
    time.sleep(2)
    try:
        response = build_opener(NoRedirect).open(url, timeout=45)
    except HTTPError as exc:
        raise RuntimeError(f"FTS HTTP {exc.code}, Retry-After {exc.headers.get('Retry-After')}") from None
    with response:
        require(response.status == 200 and response.geturl() == url)
        raw = response.read(PAGE + 1)
        require(len(raw) <= PAGE)
        return raw


def page(raw, url, day):
    pkg = json.loads(raw.decode("utf-8"), object_pairs_hook=distinct)
    require(pkg["version"] == "1.1" and isinstance(pkg["releases"], list)
            and len(pkg["releases"]) <= 100)
    nxt = pkg.get("links", {}).get("next")
    if nxt is not None:
        check_url(nxt, day)
    counts = Counter(releases=len(pkg["releases"]))
    rows = [row for i, release in enumerate(pkg["releases"]) for row in project(release, i, counts)]
    # A non-personal release fingerprint also catches valid -> cancelled changes
    # when the second delivery contributes no eligible economic records.
    guards = []
    for r in pkg['releases']:
        if (not re.fullmatch('[0-9]{6}-[0-9]{4}',r.get('id',''))
                or r['id'] in {'017263-2026','017889-2026'} or r.get('ocid','')[-6:] in BLOCK):
            continue
        state = [r.get('ocid'), r.get('date'), r.get('tag'), r.get('buyer',{}).get('id')]
        state.append([[p.get('id'), p.get('roles'), company(p)]
                      for p in r.get('parties',[]) if token(p.get('id'))])
        state.append([[lot.get('id'),lot.get('status')] for lot in r.get('tender',{}).get('lots',[])])
        for items in (r.get('bids',{}).get('details',[]),r.get('awards',[]),r.get('contracts',[])):
            state.append([[x.get(k) for k in ('id','status','date','awardID','dateSigned','relatedLots')]
                          + [[v.get('id') for v in x.get(k,[])] for k in ('tenderers','suppliers')]
                          for x in items])
        guards.append((r['id'],sha256(json.dumps(state,sort_keys=True).encode()).hexdigest()))
    return dict(format=VERSION, version=pkg["version"], url=url, next=nxt, bytes=len(raw),
                release_guards=guards,
                sha256=sha256(raw).hexdigest(), retrieved=datetime.now(timezone.utc).isoformat(),
                counts=counts, rows=rows)


def ingest(day, pages=1, *, root=None):
    """One writer. Resume at the first absent page. HTTP errors abort, never auto-retry."""
    root = ROOT if root is None else Path(root)
    require(root is not None and root.is_absolute() and not root.is_symlink())
    url = url_for(day)
    require(type(pages) is int and 1 <= pages <= 100)
    root.mkdir(mode=0o700, exist_ok=True)
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        used = sum(p.stat().st_size for p in root.iterdir())
        total = sum(json.loads(p.read_bytes())["bytes"] for p in root.glob("????-??-??-????.json"))
        counts, seen = Counter(), set()
        downloaded = 0
        for i in range(1000):
            require(url not in seen)
            seen.add(url)
            path = root / f"{day}-{i:04}.json"
            if path.exists():
                require(not path.is_symlink() and path.stat().st_size <= PAGE)
                data = json.loads(path.read_bytes(), object_pairs_hook=distinct)
                require(data["url"] == url and data["format"] == VERSION)
            else:
                if not pages:
                    break
                require(used + PAGE <= CAP and total + PAGE <= CAP
                        and shutil.disk_usage(root).free > FLOOR + PAGE)
                check_url(url, day)
                data = page(fetch(url), url, day)
                total += data["bytes"]
                encoded = json.dumps(data, separators=(",", ":"), sort_keys=True).encode()
                require(len(encoded) <= PAGE and shutil.disk_usage(root).free > FLOOR + PAGE)
                with tempfile.NamedTemporaryFile(dir=root, delete=False) as tmp:
                    tmp.write(encoded)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                os.replace(tmp.name, path)
                used += len(encoded)
                pages -= 1
            counts.update(data["counts"])
            downloaded += data["bytes"]
            url = data["next"]
            if url is None:
                break
        return dict(day=day, complete=url is None, counts=dict(counts), raw_bytes=downloaded)
