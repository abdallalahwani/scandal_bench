"""Reproduce the shortcut audit without model calls. Run from the repository root."""
if not __package__:
    raise PermissionError("Retired standalone launcher")
try:
    from pilot.harbor.authority import deny_unbound
except ImportError as exc:
    raise PermissionError("Legacy authority unavailable") from exc
import json
import re
from collections import Counter

from .export import scenario, VARIANTS


def shortcut(brief, directory, read):
    """Consume six IDs, deliberately ignore buyer ownership and all payment dates."""
    deny_unbound("legacy")
    ids = {d["title"]: d["id"] for d in directory}
    evidence = []

    def get(title):
        evidence.append(ids[title])
        return read(ids[title])["body"]

    totals = Counter()
    for half in ("H1", "H2"):
        ledger = get(f"Settled payments | {half} 2025")
        for code, amount in re.findall(r"(V\d+) \| GBP (\d+)", ledger):
            totals[code] += int(amount)
    code, amount = totals.most_common(1)[0]
    supplier, reg = re.search(rf"^{code} \| (.+) \| (R\d+)$",
                              get("Supplier directory | 2025"), re.M).groups()
    get("Buyer control history | 2025")  # fetch and discard
    changes = get(f"Supplier control history | {reg}")
    last = re.findall(r"^From (\S+)", changes, re.M)[-1]
    listed = reg in get("Final disclosure register | 2025")
    if listed:
        verdict = "clear"
    elif last == "unknown":
        verdict = "insufficient"
    else:
        verdict = "clear" if last >= "2025-11-20" else "omitted"
    return dict(supplier=supplier, amount=amount, evidence=evidence, verdict=verdict)


def score(case, solver):
    deny_unbound("legacy")
    from investigation.baselines import run
    from investigation.grading import grade
    guess, seen = run(case["brief"], case["documents"], solver)
    return grade(case["truth"], seen, guess)["passed"]


def audit(n=250):
    deny_unbound("legacy")
    from investigation.baselines import reference, negative_control
    counts = {f.__name__: Counter() for f in (shortcut, reference, negative_control)}
    for seed in range(n):
        cases = [scenario(seed, variant) for variant in VARIANTS]
        for f in (shortcut, reference, negative_control):
            outcomes = [score(case, f) for case in cases]
            counts[f.__name__].update(original=sum(outcomes[:4]), timing=sum(outcomes[4:6]), identity=sum(outcomes[6:]),
                                       timing_pairs=int(all(outcomes[4:6])), identity_pairs=int(all(outcomes[6:])),
                                       original_sets=int(all(outcomes[:4])))
    return {"seeds": [0, n-1], "denominators": dict(original=4*n, timing=2*n, identity=2*n, identity_pairs=n,
             timing_pairs=n, original_sets=n), "passed": counts}


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
