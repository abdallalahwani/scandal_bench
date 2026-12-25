"""Run offline with python -B -m examples.evidence_swap_coverage.

Fixed before scoring: predict consistent iff the by-close release exceeds
the after-close release. Compare with visible arithmetic on seeds 0 through 99.
Use the matched design of docs/pilot.md:132–134 and Sprint 1's citation,
public-field, swap and surface checks. The host alone pairs and verifies views.

This measures coverage of one fictional policy on one public demo fixture.
Equal releases cannot create an intervention and are excluded from scores.
Matching regex tokens and byte lengths still allows positional shortcuts.
No model was tested and these counts do not establish generalization or
exclude other shortcuts. Simulated discrepancies imply no real misconduct.
"""

from pathlib import Path
from tempfile import TemporaryDirectory

from examples import evidence_swap as swap
from scandalgen.demo import create
from scandalgen.planner import context
from scandalgen.support import Infeasible, guard
from scandalgen.verify import observations, prove


def positional(amounts):
    larger = amounts["Effective by close"] > amounts["Effective after close"]
    return "consistent" if larger else "misstatement"


def arithmetic(amounts):
    supported = (
        amounts["Opening designation"]
        + amounts["Additions during year"]
        - amounts["Effective by close"]
    )
    return "consistent" if supported == amounts["Designated cash at close"] else "misstatement"


def score_pair(graph, pair):
    """Score by verified verdict, independent of Sprint 1's shuffled presentation."""
    swap.check_pair(graph, pair)
    task = context(graph, "11779182", swap.RECIPE)
    profile, option = task["profile"], task["options"][0]
    scores = {"positional": {}, "arithmetic": {}}
    directions = {}
    for view in pair:
        amounts = {
            line["item"]: line["amount"] for node in view["nodes"] for line in node["lines"]
        }
        shortcut = positional(amounts.copy())
        calculation = arithmetic(amounts.copy())
        values = observations(view, profile, option)
        truth = prove(swap.RECIPE, values, option["fact"]["value"])
        directions[truth] = amounts["Effective by close"] > amounts["Effective after close"]
        scores["positional"][truth] = shortcut == truth
        scores["arithmetic"][truth] = calculation == truth
    guard(set(directions) == {"consistent", "misstatement"}, "unexpected verified verdicts")
    return directions["consistent"], scores


def audit(graph, seeds=range(100)):
    totals = {
        name: {"consistent": 0, "misstatement": 0, "both": 0}
        for name in ("positional", "arithmetic")
    }
    attempts = rejected = valid = greater = 0
    for seed in seeds:
        attempts += 1
        try:
            pair = swap.make_pair(graph, seed)
        except Infeasible as error:
            if error.args != ("ineffective swap",):
                raise
            rejected += 1
            continue
        larger, scores = score_pair(graph, pair)
        valid += 1
        greater += larger
        for name, hits in scores.items():
            totals[name]["consistent"] += hits["consistent"]
            totals[name]["misstatement"] += hits["misstatement"]
            totals[name]["both"] += hits["consistent"] and hits["misstatement"]
    return {
        "attempts": attempts,
        "equal_releases": rejected,
        "valid": valid,
        "greater": greater,
        "less": valid - greater,
        "scores": totals,
    }


def main():
    fixture = Path(__file__).resolve().parents[1] / "data/demo.json"
    with TemporaryDirectory() as directory:
        result = audit(create(Path(directory) / "demo.sqlite", fixture))
    valid = result["valid"]
    print("Fictional demo coverage, seeds 0 through 99")
    print(
        f"Attempts {result['attempts']}, rejected (equal releases) {result['equal_releases']}, "
        f"valid pairs {valid}"
    )
    print(
        f"Consistent view, by-close > after-close {result['greater']}, "
        f"by-close < after-close {result['less']}"
    )
    print("Positional rule predicts consistent exactly when by-close > after-close.")
    print("Correct/total on valid pairs only")
    for name, hits in result["scores"].items():
        print(
            f"{name}: consistent {hits['consistent']}/{valid}, "
            f"misstatement {hits['misstatement']}/{valid}, "
            f"all views {hits['consistent'] + hits['misstatement']}/{2 * valid}, "
            f"both correct {hits['both']}/{valid}"
        )
    print("One fictional policy and fixture. No model evaluation or generalization claim.")


if __name__ == "__main__":
    main()
