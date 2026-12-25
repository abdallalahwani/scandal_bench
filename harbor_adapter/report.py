"""Summarize one complete Harbor job, one attempt per task. Never drop missing trials."""
import argparse
import json
from pathlib import Path

from .export import VARIANTS, task_id


def summarize(job, seeds):
    expected = {task_id(s, v): (s, v) for s in seeds for v in VARIANTS}
    scores = {}
    for path in sorted(job.glob("*/result.json")):
        trial = json.loads(path.read_text())
        name = trial.get("task_name")
        if name not in expected or expected[name] in scores:
            raise ValueError(f"Unexpected task or repeated attempt: {path}")
        reward = ((trial.get("verifier_result") or {}).get("rewards") or {}).get("reward")
        if (trial.get("exception_info") or trial.get("reward_valid") is False
                or type(reward) not in (int, float) or reward not in (0, 1)):
            raise ValueError(f"Check trial status and reward before reporting: {path}")
        scores[expected[name]] = int(reward)
    missing = sorted(set(expected.values()) - scores.keys())
    if missing:
        raise ValueError(f"Missing trials: {missing}")

    def complete(variants):
        return sum(all(scores[s, v] for v in variants) for s in seeds)

    return {"cases_passed": sum(scores.values()), "cases_total": len(scores),
            "groups_total": len(seeds), "original_quartets_passed": complete(VARIANTS[:4]),
            "timing_pairs_passed": complete(("before", "on")),
            "identity_pairs_passed": complete(("after", "unrelated")),
            "all_eight_passed": complete(VARIANTS),
            "by_variant": {v: complete([v]) for v in VARIANTS}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", type=Path)
    parser.add_argument("--seeds", nargs="+", type=int, default=[42, 704])
    opts = parser.parse_args()
    print(json.dumps(summarize(opts.job, opts.seeds), indent=2))
