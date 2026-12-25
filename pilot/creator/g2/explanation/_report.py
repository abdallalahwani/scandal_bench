"""Private plain-text presentation, backed by the same structured record."""
import json

from ._text import MAX_BYTES, bounded, quote


def _names(values):
    return ", ".join(map(quote, values)) or "none supplied"


def _arrow(row):
    return (quote(row["source"]) + " --" + quote(row["relation"])
            + "--> " + quote(row["target"]))


def _lines(record):
    yield "PRIVATE  /  RESEARCH SIMULATION  /  HOST REVIEW ONLY"
    yield f'{record["status"]}   |   {quote(record["label"])}   |   as of {record["cutoff"]}'
    yield "No conclusion about actual conduct or unrecorded relationships."
    yield ""
    yield "Entities"
    for key, node in record["nodes"].items():
        yield (f'  {quote(key)}  {quote(node["kind"])}   |   canonical {quote(node["canonical"])}'
               f'   |   degree {node["degree"]}')
    yield ""
    yield "Observed evidence"
    if any(f["relation"] == "supplier_of" for f in record["facts"]):
        yield "  Active awards alone establish neither signature nor a separate bid."
    if any(f["relation"] == "contracted_with" for f in record["facts"]):
        yield "  A signed contract alone cannot establish a separate bid or performance."
    yield "  Observation windows alone cannot establish a role at an earlier event."
    for step in record["facts"]:
        yield f'  {quote(step["id"])}  [{", ".join(step["roles"])}]  {_arrow(step)}'
        if "traversal" in step:
            a, b = step["traversal"]
            yield f'    Walk {quote(a)} to {quote(b)}'
        yield (f'    Observation window {step["start"]} through {step["end"] or "open"}'
               f'   |   public by {step["published"]}   |   {quote(step["family"])}')
        yield f'    Units {_names(step["reads"])}'
        yield f'    SHA-256 {step["sha256"]}   |   {quote(step["locator"])}'
        if step["open_evidence"]:
            yield f'    Open interval supported by {quote(step["open_evidence"])}'
    yield ""
    yield "Hypothetical change only"
    yield "  + " + _arrow(record["diff"]["add"])
    yield "  - " + _arrow(record["diff"]["remove"]) + "  (undo only the virtual link)"
    window = record["diff"]["add"]["event_window"]
    yield "  Event window   " + (" through ".join(window) if window else "unverified")
    yield "  The source inventory is unchanged."
    yield ""
    yield "Trace"
    for stage in ("before", "after", "removed"):
        codes = record["inquiry"][stage]
        yield f'  {stage.capitalize()}   {_names(codes)}'
        if record["reachability"]:
            state = record["reachability"][stage]
            yield f'    Reach witnesses   {state["count"]}'
            for path in state["paths"]:
                yield "    " + " / ".join(map(quote, path))
    if not record["reachability"]:
        yield "  Reachability was not assessed."
    yield ""
    yield "Review"
    yield "  Rejection reasons   " + _names(record["reasons"])
    yield "  Missing evidence   " + _names(record["missing"])
    yield "  Contrary observations   " + _names(record["counterevidence_ids"])
    yield "  Historical observations   " + _names(record["historical_ids"])
    alt = record["alternative"]
    yield "  Alternative   " + (quote(alt) if alt else "not assessed")
    yield "  Distinguishing tests   " + _names(record["discriminators"])
    yield ""
    budget = record["budget"]
    yield (f'Prospective cost   {budget["distinct"]} / {budget["limit"]} distinct cited units'
           + ("" if budget["within_limit"] else "   OVER LIMIT"))
    yield "  " + _names(budget["units"])
    yield "  Missing evidence may require additional reads."
    cues = record["shortcut_cues"]
    yield "Shortcut checks"
    yield "  Degree-one nodes   " + _names(cues["degree_one"])
    yield "  Shared units   " + _names(cues["shared_units"])
    yield (f'  Distinct source pins   {cues["distinct_pins"]}'
           f'   |   publisher families   {cues["distinct_families"]}')
    yield "  Outside observation window   " + _names(cues["outside_window"])
    yield "  Source counts do not establish independent support."
    ctrl = record["controls"]
    yield ""
    yield "Structural comparison"
    yield (f'  Score {ctrl["score"]}   |   common neighbors {ctrl["simple"]}'
           f'   |   hub {ctrl["hub"]}   |   random priority {ctrl["random"]}')
    yield f'  Matched peer dyads   {ctrl["n"]}'
    if ctrl["n"]:
        yield f'  Baseline {ctrl["baseline"]}   |   margin {ctrl["matched"]}'
    else:
        yield "  No supported matched comparison."
    if "ranks" in ctrl:
        ranks = ctrl["ranks"]
        yield "  Rank spans   " + quote(ranks if isinstance(ranks, str) else json.dumps(ranks, sort_keys=True))
    yield "  Structural scores cannot resolve missing evidence or override a veto."


def render(record):
    return bounded(_lines(record))


def _summary(receipt):
    truncated = receipt.get("truncated")
    eligible = receipt.get("counts", {}).get("eligible")
    ranked = receipt.get("ranked", [])
    rejected = receipt.get("near_misses", [])
    for rows in (ranked, rejected):
        if type(rows) is not list or len(rows) > 20:
            raise ValueError("expected at most 20 retained witnesses per section")
    if eligible is not None and (type(eligible) is not int or eligible < len(ranked)):
        raise ValueError("inconsistent eligibility count")
    yield "G2   /   PRIVATE HOST SHORTLIST   /   RESEARCH SIMULATION"
    yield "Review aid only. No case selection or finding about conduct."
    if truncated is not False or eligible is None:
        if ranked:
            raise ValueError("incomplete discovery cannot supply ranked results")
        yield "Incomplete or unknown coverage. No conclusion about matches."
    elif eligible:
        yield f"{eligible} qualifying proposals in the assessed pool. Showing {len(ranked)}."
    else:
        yield "No qualifying proposal in the assessed pool. Unobserved relationships remain unknown."
    yield "Order and ties follow the discovery receipt. Read costs apply per witness."
    yield "Rejected examples are diagnostic only. Fewer vetoes do not establish credibility."
    vetoes = receipt.get("vetoes", {})
    if type(vetoes) is not dict or len(vetoes) > 512:
        raise ValueError("invalid veto summary")
    for key, count in sorted(vetoes.items()):
        if type(count) is not int or count < 0:
            raise ValueError("invalid veto count")
        yield f"  {quote(key)}  {count}"
    for label, rows, veto in (("Ranked paths", ranked, False), ("Rejected paths", rejected, True)):
        if not rows:
            continue
        yield ""
        yield label
        for number, row in enumerate(rows, 1):
            record = row["explanation"]
            expected = "Rejected" if veto else "For private review"
            reasons = record.get("reasons")
            if (record.get("scope") != "host_only" or record.get("status") != expected
                    or type(reasons) is not list or bool(reasons) != veto
                    or any(type(r) is not str or not r.strip() for r in reasons)):
                raise ValueError("inconsistent shortlist section")
            yield ""
            yield f"— {number} —"
            yield from _lines(record)
    if not ranked and not rejected:
        yield "No example was supplied. Consult the receipt for exclusion and coverage counts."


def shortlist(receipt):
    """One bounded report from the retained rows only. Never rescan the inventory."""
    return bounded(_summary(receipt), max_bytes=40 * MAX_BYTES + 65536)
