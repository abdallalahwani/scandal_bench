"""Independent SQL counts. No expansion of pairs of event participants."""
from collections import Counter

from .evidence import require


def populations(db):
    """Count unique company IDs, never roles or lot rows as additional companies."""
    query = """
    WITH procurement(id) AS (
      SELECT source FROM edges WHERE relation IN ('bid_for','supplier_of')
      UNION SELECT target FROM edges WHERE relation='contracted_with'
    ), control(parent,child) AS (
      SELECT DISTINCT source,target FROM edges WHERE relation='controls'
    ), crossing AS (
      SELECT parent,child FROM control JOIN procurement ON child=id
    )
    SELECT
      (SELECT count(*) FROM nodes WHERE kind='company' AND degree>0),
      (SELECT count(*) FROM nodes WHERE kind='company' AND degree=0),
      (SELECT count(*) FROM procurement),
      (SELECT count(*) FROM control),
      (SELECT count(*) FROM crossing),
      (SELECT count(DISTINCT child) FROM crossing),
      (SELECT count(DISTINCT parent) FROM crossing),
      (SELECT count(*) FROM (SELECT parent FROM crossing UNION SELECT child FROM crossing))
    """
    fields = ("connected_companies", "isolated_companies", "procurement_companies",
              "control_pairs", "crossing_pairs", "crossing_children", "crossing_parents",
              "crossing_companies")
    return dict(zip(fields, db.execute(query).fetchone(), strict=True))


def attempts(db, parts):
    """One path per distinct control prefix and other member, before cycle veto."""
    require(type(parts) is int and 1 <= parts <= 4096, "partition domain")
    buckets = [Counter() for _ in range(parts)]
    # Parent counts suffice for two control steps, including cyclic attempts.
    query = """
    WITH control AS MATERIALIZED (
      SELECT DISTINCT source AS parent,target AS child FROM edges WHERE relation='controls'
    ), indegree AS (
      SELECT child,count(*) AS n FROM control GROUP BY child
    ), prefixes AS (
      SELECT c.child AS member,sum(1+coalesce(i.n,0)) AS n
      FROM control c LEFT JOIN indegree i ON c.parent=i.child GROUP BY c.child
    ), membership AS (
      SELECT DISTINCT target AS anchor,relation,source AS member FROM edges
       WHERE relation IN ('bid_for','supplier_of')
      UNION ALL
      SELECT DISTINCT source,relation,target FROM edges WHERE relation='contracted_with'
    ), events AS (
      SELECT m.anchor,m.relation,count(*) AS members,sum(coalesce(p.n,0)) AS paths
      FROM membership m LEFT JOIN prefixes p ON p.member=m.member
      GROUP BY m.anchor,m.relation
    )
    SELECT n.part % ?,e.relation,sum((e.members-1)*e.paths)
    FROM events e JOIN nodes n ON n.id=e.anchor GROUP BY 1,2
    """
    labels = {"bid_for": "common_control",
              "supplier_of": "signed_control", "contracted_with": "buyer_control"}
    for i, relation, total in db.execute(query, (parts,)):
        buckets[i][labels[relation]+"_attempts"] += total
    return buckets


def check_work(db, records):
    parts = len(records)
    expected = attempts(db, parts)
    retained = dict(db.execute(
        """SELECT n.part % ?,count(*) FROM witnesses w
           JOIN nodes n ON n.id=json_extract(w.interior,'$[#-1]') GROUP BY 1""", (parts,)))
    require(sum(retained.values()) == db.execute("SELECT count(*) FROM witnesses").fetchone()[0],
            "unlocated anchor")
    for i, (terms, record) in enumerate(zip(expected, records, strict=True)):
        actual = record["work"]
        require(record["part"] == i and retained.get(i, 0) == record["accepted"], "ownership")
        require(all(type(v) is int and v >= 0 for v in actual.values()), "work values")
        require(terms == Counter({k: v for k,v in actual.items() if k.endswith("_attempts")}),
                "motif coverage")
        require(sum(terms.values()) == actual.get("attempts", 0)
                == actual.get("joins", 0) + actual.get("skipped", 0), "attempts")
        require(actual.get("joins", 0) == actual.get("non_simple", 0) + record["emitted"]
                and record["emitted"] == actual.get("emitted_paths", 0), "join losses")
        require(not actual.get("skipped", 0) and not actual.get("truncated", 0), "cap")
    return sum(sum(row.values()) for row in expected)


def aggregates(db, report):
    import json
    expected = populations(db)
    coverage = {k:v for k,v in expected.items() if k.startswith("crossing_") or
                k == "procurement_companies"}
    coverage["controlled_procurement_companies"] = expected["crossing_children"]
    coverage["controlling_procurement_companies"] = db.execute("""
        SELECT count(*) FROM (SELECT source FROM edges WHERE relation='controls' INTERSECT
          SELECT id FROM (SELECT source id FROM edges WHERE relation IN ('bid_for','supplier_of')
                          UNION SELECT target FROM edges WHERE relation='contracted_with'))""").fetchone()[0]
    for name, column, table in (("connected","kind","nodes WHERE degree>0"),
                                ("degree","degree","nodes"), ("roles","relation","edges"),
                                ("motifs","motif","witnesses"), ("families","family","edges")):
        coverage[name] = dict(db.execute(
            f"SELECT cast({column} as text),count(*) FROM {table} GROUP BY {column}"))
    coverage["reads"] = db.execute(
        "SELECT count(DISTINCT j.value) FROM edges e,json_each(e.reads) j").fetchone()[0]
    coverage["pins"] = db.execute("SELECT count(DISTINCT sha256) FROM edges").fetchone()[0]
    require(coverage == report["coverage"], "coverage totals")
    veto, contrast = Counter(), Counter()
    for flag, data, detail in db.execute("SELECT eligible,metrics,evaluation FROM decisions"):
        m = json.loads(data)
        ev = json.loads(detail)
        a = ev["assessment"]
        require(flag == int(not m["reasons"]), "decision flag")
        veto.update(m["reasons"])
        x = a["reachability"]
        contrast.update(assessed=1, vetoed=int(not flag), over_budget=int(m["reads"]>12),
                        incremented=int(bool(set(a["after"])-set(a["before"]))),
                        restored=int(set(a["before"]) == set(a["removed"]) and
                                     x["before"] == x["removed"]),
                        truncated=int(bool(ev.get("truncated") or a.get("truncated"))))
    require(dict(veto) == report["vetoes"] and dict(contrast) == report["contrasts"],
            "verdict totals")
    return expected
