"""Run from the repository root with python -B -m examples.evidence_swap.

Offline fictional fixture check inspired by docs/pilot.md, lines 132–134.
Starting from a generated consistent overlay, exchange the two release amounts
in one register. This extra overlay is outside F's standard triplet and replay.
Only the temporary demo database supplies public context. No misconduct is implied.

Give an investigator only one applied view. Pairing, generation and checks are
host-side. The CLI prints aggregate checks only. Matching covers canonical reader
JSON, regex tokens and decimal runs, not arbitrary tokenizers, positional cues,
memorization or all shortcuts. Two public examples of one policy give no model
performance estimate, generalization result or evidence for a 90/100 target.
"""

import re
from collections import Counter
from copy import deepcopy
from pathlib import Path
from secrets import SystemRandom
from tempfile import TemporaryDirectory

from scandalgen import F
from scandalgen.demo import create
from scandalgen.graph import NOTICE
from scandalgen.planner import context, offline
from scandalgen.support import encode, guard
from scandalgen.verify import check_structure, observations, prove

REGISTER = "Release register"
RECIPE = {
    "id": "designation_split",
    "description": "Designated cash remaining at close",
    "anchor": "CashBankOnHand",
    "policy": (
        "Designated cash at close equals the opening designation plus additions "
        "less releases effective by close. No other changes occurred."
    ),
    "ranges": {
        "opening": [550, 1200],
        "added": [390, 900],
        "early": [100, 300],
        "late": [100, 300],
    },
    "rows": [
        ["Opening schedule", "Opening designation", {"opening": 1}, 2],
        ["Additions schedule", "Additions during year", {"added": 1}, 3],
        [REGISTER, "Effective by close", {"early": 1}, 10],
        [REGISTER, "Effective after close", {"late": 1}, 10],
    ],
    "claim": [
        "Treasury return", "Designated cash at close",
        {"opening": 1, "added": 1, "early": -1}, 25,
    ],
    "pivots": ["early"],
    "direction": "over",
}


def swap(view):
    other = deepcopy(view)
    (register,) = (n for n in other["nodes"] if n["title"] == REGISTER)
    a, b = register["lines"]
    guard(a["amount"] != b["amount"], "ineffective swap")
    a["amount"], b["amount"] = b["amount"], a["amount"]
    return other


def make_pair(graph, seed):
    case = F(graph, "11779182", RECIPE, seed=seed, provider=offline)
    original = case.payload["views"]["consistent"]
    pair = [original, swap(original)]
    SystemRandom().shuffle(pair)
    return pair


def shortcuts(view):
    wire = encode(view)
    return (
        len(wire.encode()),
        Counter(re.findall(r"\w+|[^\w\s]", wire)),
        Counter(re.findall(r"\d+", wire)),
        [len(encode(node).encode()) for node in view["nodes"]],
        [len(encode(row).encode()) for node in view["nodes"] for row in node["lines"]],
    )


def reconcile(reader):
    """Hand calculation using only schedules reachable from the reader root."""
    root = reader.view["root"]
    citations = {}
    for edge in reader.edges(root):
        if edge["kind"] == "has_supplement":
            node = reader.node(edge["to"])
            for line in node["lines"]:
                item = line["item"]
                guard(item not in citations and type(line["amount"]) is int, "invalid line")
                citations[item] = (node["id"], line["amount"])

    def amount(item):
        return citations[item][1]

    supported = (
        amount("Opening designation")
        + amount("Additions during year")
        - amount("Effective by close")
    )
    matches = supported == amount("Designated cash at close")
    return ("consistent" if matches else "misstatement"), citations


def check_answer(graph, view, answer):
    """Independently bind each citation to its visible line and prove the verdict."""
    verdict, citations = answer
    task = context(graph, "11779182", RECIPE)
    profile, option = task["profile"], task["options"][0]
    check_structure(profile, option, view)
    values = observations(view, profile, option)
    rows = RECIPE["rows"] + [RECIPE["claim"]]
    guard(set(citations) == {row[1] for row in rows}, "missing or extra citations")
    reader = graph.apply(view)
    for (title, item, _, _), value in zip(rows, values, strict=True):
        key, quoted = citations[item]
        guard(type(quoted) is int and quoted == value, "wrong cited amount")
        guard(key in {node["id"] for node in view["nodes"]}, "unknown citation")
        node = reader.node(key)
        guard(
            node.get("title") == title and {"item": item, "amount": quoted} in node["lines"],
            "wrong cited schedule",
        )
    balance = option["fact"]["value"]
    guard(prove(RECIPE, values, balance) == verdict, "wrong verdict")
    guard(prove(RECIPE, values, balance, REGISTER) == "insufficient", "dispensable register")


def check_public_fields(view):
    """Pairwise equality alone cannot detect private fields shared by both views."""
    guard(set(view) == {"notice", "base", "root", "nodes", "edges"}, "unexpected view fields")
    guard(view["notice"] == NOTICE, "invalid simulation notice")
    for node in view["nodes"]:
        fields = {"id", "kind", "title", "as_of", "prepared", "currency", "lines"}
        if node["title"] == RECIPE["claim"][0]:
            fields.update({"policy", "basis"})
        guard(set(node) == fields and node["kind"] == "schedule", "invalid schedule fields")
        guard(re.fullmatch(r"S:[0-9a-f]{24}", node["id"]), "invalid schedule ID")
        for line in node["lines"]:
            guard(set(line) == {"item", "amount"}, "unexpected line fields")
    for edge in view["edges"]:
        guard(set(edge) == {"from", "kind", "to"}, "unexpected edge fields")


def check_pair(graph, pair):
    first, second = pair
    check_public_fields(first)
    check_public_fields(second)
    guard(encode(swap(first)) == encode(second), "unexpected changes outside swap")
    guard(shortcuts(first) == shortcuts(second), "shortcut mismatch")
    verdicts = set()
    for view in pair:
        answer = reconcile(graph.apply(view))
        check_answer(graph, view, answer)
        verdicts.add(answer[0])
    guard(verdicts == {"consistent", "misstatement"}, "expected opposite verdicts")


def main():
    fixture = Path(__file__).resolve().parents[1] / "data/demo.json"
    with TemporaryDirectory() as directory:
        graph = create(Path(directory) / "demo.sqlite", fixture)
        # Include both directions of the timing change.
        for seed in (1, 11):
            check_pair(graph, make_pair(graph, seed))
    print("Fictional fixture checks passed for 2 matched pairs.")


if __name__ == "__main__":
    main()
