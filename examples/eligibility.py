"""Count eligible firms or emit one JSON line per screened company."""

import argparse
import json
from collections import Counter

from scandalgen import Graph, Infeasible, planner


def outcomes(graph):
    """Yield one decision per candidate in company number order, considering all filings."""
    anchors = {recipe.anchor for recipe in planner.catalogue().values()}

    def has_anchor(facts):
        return any(fact["tag"].split(":")[-1] in anchors for fact in json.loads(facts))

    predicates = " OR ".join("facts LIKE ?" for _ in anchors) or "0"
    patterns = [f"%{anchor}%" for anchor in sorted(anchors)]
    with graph.connect() as db:
        # Prefilter before parsing JSON, then require an exact local tag as in planner.context.
        db.create_function("has_anchor", 1, has_anchor)
        rows = db.execute(
            f"SELECT DISTINCT company FROM filing WHERE ({predicates}) AND has_anchor(facts) "
            "ORDER BY company",
            patterns,
        )
        for (company,) in rows:
            company = str(company)
            try:
                # A space keeps the request distinct from any installed recipe ID.
                opts = planner.context(graph, company, "screen all")["options"]
            except Infeasible as error:
                reason = str(error).strip() or "infeasible"
                yield dict(company=company, eligible=False, reason=reason)
            else:
                recipes = sorted({o["recipe"]["id"] for o in opts})
                yield dict(company=company, eligible=True, recipes=recipes)


def count(graph):
    """Count screened companies once each. Recipe counts can overlap."""
    by_recipe = Counter()
    exclusions = Counter()
    candidates = eligible = 0
    for outcome in outcomes(graph):
        candidates += 1
        if outcome["eligible"]:
            by_recipe.update(outcome["recipes"])
            eligible += 1
        else:
            exclusions[outcome["reason"]] += 1
    return dict(
        base=graph.id,
        candidates=candidates,
        eligible=eligible,
        exclusions=exclusions,
        recipes=by_recipe,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph")
    parser.add_argument("--outcomes", action="store_true", help="emit per-company JSON Lines")
    args = parser.parse_args()
    graph = Graph(args.graph)
    if args.outcomes:
        for outcome in outcomes(graph):
            print(json.dumps(outcome))
    else:
        print(json.dumps(count(graph), indent=2))
