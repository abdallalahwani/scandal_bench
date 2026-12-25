"""Offline black-box checks for fictional supplier investigations."""

import re
import unittest
from collections import Counter
from copy import deepcopy
from datetime import date, timedelta


VARIANTS = ("omitted", "clean", "explained", "unknown")
VERDICTS = ("omitted", "clear", "clear", "insufficient")
SEEDS = (42, *range(24))


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def generate(variant, **kwargs):
    from investigation.cases import build

    case = deepcopy(build(variant, **kwargs))
    require(set(case) == {"brief", "documents", "truth"})
    return case["brief"], case["documents"], case["truth"]


def metadata(documents):
    return [tuple(doc[k] for k in ("id", "title", "source")) for doc in documents]


class SupplierValidityTests(unittest.TestCase):
    # Use boolean assertions with static messages so failures never diff cases.
    def test_contract(self):
        for seed in SEEDS:
            for variant, verdict in zip(VARIANTS, VERDICTS, strict=True):
                brief, docs, truth = generate(variant, seed=seed)
                self.assertTrue(nonempty(brief), "Invalid brief")
                self.assertTrue(isinstance(docs, list) and bool(docs), "Invalid documents")
                ids = set()
                for doc in docs:
                    self.assertTrue(set(doc) == {"id", "title", "source", "body"})
                    self.assertTrue(
                        all(nonempty(doc[k]) for k in ("id", "title", "source", "body")),
                        "Missing document text",
                    )
                    key = doc["id"]
                    self.assertFalse(key in ids, "Repeated document ID")
                    ids.add(key)
                    tokens = re.findall(r"[a-z]+", key.lower())
                    self.assertTrue(
                        set(tokens).isdisjoint(VARIANTS + VERDICTS + ("answer", "evidence", "decoy")),
                        "Document ID reveals a private label",
                    )
                self.assertTrue(truth["verdict"] == verdict, "Unexpected verdict")
                self.assertTrue(nonempty(truth["supplier"]), "Invalid supplier")
                amount = truth["amount"]
                self.assertTrue(type(amount) is int and amount >= 0, "Invalid payment total")
                self.assertTrue(nonempty(truth["explanation"]), "Missing explanation")
                refs = truth["evidence"]
                self.assertTrue(
                    isinstance(refs, list) and 0 < len(refs) <= 12
                    and all(nonempty(ref) and ref in ids for ref in refs)
                    and len(set(refs)) == len(refs),
                    "Invalid or unreachable evidence references",
                )

    def test_repeatable(self):
        for variant in VARIANTS:
            self.assertTrue(
                generate(variant) == generate(variant, seed=42), "Unexpected default seed"
            )
            cases = [generate(variant, seed=seed) for seed in SEEDS]
            for seed, previous in zip(SEEDS, cases, strict=True):
                self.assertTrue(
                    previous == generate(variant, seed=seed), "Case changed on replay"
                )

    def test_public_index_does_not_distinguish_variants(self):
        for seed in SEEDS:
            brief, docs, _ = generate(VARIANTS[0], seed=seed)
            index = metadata(docs)
            seen = [docs]
            for variant in VARIANTS[1:]:
                other_brief, other_docs, _ = generate(variant, seed=seed)
                self.assertTrue(brief == other_brief, "Brief varies by variant")
                self.assertTrue(index == metadata(other_docs), "Ordered public index varies")
                self.assertTrue(other_docs not in seen, "Indistinguishable public cases")
                seen.append(other_docs)

    def test_required_documents_move_across_seeds(self):
        for variant in VARIANTS:
            positions = []
            identifiers = []
            for seed in SEEDS:
                _, docs, truth = generate(variant, seed=seed)
                refs = truth["evidence"]
                self.assertTrue(isinstance(refs, list), "Missing evidence list")
                identifiers.append(set(refs))
                positions.append({i for i, doc in enumerate(docs) if doc["id"] in refs})
            self.assertFalse(set.intersection(*identifiers), "Fixed evidence ID")
            self.assertFalse(set.intersection(*positions), "Fixed evidence position")

    def test_public_solution(self):
        expected = {
            "omitted": ({True}, False),
            "clean": ({False}, False),
            "explained": ({True}, True),
            "unknown": ({True, False}, False),
        }
        for seed in SEEDS:
            identities = set()
            for variant, obligation in expected.items():
                brief, docs, truth = generate(variant, seed=seed)
                solution, facts, _ = solve(brief, docs)
                self.assertTrue(facts == obligation, "Incorrect disclosure scenario")
                key = truth["supplier"], truth["amount"], truth["verdict"], set(truth["evidence"])
                self.assertTrue(solution == key, "Required citations or conclusion disagree with key")
                identities.add(solution[:2])
            self.assertEqual(len(identities), 1, "Payment target changed across controls")

    def test_no_fixed_shortcuts(self):
        sizes = {}
        for variant in VARIANTS:
            profiles = []
            isolated_count = 0
            for seed in SEEDS:
                brief, docs, _ = generate(variant, seed=seed)
                _, _, (features, size, isolated) = solve(brief, docs, audit=True)
                profiles.append(features)
                isolated_count += isolated
                sizes.setdefault(variant, set()).add(size)
            self.assertLess(isolated_count, len(SEEDS), "Decoys isolate the supplier")
            for feature in zip(*profiles, strict=True):
                self.assertGreater(len(set(feature)), 1, "Invariant supplier cue")
        for variant, counts in sizes.items():
            others = set().union(*(v for k, v in sizes.items() if k != variant))
            self.assertTrue(counts <= others, "Register size identifies variant")

    def test_control_history_shortcuts(self):
        # Separate audit path: six solution reads plus the other supplier histories.
        for variant in VARIANTS:
            for seed in SEEDS:
                brief, docs, _ = generate(variant, seed=seed)
                solution, _, _ = solve(brief, docs)
                archives = [d for d in docs if d["title"].startswith("Supplier control history | ")]
                self.assertLessEqual(len(solution[-1] | {d["id"] for d in archives}), 12)
                signatures = Counter()
                for doc in archives:
                    number = doc["title"].split(" | ")[1]
                    lines = doc["body"].splitlines()
                    self.assertTrue(lines[0].startswith(number + " /"))
                    heading = tuple(line.replace(number, "#") for line in lines
                                    if not line.startswith("From "))
                    records = changes(lines)
                    self.assertEqual(len(records), 2, "Incomplete control history")
                    opening, transfer = records
                    self.assertTrue(date.fromisoformat(opening[0]).year < 2025)
                    self.assertTrue(transfer[0] == "unknown" or
                                    date.fromisoformat(transfer[0]).year == 2025)
                    self.assertTrue(opening[1] != transfer[1])
                    signatures[heading, tuple(opening), transfer[1], transfer[0] == "unknown"] += 1
                # Each history has peers, including the records without a transfer date.
                self.assertTrue(min(signatures.values()) >= 2, "Unique history template")

    def test_transfer_boundary(self):
        # Move a fictional transfer to the final settlement, then one day later.
        for seed in SEEDS:
            brief, docs, _ = generate("clean", seed=seed)
            solution, _, (profile, _, _) = solve(brief, docs, audit=True)
            final = max(profile[4])  # Second-half settlement dates.
            (history,) = [d for d in docs if d["id"] in solution[-1]
                          and d["title"].startswith("Supplier control history | ")]
            stamp = changes(history["body"].splitlines())[-1][0]
            self.assertTrue(date.fromisoformat(stamp) > final)
            original = history["body"]
            for offset in (0, 1):
                history["body"] = original.replace(stamp, str(final + timedelta(days=offset)))
                answer, (required, _), _ = solve(brief, docs)
                self.assertTrue(answer[:2] == solution[:2])
                self.assertTrue(required == {offset == 0}, "Wrong transfer boundary")


    def test_reject_shortened_decoys(self):
        for kind, cue in (
            ("Purchase orders", "framework ceiling"),
            ("Open invoices", "No funds released"),
            ("Settled payments | December", "2024-12-"),
            ("Supplier directory | 2024", "remittance address"),
            ("Control review", "deferred"),
            ("Provisional disclosure", "working copy"),
        ):
            brief, docs, _ = generate("clean")
            (doc,) = [d for d in docs if d["title"].startswith(kind)]
            identifier = re.search(r"\b[VR]\d+\b", doc["body"])[0]
            doc["body"] = f"{identifier} {cue}"
            with self.assertRaises(AssertionError):
                solve(brief, docs, audit=True)

    def test_reject_extra_transfer_fields(self):
        for variant in ("clean", "unknown"):
            _, docs, _ = generate(variant)
            for doc in docs:
                if doc["title"].startswith("Supplier control history | "):
                    lines = doc["body"].splitlines()
                    i = max(i for i, line in enumerate(lines) if line.startswith("From "))
                    lines[i] += " | extra"
                    with self.assertRaises(AssertionError):
                        changes(lines)


