"""Host-only diagnostics. A discovery receipt confers no release authority."""
import argparse
from collections import Counter
from hashlib import sha256
from dataclasses import asdict
import sys
import os
from pathlib import Path

from .discovery import discover, packed, withholding


def _joined(path):
    """One bounded, independently pinned adapter. No dynamic imports or URL input."""
    from . import data

    snapshot = data.load(path)
    families = {data.FTS[2]: "Find a Tender",
                **{p[2]: "Companies House" for p in data.PAGES}}
    pins = Counter(p.sha256 for p in snapshot.provenance.values())
    if set(pins) != set(families) or snapshot.cutoff != data.CUTOFF:
        raise ValueError("Source inventory or cutoff mismatch")
    # Each holdout rebuilds all features from masked inputs. A notice shared
    # by every membership leaves no membership opportunity after masking.
    controls = [withholding(snapshot, r) for r in ("framework_supplier_of", "decision_role_at")]
    result = discover(snapshot)
    result.update(input_mode="pinned", blinded_controls=controls,
                  provenance={e.id: dict(reads=e.reads, **asdict(snapshot.provenance[e.id]))
                              for e in snapshot.edges},
                  publisher_family_count=len(set(families.values())),
                  source_families=dict(Counter(families.values())),
                  source_inventory=[dict(sha256=k, family=families[k], facts=pins[k])
                                    for k in sorted(pins)],
                  limitations=["Publication families do not guarantee independent facts.",
                               "Framework contracts do not establish work or spending.",
                               "Registration is a point observation at cutoff."])
    return result


def _synthetic():
    from .fixtures import blinded, indirect
    checks = [withholding(blinded(complete=v), "framework_supplier_of") for v in (False, True)]
    result = discover(indirect())
    result.update(input_mode="synthetic", blinded_controls=checks)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=["discover"])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--synthetic", action="store_true", help="built-in software controls")
    mode.add_argument("--snapshot", type=Path, help="private pinned input, designated operator only")
    parser.add_argument("--output", required=True, type=Path, help="new private receipt file")
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)
    if args.snapshot and args.output.resolve().parent == args.snapshot.resolve().parent:
        parser.error("Choose a private destination outside the source directory")
    # Reserve the destination before consulting a loader. No overwrite or
    # cleanup on failure. An empty or incomplete receipt is never a result.
    fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out:
        # The annotation records provenance only. Operator authorization and
        # verification of the integrated revision occur outside this CLI.
        operation = {"argv": argv, "python": sys.version,
                     "instruction": os.getenv("CREATOR_INSTRUCTION") if args.snapshot else None}
        try:
            result = _synthetic() if args.synthetic else _joined(args.snapshot)
            data = packed(dict(result, operation=operation, status="completed")) + b"\n"
        except Exception as exc:
            out.write(packed(dict(operation=operation, status="failed",
                                  error=type(exc).__name__)) + b"\n")
            raise
        out.write(data)
    print("Private discovery receipt SHA256", sha256(data).hexdigest())


if __name__ == "__main__":
    main()
