"""Read-only conservation checks for a decoded private G1 report.

No graph imports or traversal. The caller authenticates source and code pins
separately. Internal consistency cannot establish authenticity or completeness.
"""
from re import fullmatch


def reconcile(report, *, expected_ranked=()):
    """Conserve aggregate counts and check ordered triples supplied independently.

    Default to an empty ranking. The caller must separately check detailed
    evidence, all other row contents and the provenance of replay settings.
    """
    def check(ok, field):
        if not ok:
            raise ValueError(field)

    def total(mapping):
        check(all(type(n) is int and n >= 0 for n in mapping.values()), "nonnegative counts")
        return sum(mapping.values())

    c, w, replay = report["counts"], report["work"], report["replay"]
    total(w)
    total({k: v for k, v in c.items() if k not in ("node_types", "edge_types", "degree_histogram")})
    total(report["contrasts"])
    check(type(report["truncated"]) is bool, "truncation flag")
    total({k: replay[k] for k in ("max_joins", "max_proposals", "minimum_peers",
                                  "maximum_reads", "seed", "limit", "top", "max_neighbors",
                                  "max_incident", "maximum_shortcut_probes")})
    check((replay["max_joins"], replay["max_proposals"], replay["minimum_peers"],
           replay["maximum_reads"], replay["seed"]) == (100000, 10000, 3, 12, 0), "settings")
    check(1 <= replay["top"] <= 20 and 1 <= replay["limit"] <= 10000, "limits")
    for field in ("snapshot_sha256", "decisions_sha256", "witnesses_sha256"):
        check(fullmatch("[0-9a-f]{64}", replay[field]), field)
    check(all(fullmatch("[0-9a-f]{64}", v) for v in replay["code"].values()), "code hashes")
    check(replay["patterns"] and replay["control_rules"] and replay["code"], "method pins")
    check(total(c["node_types"]) == c["nodes"] <= c["raw_nodes"], "nodes")
    check(total(c["edge_types"]) == c["active_edges"] <= c["raw_edges"], "edges")
    check(c["distinct_pairs"] <= c["active_edges"], "pairs")
    degrees = c["degree_histogram"]
    check(total(degrees) == c["nodes"] and all(
        type(k) is str and fullmatch("0|[1-9][0-9]*", k) and int(k) < c["nodes"]
        for k in degrees), "degree histogram")
    check(sum(int(k)*v for k, v in degrees.items()) == 2*c["distinct_pairs"], "degree sum")
    paths = w.get("motif_paths", 0)
    joins = w.get("motif_joins", 0)
    proposals = w.get("motif_proposals", 0)
    losses = {k: v for k, v in w.items() if k.startswith("motif_skipped_")}
    endpoints = sum(v for k, v in losses.items() if k.startswith("motif_skipped_endpoint_"))
    check(paths == sum(v for k, v in w.items() if k.startswith("motif_paths_")), "path classes")
    check(paths == joins + total(losses) - endpoints, "path losses")
    check(joins == proposals + endpoints + w.get("motif_blocked", 0), "join losses")
    check(joins <= 100000 and proposals <= 10000, "caps")
    retained = min(proposals, replay["limit"])
    check(w.get("witnesses", 0) == retained and
          w.get("witness_truncated", 0) == proposals - retained, "witness cap")
    check(c["witnesses"] + total(report["structural_rejections"]) == w.get("witnesses", 0),
          "screen")
    check(total(report["motifs"]) == c["witnesses"] ==
          c["triples"] + c["alternate_witnesses"], "witness classes")
    check(c["returned"] == len(report["ranked"]) == min(c["eligible"], replay["top"]), "results")
    identities = [tuple(row["candidate"][k] for k in ("source", "relation", "target"))
                  for row in report["ranked"]]
    check(len(set(identities)) == len(identities) and
          tuple(identities) == tuple(expected_ranked), "ranked identities")
    check(report["output_limited"] is (c["eligible"] > replay["top"]), "output limit")
    if report["truncated"]:
        check(not c["eligible"] and not report["ranked"], "incomplete ranking")
    else:
        # Role exclusions occur before traversal and consume no join budget.
        check(total(losses) == w.get("motif_skipped_undeclared_role", 0) and
              not any(v and "truncated" in k for k, v in w.items()),
              "unreported truncation")
        pool = report["comparisons"]
        peers = pool["peer_counts"]
        total({k: pool[k] for k in ("triples", "minimum_met")})
        check(all(type(k) is str and fullmatch("0|[1-9][0-9]*", k)
                  and int(k) < c["triples"] and v > 0 for k, v in peers.items()), "peer keys")
        check(total(peers) == pool["triples"] == c["triples"], "comparison pool")
        check(pool["minimum_met"] == sum(v for k, v in peers.items() if int(k) >= 3), "peers")
        for method in ("simple", "hub", "random", "score", "matched", "typed_two",
                       "typed_three", "score_three"):
            total({k: pool[method][k] for k in ("n", "unique")})
            n, unique = pool[method]["n"], pool[method]["unique"]
            check(0 < unique <= n if n else unique == 0, "unique values")
            missing = peers.get("0", 0) if method == "matched" else 0
            check(pool[method]["n"] == c["triples"] - missing, "score coverage")
        check(total(report["distinct_reads"]) == c["witnesses"] ==
              report["contrasts"].get("assessed", 0), "assessed")
        supported = report["contrasts"].get("supported", 0)
        check(c["eligible"] <= supported and
              supported + w.get("vetoed_witnesses", 0) == c["witnesses"], "vetoes")
    return paths, joins, proposals


def comparison_available(result):
    """Require an actual paired comparison, even for a completed enumeration."""
    if result["status"] != "complete":
        return False
    overall, audit = result["overall"], result["audit"]
    return bool(overall["total_candidates"] >= 2 and overall["recovered"]
                and audit["paired_targets"] and any(
                    row["status"] == "paired" and row["competitors"] > 0
                    for row in result["matched"]))
