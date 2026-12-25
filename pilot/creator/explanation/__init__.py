"""Private discovery diagnostics only. No graph mutation, selection or release."""
import json
from math import isfinite

from ._facts import observations, token
from ._stream import json_line
from ._reach import VIRTUAL, check_trace, shortcuts


def _number(value):
    return type(value) is int or (type(value) is float and isfinite(value))


def _terms(controls, evaluation):
    if controls is not None:
        if (type(controls) is not dict or type(controls.get("n")) is not int
                or controls["n"] < 0 or not _number(controls.get("score"))
                or not _number(controls.get("baseline"))):
            raise ValueError("invalid control terms")
    if evaluation is not None:
        if (type(evaluation) is not dict or type(evaluation.get("reasons")) is not list
                or len(evaluation["reasons"]) > 256
                or any(not _number(evaluation.get(k)) or not 0 <= evaluation[k] <= 1
                       for k in ("change", "quality"))):
            raise ValueError("invalid evaluation terms")
        for reason in evaluation["reasons"]:
            token(reason)


def _codes(context, name):
    values = context.get(name, ())
    if type(values) not in (list, tuple) or len(values) > 64:
        raise ValueError("invalid or oversized assessment field")
    return tuple(map(token, values))


def _positive(candidate, context, evaluation, increment, facts, nodes, units, cutoff):
    """A positive G1 label must be traceable to the supplied evidence."""
    base = ("check_contract_review",)
    if (candidate.motif != "indirect_interest" or not increment or increment["delta"] != 1
            or context["reachability"]["before"]["count"] or context["missing"]
            or context.get("counterevidence_ids") not in ((), [])
            or _codes(context, "before") != base
            or _codes(context, "after") != base + ("review_indirect_interest",)
            or not _codes(context, "discriminators") or not token(context.get("alternative"))
            or evaluation["reasons"] or evaluation["quality"] != 1
            or evaluation["change"] != 1 or len(units) > 12):
        raise ValueError("unsupported positive change")
    peers = _codes(context, "peer_ids")
    if len(peers) != 2 or len(candidate.evidence) != 1:
        raise ValueError("missing peer or policy evidence")
    by_id = {f["id"]: f for f in facts}
    policy = by_id[candidate.evidence[0]]
    if ((policy["source"], policy["relation"], policy["target"]) !=
            (candidate.target, "review_policy_for", facts[2]["target"])
            or any(f["start"] >= cutoff for f in (facts[0], facts[1], policy))):
        raise ValueError("wrong policy or timing")
    kinds = {node["id"]: node["kind"] for node in nodes}
    actors = {candidate.source, *(by_id[key]["source"] for key in peers)}
    buyers = {candidate.target, *(by_id[key]["target"] for key in peers)}
    if (len(actors) != 3 or len(buyers) != 3
            or any(kinds[k] != "actor" for k in actors)
            or any(kinds[k] != "buyer" for k in buyers)
            or kinds[facts[0]["target"]] != "parent" or kinds[facts[1]["target"]] != "supplier"
            or any(by_id[key]["relation"] != candidate.relation for key in peers)):
        raise ValueError("invalid peer evidence")
    pins, reads = set(), set()
    for key in candidate.path + candidate.evidence + peers:
        fact = by_id[key]
        if fact["sha256"] in pins or reads.intersection(fact["reads"]):
            raise ValueError("dependent evidence for positive change")
        pins.add(fact["sha256"])
        reads.update(fact["reads"])


