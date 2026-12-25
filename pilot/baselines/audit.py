"""Retain independent originals after shutdown, then check their agreement."""

from base64 import b64decode
import json
from pathlib import Path

from .preflight import public_files, isolation_options
from .relay import records_digest, parse, encode, INDEX, READ, SEARCH, USAGE, WRITE, digest, packed, read_bytes, save


def _events(raw):
    for line in raw.splitlines():
        yield parse(line)


def _expect(events, name):
    item = next(events, None)
    if item is None or item.get("event") != name:
        raise ValueError("missing or reordered event")
    return item


def reconcile_turns(log, prompt, index, history, report):
    """Return the access team's ordered (ID, status, raw, code, stdout, stderr) tuples."""
    events = _events(log)
    if _expect(events, "start") != {"event": "start", "prompt_sha256": digest(prompt),
                                    "index_sha256": digest(index)}:
        raise ValueError("exposure mismatch")
    expected = prompt
    turns = []
    deliveries = []
    while True:
        turn = _expect(events, "turn")
        reply = turn["reply"]
        pair = [{"role": "user", "text": turn["sent"]}, {"role": "assistant", "text": reply}]
        if expected != turn["sent"].encode() or _expect(events, "observed")["messages"] != pair:
            raise ValueError("unobserved output")
        turns.extend(pair)
        if reply.startswith(WRITE):
            if (reply.removeprefix(WRITE).encode() != report
                    or _expect(events, "report")["sha256"] != digest(report)
                    or next(events, None) is not None or history != turns):
                raise ValueError("final report or visible history mismatch")
            return deliveries
        if reply == INDEX:
            expected = b64decode(_expect(events, "index")["stdout"], validate=True)
            if expected != index:
                raise ValueError("index drift")
            continue
        if search := SEARCH.fullmatch(reply):
            query = search[1] or ""
            rows = [{k: row[k] for k in ("id", "title", "source")}
                    for row in parse(index)["documents"]
                    if any(query.casefold() in row[k].casefold() for k in ("id", "title", "source"))]
            line = json.dumps({"documents": rows}, ensure_ascii=False).encode() + b"\n"
            expected = line if query else USAGE
            wanted = dict(event="search", query=query, exit=0 if query else 1,
                          stdout=encode(line if query else b""), stderr=encode(b"" if query else USAGE))
            if packed(_expect(events, "search")) != packed(wanted):
                raise ValueError("search drift")
            continue
        match = READ.fullmatch(reply)
        if not match or _expect(events, "request")["id"] != match[1]:
            raise ValueError("request mismatch")
        response = _expect(events, "client")
        raw = b64decode(response["response_b64"], validate=True)
        display = _expect(events, "display")
        out = b64decode(display["stdout"], validate=True)
        err = b64decode(display["stderr"], validate=True)
        code = display["exit"]
        if type(code) is not int:
            raise ValueError("invalid client exit")
        deliveries.append((match[1], response["status"], raw, code, out, err))
        expected = err if code else out


def reconcile(records, state, receipts, deliveries):
    order = []
    actions = []
    for n, (receipt, delivery) in enumerate(zip(receipts, deliveries, strict=True), 1):
        key, status, raw, code, out, err = delivery
        repeat = key in order
        if key not in records:
            expected, obj = 404, {"error": "Unknown document"}
        elif not repeat and len(order) == 12:
            expected, obj = 409, {"error": "12 distinct reads exhausted"}
        else:
            if not repeat:
                order.append(key)
            expected, obj = 200, {"body": records[key], "remaining": 12-len(order)}
        visible = (json.dumps(obj, ensure_ascii=False) if expected == 200 else obj["error"])
        line = visible.encode() + b"\n"
        display = (0, line, b"") if expected == 200 else (1, b"", line)
        if (type(status) is not int or status != expected or raw != json.dumps(obj).encode()
                or (code, out, err) != display):
            raise ValueError("client mismatch")
        action = dict(id=key, status=status, remaining=12-len(order), repeat=repeat,
                      response_sha256=digest(raw))
        actions.append(action)
        if packed(receipt) != packed(dict(action, ordinal=n, response_b64=encode(raw))):
            raise ValueError("proxy mismatch")
    if packed(state) != packed(dict(actions=actions, seen=sorted(order), order=order)):
        raise ValueError("archive mismatch")


