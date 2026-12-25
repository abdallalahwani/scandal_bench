"""Grade a supplier answer against host-resolved facts and completed reads."""

from unicodedata import normalize


_FIELDS = frozenset({"verdict", "supplier", "amount", "evidence"})
_VERDICTS = ("omitted", "clear", "insufficient")


def _supplier_key(name: str) -> str:
    # Full case folding would merge distinct spellings such as ß and ss.
    lowered = normalize("NFC", name).lower()
    return " ".join(normalize("NFC", lowered).split())


def _id_list(value: object) -> bool:
    return type(value) is list and all(type(item) is str for item in value)


def grade(truth: dict, seen_set: set[str], answer: object) -> dict:
    """Return only boolean checks. The host resolves ownership and limits reads."""
    if type(answer) is not dict or any(type(key) is not str for key in answer):
        answer = {}

    verdict = answer.get("verdict")
    supplier = answer.get("supplier")
    amount = answer.get("amount")
    evidence = answer.get("evidence")
    valid_verdict = type(verdict) is str and verdict in _VERDICTS
    valid_supplier = type(supplier) is str
    valid_amount = type(amount) is int
    valid_ids = _id_list(evidence)

    cited = set(evidence) if valid_ids else set()
    required = truth["evidence"]
    checks = {
        "schema": (
            answer.keys() == _FIELDS
            and valid_verdict
            and valid_supplier
            and valid_amount
            and valid_ids
        ),
        "verdict": valid_verdict and verdict == truth["verdict"],
        "supplier": valid_supplier and _supplier_key(supplier) == _supplier_key(truth["supplier"]),
        "amount": valid_amount and amount == truth["amount"],
        "evidence": (
            valid_ids
            and len(cited) == len(evidence)
            and _id_list(required)
            and cited == set(required)
            and cited <= seen_set
        ),
    }
    return {"passed": all(checks.values()), "checks": checks}