def explain(graph, candidate, *, controls=None, evaluation=None, assessment=None):
    """Explain one supplied witness without running discovery or matching."""
    _terms(controls, evaluation)
    embedded = evaluation.get("assessment") if evaluation else None
    if assessment is None:
        assessment = embedded
    if assessment is not None and type(assessment) is not dict:
        raise ValueError("invalid assessment")
    if embedded is not None and embedded != assessment:
        raise ValueError("conflicting assessments")
    context = assessment or {}
    if assessment is not None:
        for name in ("before", "after", "removed", "missing"):
            if name not in context:
                raise ValueError("incomplete assessment")
            _codes(context, name)
        if _codes(context, "before") != _codes(context, "removed"):
            raise ValueError("removal does not restore the prior inquiry")
    diagnostics = evaluation.get("diagnostics", {}) if evaluation else {}
    if type(diagnostics) is not dict:
        raise ValueError("invalid evaluation diagnostics")
    references = (_codes(diagnostics, "shorter_contract_ids") +
                  _codes(context, "peer_ids") + _codes(context, "counterevidence_ids") +
                  _codes(context, "supporting_ids"))
    nodes, path, evidence, units = observations(graph, candidate, references)
    facts = path + evidence
    if any(fact["id"] == VIRTUAL for fact in facts):
        raise ValueError("reserved virtual identifier")
    trace = context.get("reachability")
    if len(path) < 3 and evaluation and evaluation["change"] > 0:
        raise ValueError("two-hop paths are diagnostic only")
    if candidate.motif == "indirect_interest":
        if len(path) != 3 or (assessment is not None and trace is None):
            raise ValueError("expected three observed steps and a reachability trace")
        if ([step["relation"] for step in path] != ["owns_shares_in", "controls", "contracted_with"]
                or candidate.relation != "decision_role_at"
                or [step["traversal"]["from"] == step["source"] for step in path]
                != [True, True, False]):
            raise ValueError("invalid directed interest path")
    increment = check_trace(trace, candidate, facts)
    if evaluation and evaluation["change"] > 0:
        _positive(candidate, context, evaluation, increment, facts, nodes, units, graph.cutoff)
    link = dict(source=candidate.source, relation=token(candidate.relation),
                target=candidate.target, as_of=graph.cutoff)
    record = {
        "scope": "host_only_diagnostic",
        "cutoff": graph.cutoff,
        "motif": token(candidate.motif),
        "nodes": nodes,
        "path": path,
        "evidence": evidence,
        "hypothesis": {"status": "hypothetical_only", "add": link},
        "removal": {"remove": link.copy(), "observed_edges_changed": 0,
                    "inquiry_restored": True if assessment is not None else None},
        "assessment": assessment,
        "reachability_delta": increment,
        "observed_hops": len(path),
        "counterevidence": context.get("counterevidence_ids"),
        "budget": {"units": units, "distinct": len(units), "limit": 12,
                   "within_limit": len(units) <= 12, "basis": "cited_units_not_observed_opens"},
        "controls": controls,
        "evaluation": evaluation,
        "score_terms": {
            "typed_three": "Distinct ordered three-hop intermediates",
            "score_three": "Reciprocal degree mass from three-hop paths",
            "simple": "Common neighbors",
            "hub": "Sum of unique endpoint degrees",
            "random": "Seeded 48-bit priority",
            "score": "Sum of reciprocal intermediate degree products over distinct typed paths",
            "n": "Other matched dyads, excluding the reverse of this pair",
            "baseline": "Mean across exact matched peers. Unsupported when n is zero.",
            "matched": "Score minus supported baseline",
            "ranks": "Inclusive descending tie spans within the supplied pool",
        } if controls else None,
        "shortcut_cues": {
            "single_source_unit": len(units) == 1,
            "shared_source_units": sum(len(e["reads"]) for e in path + evidence) > len(units),
            "shared_source_pin": len({e["sha256"] for e in facts}) < len(facts),
            "degree_one_nodes": [n["id"] for n in nodes if n["degree"] == 1],
            "fewer_than_three_matches": controls["n"] < 3 if controls else None,
            "cited_two_step_routes": shortcuts(candidate, facts) if len(path) > 2 else None,
            "presentation_review": "unassessed",
        },
        "limits": [
            "The proposed role is a question only. The graph cannot establish an unrecorded tie.",
            "Scores describe structure and evidence checks. They cannot override missing premises.",
            "Multiple roles may share a source. Citation cost does not establish sufficiency.",
            "Trace reconciliation covers cited facts only. Graph-wide checks belong to the assessor.",
            "Null fields are unassessed. Discovery coverage and truncation belong to the run log.",
        ],
    }
    return json.loads(json_line(record, allow_tuples=True))