def changes(lines):
    rows = [line[5:].split(" | ") for line in lines if line.startswith("From ")]
    require(all(len(row) == 2 and all(part.strip() and "|" not in part for part in row)
                for row in rows))
    return rows


def check_decoys(read, year, vendors):
    # Require a complete out-of-scope event tied to one directory entry.
    patterns = {
        f"Purchase orders | {year} renewals":
            rf"{{code}} / GBP [1-9]\d* framework ceiling for {year + 1} deliveries\. No minimum spend\.",
        f"Open invoices | December {year}":
            r"{code} / GBP [1-9]\d* for .+\. Awaiting inspection\. No funds released\.",
        f"Settled payments | December {year - 1}":
            rf"Last bank run before year end\. {year - 1}-12-(?:0[1-9]|[12]\d|3[01]) "
            r"\| {code} \| GBP [1-9]\d*",
        f"Supplier directory | {year - 1} amendments":
            r"{name} changed its remittance address on \d+ November\. Retain code {code}\.",
        f"Control review | January {year + 1}":
            r"Shareholder review for {number} deferred to February pending a new board appointment\.",
        f"Provisional disclosure register | {year}":
            r"June working copy for discussion only\. {number} \| {name}",
    }
    bodies = []
    for title, pattern in patterns.items():
        body = " ".join(read(title))
        require(any(
            re.fullmatch(pattern.format(code=re.escape(code), name=re.escape(name),
                                        number=re.escape(number)), body)
            for code, (name, number) in vendors.items()
        ))
        bodies.append(body)
    return " ".join(bodies)


