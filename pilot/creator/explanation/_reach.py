"""Trace supplied reach witnesses, without searching or changing the graph."""
VIRTUAL = "@virtual"
STAGES = ("before", "after", "removed")


def check_trace(trace, candidate, facts):
    """G1 counts distinct transactions. Reference the actual contract edge ID."""
    if trace is None:
        return None
    if type(trace) is not dict or set(trace) != set(STAGES):
        raise ValueError("incomplete reachability trace")
    by_id = {step["id"]: step for step in facts}
    paths = {}
    for stage in STAGES:
        state = trace[stage]
        if type(state) is not dict or type(state.get("count")) is not int:
            raise ValueError("invalid reach count")
        rows = state.get("paths")
        if type(rows) not in (tuple, list) or len(rows) > 64:
            raise ValueError("missing or oversized reach paths")
        witnesses = set()
        for row in rows:
            if (type(row) not in (tuple, list) or len(row) != 2
                    or any(type(key) is not str or len(key) > 4096 for key in row)):
                raise ValueError("invalid authority and contract witness")
            role, contract = row
            event = by_id.get(contract)
            if not event or event["relation"] != "contracted_with":
                raise ValueError("unreferenced contract")
            if event["target"] != by_id[candidate.path[-1]]["target"]:
                raise ValueError("unrelated contract witness")
            if role == VIRTUAL:
                if (stage != "after" or candidate.relation != "decision_role_at"
                        or contract != candidate.path[-1]
                        or candidate.target != event["source"]):
                    raise ValueError("invalid hypothetical witness")
            else:
                step = by_id.get(role)
                if (not step or step["source"] != candidate.source
                        or step["relation"] not in ("decision_role_at", "delegated_decision_at")
                        or step["target"] != event["source"]):
                    raise ValueError("unreferenced decision role")
            if (role, contract) in witnesses:
                raise ValueError("duplicate reach witness")
            witnesses.add((role, contract))
        if len({contract for _, contract in witnesses}) != state["count"]:
            raise ValueError("reach count does not match distinct contract witnesses")
        paths[stage] = witnesses
    before, after, removed = (paths[k] for k in STAGES)
    if before != removed or after != before | {(VIRTUAL, candidate.path[-1])}:
        raise ValueError("observed reach witnesses changed")
    # The assessor supplies one existing witness per buyer. Check coverage
    # independently within cited facts, without expanding a neighborhood.
    supplier = by_id[candidate.path[-1]]["target"]
    mandates = {f["target"] for f in facts if f["source"] == candidate.source
                and f["relation"] in ("decision_role_at", "delegated_decision_at")}
    buyers = {f["source"] for f in facts if f["target"] == supplier
              and f["relation"] == "contracted_with"}
    covered = {by_id[contract]["source"] for _, contract in before}
    if covered != mandates & buyers or len(covered) != len(before):
        raise ValueError("incomplete or repeated cited competing route")
    added = sorted({p[1] for p in after} - {p[1] for p in before})
    return {"new_contract_ids": added, "delta": len(added), "restored": True}


def shortcuts(candidate, facts):
    """Two-step witnesses among cited records only, including reverse traversal."""
    left, right = {}, {}
    for fact in facts:
        a, b = fact["source"], fact["target"]
        for endpoint, groups in ((candidate.source, left), (candidate.target, right)):
            if endpoint in (a, b):
                groups.setdefault(b if endpoint == a else a, []).append(fact["id"])
    return [{"via": key, "first_ids": left[key], "second_ids": right[key]}
            for key in sorted(left.keys() & right.keys())]