def seal_after_close(trial, private: Path, records, *, approved_sha256, stopped, release_digest, costs=None):
    """Use only as the runner's drained on_close callback. No retries or grading.

    The host has saved the separately observed, public-only history to history.json
    and the initial approved bytes to prompt.txt and index.json. Missing evidence
    remains a gap. Costs are optional independently recorded nonnegative counts.
    """
    if private.is_symlink() or private.stat().st_mode & 0o077:
        raise ValueError("expected private directory")
    save(private / "closing", b"")
    gaps = []
    originals = {}
    for name, source in (("state.json", trial.state), ("receipts.jsonl", trial.receipts),
                         ("report.md", private / "report.md"), ("history.json", private / "history.json"),
                         ("prompt.txt", private / "prompt.txt"), ("index.json", private / "index.json"),
                         ("evidence.json", private / "evidence.json"),
                         ("initial.json", private / "initial.json"),
                         ("initial.jsonl", private / "initial.jsonl"),
                         ("instruction.md", private / "instruction.md"),
                         ("relay.jsonl", private / "relay.jsonl")):
        try:
            data = read_bytes(source)
            if name in ("state.json", "receipts.jsonl"):
                save(private / name, data)
            originals[name] = data
        except (OSError, ValueError):
            gaps.append("unavailable " + name)
    try:
        pins = parse(originals["evidence.json"])
        if hasattr(trial, "transfer"):
            # Package context includes build files outside the live /app.
            if trial.app.is_symlink():
                raise ValueError("unexpected package path")
            files = {name: read_bytes(trial.app / name) for name in ("index.json", "read.py")}
        else:
            files = public_files(trial.app)
        if (digest(originals["evidence.json"]) != approved_sha256
                or any(digest(raw) != pins[key] for key, raw in files.items())
                or files["index.json"] != originals["index.json"]
                or records_digest(records) != pins["linked"]
                or digest(originals["prompt.txt"]) != pins["prompt"]
                or digest(originals["instruction.md"]) != pins["instruction"]
                or parse(originals["initial.json"]) != dict(seen=[], order=[], actions=[])
                or originals["initial.jsonl"]):
            gaps.append("exposure drift")
    except (AttributeError, KeyError, ValueError, TypeError, OSError, RecursionError):
        gaps.append("exposure unverified")
    operator_costs = costs
    channel_costs = None
    host_mode = release_digest is not None
    if (private/"cancelled").exists():
        gaps.append("cancelled handoff")
        try:
            originals["cancelled"] = read_bytes(private/"cancelled")
        except (ValueError, OSError):
            gaps.append("missing cancellation evidence")
    if host_mode or (private / "release.json").exists():
        if not host_mode:
            gaps.append("unexpected host release in stub mode")
        try:
            originals["release.json"] = read_bytes(private / "release.json")
            originals["channel.json"] = read_bytes(private / "channel.json")
            channel = parse(originals["channel.json"])
            if channel["complete"] is not True:
                gaps.append("channel closure unconfirmed")
            channel_costs = channel["counters"]
            if channel_costs is not None:
                if costs is None:
                    costs = channel_costs
                elif type(channel_costs) is dict and type(costs) is dict:
                    if any(packed(costs[k]) != packed(channel_costs[k])
                           for k in costs.keys() & channel_costs.keys()):
                        gaps.append("counter conflict")
                        costs = None
                    else:
                        costs = {**costs, **channel_costs}
                else:
                    gaps.append("invalid counter sources")
                    costs = None
        except (KeyError, TypeError, ValueError, OSError, RecursionError):
            gaps.append("channel evidence unavailable")
    if hasattr(trial, "transfer"):
        if (trial.transfer / "failure.txt").exists() or (trial.logs / "failure.txt").exists():
            gaps.append("Harbor transfer or seal failure")
        for label, path in (("submission.md", trial.transfer/"submission.md"),
                            ("retained.md", trial.logs/"report.md")):
            try:
                originals[label] = read_bytes(path)
                save(private / label, originals[label])
                if originals[label] != originals.get("report.md"):
                    gaps.append("report transfer drift")
            except (ValueError, OSError):
                gaps.append("missing " + label)
    if getattr(trial, "errors", None) is not None and trial.errors.exists():
        gaps.append("service error")
        try:
            originals["errors.jsonl"] = read_bytes(trial.errors)
            save(private / "errors.jsonl", originals["errors.jsonl"])
        except (ValueError, OSError):
            gaps.append("service errors unavailable")
    sent = {p.name: p for p in private.glob("sent-*.txt")}
    if host_mode or (private/"reservation.json").exists() or sent:
        for name in ("reservation.json", "startup.json", "ack.json", *sent):
            try:
                originals[name] = read_bytes(private / name)
            except (ValueError, OSError):
                gaps.append("missing protocol evidence")
    if host_mode:
        try:
            release = parse(originals["release.json"])
            options = dict(isolation_options(), cwd=release["neutral_cwd"],
                           model=release["model"], modelProvider="openai")
            ack = dict(serviceTier=None, isolatedDynamicTools=True, instructionSources=[], runtimeWorkspaceRoots=[],
                       approvalPolicy="never", model=release["model"], modelProvider="openai",
                       sandbox=dict(type="readOnly", networkAccess=False))
            if (digest(originals["release.json"]) != release_digest
                    or release["serviceTier"] is not None
                    or release["evidence"] != approved_sha256
                    or release["authorization"]["assembly"] != parse(originals["evidence.json"])["assembly"]
                    or originals["reservation.json"] != packed(release["authorization"])
                    or originals["startup.json"] != packed(options)
                    or originals["ack.json"] != packed(ack)):
                gaps.append("protocol approval mismatch")
        except (KeyError, TypeError, ValueError, RecursionError):
            gaps.append("missing protocol approval")
    paths = {p.name: p for p in private.glob("turn-*.json")}
    for name, path in paths.items():
        try:
            originals[name] = read_bytes(path)
        except (ValueError, OSError):
            gaps.append("unreadable observation")
    try:
        originals["observer.json"] = read_bytes(private / "observer.json")
        if originals["observer.json"] != packed({"complete": True}):
            gaps.append("incomplete observation")
        history = parse(originals["history.json"])
        if host_mode or sent or "reservation.json" in originals:
            expected = {f"sent-{i//2+1}.txt": history[i]["text"].encode()
                        for i in range(0, len(history), 2)}
            if sent.keys() != expected.keys() or any(originals[k] != v for k, v in expected.items()):
                gaps.append("dispatch drift")
        names = {f"turn-{i//2+1}.json": packed(history[i:i+2]) for i in range(0, len(history), 2)}
        if paths.keys() != names.keys() or any(originals[k] != v for k, v in names.items()):
            gaps.append("visible event drift")
    except (AttributeError, KeyError, ValueError, TypeError, OSError, RecursionError):
        gaps.append("visible events unavailable")
    if stopped is not True:
        gaps.append("shutdown unconfirmed")
    if costs is not None and (type(costs) is not dict or not costs or
            not set(costs) <= {"input_tokens", "cached_input_tokens", "output_tokens", "elapsed_ms"}
            or any(type(v) is not int or v < 0 for v in costs.values())
            or ("input_tokens" in costs and costs.get("cached_input_tokens", 0) > costs["input_tokens"])):
        gaps.append("invalid cost evidence")
        costs = None
    counts = dict(requests=None, service_successes=None, distinct=None, repeats=None,
                  errors=None, observed_responses=None)
    try:
        state = parse(originals["state.json"])
        actions = state["actions"]
        success = [a["id"] for a in actions if a["status"] == 200]
        counts.update(service_successes=len(success), distinct=len(set(success)),
                      repeats=len(success)-len(set(success)), errors=len(actions)-len(success))
        counts["requests"] = sum(e["event"] == "request" for e in _events(originals["relay.jsonl"]))
        deliveries = reconcile_turns(originals["relay.jsonl"], originals["prompt.txt"],
                                     originals["index.json"], parse(originals["history.json"]),
                                     originals["report.md"])
        reconcile(records, state, list(_events(originals["receipts.jsonl"])), deliveries)
        if not gaps:
            counts["observed_responses"] = len(deliveries)
    except (AttributeError, ImportError, KeyError, TypeError, ValueError, RecursionError):
        gaps.append("incomplete or conflicting delivery evidence")
    result = {"mode": "host" if host_mode else "stub", "release_digest": release_digest,
              "gaps": gaps, "counts": counts, "costs": costs,
              "sha256": {k: digest(v) for k, v in originals.items()}}
    def retained(source):
        if (type(source) is dict and set(source) <= {
                "input_tokens", "cached_input_tokens", "output_tokens", "elapsed_ms"}
                and all(type(v) is int and v >= 0 for v in source.values())):
            return source
        return None
    result["counter_sources"] = dict(channel=retained(channel_costs), host=retained(operator_costs))
    save(private / "seal.json", packed(result))
    return result


def seal_harbor(private, records, *, public, transfer, logs, approved_sha256,
                release_digest, stopped):
    """Reconcile the trusted package and independent post-drain Harbor evidence.

    The package's public directory provides a static reference, not a second
    observation inside the container. The operator verifies shutdown separately.
    """
    from types import SimpleNamespace
    if release_digest is None:
        raise ValueError("expected independent release digest")
    trial = SimpleNamespace(app=public, state=logs/"state.json", receipts=logs/"receipts.jsonl",
                            errors=logs/"errors.jsonl", transfer=transfer, logs=logs)
    return seal_after_close(trial, private, records, approved_sha256=approved_sha256,
                            release_digest=release_digest, stopped=stopped)