def require(condition):
    if not condition:
        raise AssertionError("Public evidence failed a validity condition")


def solve(brief, documents, audit=False):
    # Only the public index is free. Open bodies by title, tracking distinct reads.
    index = {doc["title"]: doc for doc in documents}
    require(len(index) == len(documents))
    reads = set()

    def read(title):
        doc = index[title]
        reads.add(doc["id"])
        require(len(reads) <= 12)
        return doc["body"].splitlines()

    text = " ".join(brief.split())
    buyer, period = re.search(r"reviewing (.+?) for the calendar year (\d{4})", text).groups()
    year = int(period)
    for clause in (
        "paid the most in total settled GBP across both halves",
        "including payments made before any change of control",
        "Exclude orders and unpaid bills",
        "must appear once in the final annual disclosure register if buyer and supplier had "
        "the same controlling company on any settlement date",
        "takes effect at the start of the stated day and lasts until the next change",
        "Report an omission if a required entry is absent",
        "Report clear if no entry was required or the entry is present",
        "Use insufficient if the records cannot establish whether there was an omission",
        "Cite both settlement lists, the supplier directory, both relevant control histories "
        "and the final register",
    ):
        require(clause in text)
    totals = Counter()
    halves = []
    for half in (1, 2):
        lines = read(f"Settled payments | H{half} {year}")
        require("Complete" in lines[0] and lines[1] == "Settlement date | Vendor | Amount")
        rows = []
        for line in lines[2:]:
            stamp, vendor, amount = line.split(" | ")
            day = date.fromisoformat(stamp)
            require(day.year == year and (day.month <= 6) == (half == 1))
            value = int(re.fullmatch(r"GBP (\d+)", amount)[1])
            totals[vendor] += value
            rows.append((day, vendor, value))
        halves.append(rows)
    (target, total), (_, runner_up) = totals.most_common(2)
    require(total > runner_up)
    dates = []
    profile = []
    for rows in halves:
        selected = [(i, d, v) for i, (d, k, v) in enumerate(rows) if k == target]
        dates.extend(d for _, d, _ in selected)
        profile.extend((tuple(i for i, _, _ in selected), tuple(d for _, d, _ in selected),
                        tuple(sum(x > v for _, _, x in rows) for _, _, v in selected)))
    directory = read(f"Supplier directory | {year}")
    vendors = {}
    for line in directory[1:]:
        key, name, number = line.split(" | ")
        require(key not in vendors)
        vendors[key] = (name, number)
    require(totals.keys() <= vendors.keys())
    require(len({r for _, r in vendors.values()}) == len(vendors))
    supplier, registration = vendors[target]
    require(all(token not in text for token in (supplier, registration, target, str(total))))
    require(all(supplier not in heading and str(total) not in heading
                for fields in metadata(documents) for heading in fields))
    profile.extend((supplier, target, registration, list(vendors).index(target)))
    buyer_lines = read(f"Buyer control history | {year}")
    history = read(f"Supplier control history | {registration}")
    require(buyer_lines[0].startswith(buyer + " /") and history[0].startswith(registration + " /"))
    # The year-end link is deliberately uninformative about payment-day control.
    require(changes(buyer_lines)[-1][1] == changes(history)[-1][1])
    archives = [title for title in index if title.startswith("Supplier control history | ")]
    require(set(archives) == {f"Supplier control history | {r}" for _, r in vendors.values()})
    profile.extend((archives.index(f"Supplier control history | {registration}"),
                    sorted(r for _, r in vendors.values()).index(registration)))
    register = read(f"Final disclosure register | {year}")
    require(register[0].startswith(f"{buyer} / complete signed list for {year}"))
    entries = [tuple(line.split(" | ")) for line in register[2:]]
    require(len(set(entries)) == len(entries))
    require(all((num == registration) == (name == supplier) for num, name in entries))
    listed = (registration, supplier) in entries

    # Unknown dates permit each effective day consistent with certified endpoints.
    def timelines(lines):
        records = changes(lines)
        possible = [None]
        if any(day == "unknown" for day, _ in records):
            require(f"Transfer confirmed during {year}" in lines[-1])
            possible = [date(year, 1, 1) + timedelta(days=i) for i in range(
                1, date(year, 12, 31).timetuple().tm_yday)]
        for effective in possible:
            events = [(effective if day == "unknown" else date.fromisoformat(day), owner)
                      for day, owner in records]
            require(len(set(day for day, _ in events)) == len(events))
            yield tuple(max(pair for pair in events if pair[0] <= d)[1] for d in dates)

    obligations = {
        any(a == b for a, b in zip(left, right, strict=True))
        for left in timelines(buyer_lines) for right in timelines(history)
    }
    if listed or obligations == {False}:
        verdict = "clear"
    elif obligations == {True}:
        verdict = "omitted"
    else:
        verdict = "insufficient"
    solution = supplier, total, verdict, reads.copy()

    # Only after solving, check whether unrelated documents give away the target.
    diagnostic = None
    if audit:
        decoys = check_decoys(read, year, vendors)
        unmentioned = {
            key for key, (name, number) in vendors.items()
            if all(token not in decoys for token in (key, name, number))
        }
        diagnostic = profile, len(entries), unmentioned == {target}
    return solution, (obligations, listed), diagnostic
