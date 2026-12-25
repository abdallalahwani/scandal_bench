"""Host-only descriptive counts. Each input row represents one stage observation."""

from collections import Counter
from collections.abc import Mapping
from heapq import nlargest


def _label(value, optional=True):
    if value is None and optional:
        return None
    if type(value) is not str or not value.strip() or len(value) > 128:
        raise ValueError("expected a bounded nonblank label")
    return value


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


class _Counts:
    def __init__(self):
        self.total = self.included = self.missing_entity = 0
        self.missing_category = self.missing_scope = 0
        self.exclusions = Counter()
        self.entities = Counter()

    def add(self, category, scope, entity, exclusion):
        self.total += 1
        self.missing_category += category is None
        self.missing_scope += scope is None
        self.missing_entity += entity is None
        if exclusion is not None:
            self.exclusions[exclusion] += 1
        else:
            self.included += 1
            if entity is not None:
                self.entities[entity] += 1

    def result(self):
        counts = self.entities.values()
        known = sum(counts)
        top = nlargest(5, counts)
        return {
            "total": self.total,
            "included": self.included,
            "excluded": self.total - self.included,
            "exclusions": dict(sorted(self.exclusions.items())),
            "inclusion_share": _ratio(self.included, self.total),
            "missing_category": self.missing_category,
            "missing_scope": self.missing_scope,
            "missing_entity": self.missing_entity,
            "included_missing_entity": self.included - known,
            "distinct_entities": len(counts),
            "concentration_denominator": known,
            "top1_share": _ratio(sum(top[:1]), known),
            "top5_share": _ratio(sum(top), known),
            "hhi": _ratio(sum(n*n for n in counts), known*known),
        }


def summarize(rows, *, max_rows=100_000, max_groups=1_024, max_entities=100_000):
    """Stream mappings once and return JSON-safe stage and joint group summaries.

    Required keys are stage, category, scope, entity. Optional exclusion is
    a single reason or None for inclusion. Use only public taxonomy labels
    for stage, category, scope and reason. Only entity is private. Use None
    for missing values except stage. Entity keys are bounded strings or ints.

    Missing counts cover all observations. Concentration uses included rows
    with known entity only. HHI is the sum of squared row shares on [0, 1].
    No stage transition, unique population or causal effect is inferred.
    Caps apply to observations, joint groups and distinct known entities
    across all rows. Exceeding a cap raises without returning partial counts.
    """
    for cap in (max_rows, max_groups, max_entities):
        if type(cap) is not int or cap < 0:
            raise ValueError("expected nonnegative integer limits")
    stages, groups, entities = {}, {}, set()
    required = {"stage", "category", "scope", "entity"}
    allowed = required | {"exclusion"}
    total = 0
    for total, row in enumerate(rows, 1):
        if total > max_rows:
            raise ValueError("row limit exceeded")
        if not isinstance(row, Mapping) or not required <= row.keys() <= allowed:
            raise ValueError("invalid observation fields")
        stage = _label(row["stage"], optional=False)
        category = _label(row["category"])
        scope = _label(row["scope"])
        exclusion = _label(row.get("exclusion"))
        entity = row["entity"]
        if type(entity) is int:
            if entity.bit_length() > 256:
                raise ValueError("oversized entity key")
        else:
            _label(entity)
        key = stage, category, scope
        if key not in groups:
            if len(groups) >= max_groups:
                raise ValueError("group limit exceeded")
            groups[key] = _Counts()
        if entity is not None:
            entities.add(entity)
            if len(entities) > max_entities:
                raise ValueError("entity limit exceeded")
        if stage not in stages:
            stages[stage] = _Counts()
        for counts in (stages[stage], groups[key]):
            counts.add(category, scope, entity, exclusion)

    return {
        "total_rows": total,
        "stages": [{"stage": s, **stages[s].result()} for s in sorted(stages)],
        "groups": [
            {"stage": s, "category": c, "scope": p, **groups[s, c, p].result()}
            for s, c, p in sorted(groups, key=lambda k: (k[0], k[1] or "", k[2] or ""))
        ],
    }
