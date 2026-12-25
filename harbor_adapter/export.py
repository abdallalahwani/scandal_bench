"""Export self-contained Harbor tasks. Only the host can see the private mapping."""
if not __package__:
    raise PermissionError("Retired standalone launcher")
try:
    from pilot.harbor.authority import deny_unbound
except ImportError as exc:
    raise PermissionError("Legacy authority unavailable") from exc
import argparse
import hashlib
import json
import shutil
from datetime import date, timedelta
from pathlib import Path


HERE = Path(__file__).resolve().parent
VARIANTS = ("omitted", "clean", "explained", "unknown", "before", "on", "after", "unrelated")
FIELDS = ("supplier", "amount", "verdict", "evidence")


def timing(seed, variant):
    """Compare one payment across a boundary and cross-check the buyer identity."""
    deny_unbound("legacy")
    from investigation.cases import build
    case = build("omitted", seed)
    truth = case["truth"]
    doc = {d["title"]: d for d in case["documents"]}
    directory = doc["Supplier directory | 2025"]["body"].splitlines()
    (row,) = [r for r in directory if f" | {truth['supplier']} | " in r]
    vendor, _, reg = row.split(" | ")
    history = doc[f"Supplier control history | {reg}"]
    h2 = doc["Settled payments | H2 2025"]
    lines = h2["body"].splitlines()
    (i,) = [n for n, line in enumerate(lines) if f" | {vendor} | " in line]
    other_dates = {r[:10] for j, r in enumerate(lines) if j != i}
    # Choose three adjacent weekdays without another payment on either day.
    start = date(2025, 7, 8) + timedelta(days=seed % 98)
    while (start.weekday() not in (1, 2, 3) or str(start) in other_dates
           or str(start - timedelta(days=1)) in other_dates
           or str(start + timedelta(days=1)) in other_dates):
        start += timedelta(days=1)
    prefix, transfer = history["body"].rsplit("From ", 1)
    history["body"] = f"{prefix}From {start}{transfer[10:]}"
    paid = start + timedelta(days={"before": -1, "on": 0, "after": 1, "unrelated": 1}[variant])
    if variant == "unrelated":
        buyer = doc["Buyer control history | 2025"]
        buyer["body"] = buyer["body"].rsplit(" | ", 1)[0] + " | Tarnquill Trading Group Ltd"
    lines[i] = str(paid) + lines[i][10:]
    h2["body"] = "\n".join(lines[:2] + sorted(lines[2:]))
    truth["verdict"] = "omitted" if variant in ("on", "after") else "clear"
    truth["explanation"] = f"The supplier transferred on {start}. Its second settlement was {paid}. " + (
        "The buyer had a distinct controller." if variant == "unrelated" else "The supplier was absent from the register.")
    return case


def scenario(seed, variant):
    deny_unbound("legacy")
    from investigation.cases import build
    return timing(seed, variant) if variant in ("before", "on", "after", "unrelated") else build(variant, seed)


def emit(out, seeds):
    deny_unbound("legacy")
    from investigation import baselines
    from investigation.grading import grade
    if out.exists():
        raise FileExistsError(f"Choose a new output directory: {out}")
    out.mkdir(parents=True)
    for seed in seeds:
        for variant in VARIANTS:
            case = scenario(seed, variant)
            guess, seen = baselines.run(case["brief"], case["documents"], baselines.reference)
            if not grade(case["truth"], seen, guess)["passed"]:
                raise ValueError((seed, variant, "reference disagrees with case"))
            path = out / task_id(seed, variant)
            shutil.copytree(HERE / "template", path, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            public = dict(brief=case["brief"], documents=[
                {k: d[k] for k in ("id", "title", "source")} for d in case["documents"]])
            def write(name, content):
                (path / name).write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n")
            write("environment/index.json", public)
            write("environment/archive/records.json", {d["id"]: d["body"] for d in case["documents"]})
            write("tests/gold.json", {k: case["truth"][k] for k in FIELDS})
            # Only the reference algorithm, no generator, grader or hardcoded answers.
            source = Path(baselines.__file__).read_text().split("def negative_control(")[0]
            (path / "solution/reference.py").write_text(source.rstrip() + "\n")
            (path / "instruction.md").write_text(case["brief"] + """

## Investigation tools

Read the free directory in `/app/index.json`. Open a record with
`python /app/read.py D01`, replacing D01 with the required ID. You have 12 distinct
reads. Reopening a record is free. Only records you opened count as citations.
Use the supplied records alone. Do not change the environment or read tools.

Save one UTF-8 JSON object in `/app/answer.json` with exactly these fields.

- `supplier` is the full registered name.
- `amount` is the annual total in whole GBP as an integer.
- `verdict` is one of `omitted`, `clear`, or `insufficient`.
- `evidence` is an array of the six supporting document IDs, with no duplicates or extras.

No partial credit. An exhausted budget alone does not justify an insufficient verdict.
""")


def task_id(seed, variant):
    return "supplier-" + hashlib.sha256(f"sb1/{seed}/{variant}".encode()).hexdigest()[:12]


if __name__ == "__main__":
    deny_unbound("legacy")
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--seeds", type=int, nargs="+", default=[42, 704])
    args = parser.parse_args()
    emit(args.output, args.seeds)
