"""Permanently retired offline exercise. Historical implementation only."""
if __name__ == "__main__":
    if __package__:
        try:
            from investigation.retired import deny_legacy
            deny_legacy()
        except (ImportError, PermissionError):
            pass
    raise SystemExit("This exercise is permanently retired.")

from investigation.retired import deny_legacy

import argparse
import json
import re
from collections import Counter
from datetime import date

LIMIT = 12
PUBLIC_FIELDS = ("id", "title", "source")


def run(brief, documents, solver):
    """Supply only public metadata and budgeted document reads to a solver."""
    deny_legacy()
    records = {
        doc["id"]: {key: doc[key] for key in (*PUBLIC_FIELDS, "body")}
        for doc in documents
    }
    directory = [{key: doc[key] for key in PUBLIC_FIELDS} for doc in records.values()]
    seen = set()

    def read(doc_id):
        if doc_id not in records:
            raise KeyError(doc_id)
        if doc_id not in seen and len(seen) >= LIMIT:
            raise RuntimeError("document read limit reached")
        seen.add(doc_id)
        return {**records[doc_id], "remaining": LIMIT - len(seen)}

    answer = solver(brief, directory, read)
    return answer, seen.copy()


def _controller(history, paid):
    """Select the latest effective date on or before settlement, in any order."""
    latest = None
    controller = None
    for start, name in history:
        if start == "unknown":
            return None
        effective = date.fromisoformat(start)
        if effective <= paid and (latest is None or effective > latest):
            latest = effective
            controller = name
    return controller


def reference(brief, directory, read):
    """Follow the fixture's largest-supplier clue using only public documents."""
    deny_legacy()
    year = re.search(r"\b20\d{2}\b", brief).group()
    ids = {doc["title"]: doc["id"] for doc in directory}
    evidence = []

    def rows(title, pattern):
        doc_id = ids[title]
        body = read(doc_id)["body"]
        evidence.append(doc_id)
        return re.findall(pattern, body, re.MULTILINE)

    totals = Counter()
    payments = []
    for half in ("H1", "H2"):
        for day, vendor, amount in rows(
            f"Settled payments | {half} {year}",
            r"^(\d{4}-\d\d-\d\d) \| (V\d+) \| GBP (\d+)$",
        ):
            paid = date.fromisoformat(day)
            if paid.year == int(year):
                totals[vendor] += int(amount)
                payments.append((paid, vendor))

    subject, total = totals.most_common(1)[0]
    suppliers = rows(f"Supplier directory | {year}", r"^(V\d+) \| (.+) \| (R\d+)$")
    name, reg = next((name, reg) for code, name, reg in suppliers if code == subject)
    history = r"^From (\d{4}-\d\d-\d\d|unknown) \| (.+)$"
    buyer = rows(f"Buyer control history | {year}", history)
    supplier = rows(f"Supplier control history | {reg}", history)
    register = rows(f"Final disclosure register | {year}", r"^(R\d+) \| (.+)$")

    verdict = "clear"
    if (reg, name) not in register:
        for paid, vendor in payments:
            if vendor != subject:
                continue
            owners = _controller(buyer, paid), _controller(supplier, paid)
            if None in owners:
                verdict = "insufficient"
            elif owners[0] == owners[1]:
                verdict = "omitted"
                break
    return {"verdict": verdict, "supplier": name, "amount": total, "evidence": evidence}


def negative_control(brief, directory, read):
    """Abstain without investigating, providing no supporting citations."""
    deny_legacy()
    return {"verdict": "insufficient", "supplier": "", "amount": 0, "evidence": []}


def main():
    deny_legacy()
    from .cases import build
    from .grading import grade

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    success = True
    for variant in ("omitted", "clean", "explained", "unknown"):
        case = build(variant, args.seed)
        for solver in (reference, negative_control):
            answer, seen = run(case["brief"], case["documents"], solver)
            result = grade(case["truth"], seen, answer)
            print(json.dumps({"solver": solver.__name__, "reads": len(seen),
                              "passed": result["passed"], "checks": result["checks"]}))
            success &= result["passed"] == (solver is reference)
    return 0 if success else 1
