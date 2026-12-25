"""Private G2 research command. Reads only prepared local inputs."""
import argparse
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import resource
import sqlite3
import sys
import time

from .discovery import discover, _code
from .schema import packed


def _write(path, data):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    return sha256(data).hexdigest()


def _checksum(path):
    h = sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _tracked(src, fingerprint):
    """Bind each complete adapter stream before and independently of masking."""
    def nodes():
        for n in src.nodes:
            fingerprint.update(packed([n.id,n.kind,n.canonical]).encode()+b"\n")
            yield n
        fingerprint.update(b"nodes complete\n")

    def facts():
        for e,p,f in src.facts:
            fingerprint.update(packed([e.id,e.source,e.relation,e.target,e.start,e.end,e.published,
                                       e.reads,p.sha256,p.locator,p.open_evidence,f]).encode()+b"\n")
            yield e,p,f
        fingerprint.update(b"facts complete\n")
    return replace(src,nodes=nodes(),facts=facts())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=["discover"])
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--provisional", action="store_true", help="Engineering input only")
    parser.add_argument("--parts", type=int, default=8)
    parser.add_argument("--top", type=int, default=20)
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)
    if not (1 <= args.parts <= 4096 and 1 <= args.top <= 20):
        parser.error("Invalid bounds")
    if args.output.resolve().is_relative_to(args.source.resolve()):
        parser.error("Output must be outside the source")
    if args.source.name in {"mid.json","interim.json","provisional.json"} and not args.provisional:
        parser.error("Engineering source requires --provisional")
    args.output.mkdir(mode=0o700)
    started = time.monotonic()
    graph = args.output / "graph.sqlite"
    operation = dict(argv=argv, python=sys.version, sqlite=sqlite3.sqlite_version)
    try:
        from . import data, evaluation, explanation, motifs

        original, masked_input = sha256(), sha256()
        src = _tracked(data.load(args.source),original)
        if src.metadata.get("provisional") and not args.provisional:
            raise ValueError("Provisional manifest requires --provisional")
        os.close(os.open(graph, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        with closing(sqlite3.connect(graph)) as db:
            result = discover(src, db, parts=args.parts, top=args.top)
        fresh = _tracked(data.load(args.source),masked_input)
        if fresh.cutoff != src.cutoff or fresh.metadata != src.metadata or fresh.roles != src.roles:
            raise ValueError("Source changed before masking")
        result["provisional"] = args.provisional
        result["withholding"] = evaluation.experiment(
            fresh, args.output, relation="controls", generate=motifs.enumerate_candidates,
            parts=args.parts)
        if masked_input.digest() != original.digest() or result["replay"]["code"] != _code():
            raise ValueError("Different pre-mask stream or code")
        result["replay"]["adapter_stream_sha256"] = original.hexdigest()
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        result["peak_rss_bytes"] = rss if sys.platform == "darwin" else rss * 1024
        result.update(status="partial" if result["truncated"] else "completed", operation=operation,
                      graph_bytes=graph.stat().st_size, graph_sha256=_checksum(graph),
                      elapsed_seconds=time.monotonic()-started)
        result["events_sha256"] = _write(args.output / "events.json",
                                         (packed(result["event_review"])+"\n").encode())
        # Keep cross-motif diagnostics in the receipt. The reader sees distinct bid events.
        rejected_events = [row for row in result["event_review"] if row["metrics"]["reasons"]]
        result["shortlist_scope"] = dict(ranked="ranked", rejected="event_review with vetoes",
                                         rejected_events=len(rejected_events))
        view = dict(result, near_misses=rejected_events)
        result["shortlist_sha256"] = _write(args.output / "shortlist.txt",
                                            explanation.shortlist(view).encode())
        digest = _write(args.output / "receipt.json", (packed(result)+"\n").encode())
    except BaseException as exc:
        _write(args.output / "failure.json", packed(dict(status="failed", operation=operation,
               error=type(exc).__name__, elapsed_seconds=time.monotonic()-started)).encode())
        raise
    print("Private research receipt SHA256", digest)


if __name__ == "__main__":
    main()
