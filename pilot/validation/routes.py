"""Inspect first executable statements without importing historical entry points."""
import ast
from hashlib import sha256
from pathlib import Path

# Key = path in the reviewed integration. Value = qualified function names.
ROUTES = {
    "pilot/data/freeze": "project authenticate supplier_keys",
    "pilot/data/verify": "verify",
    "pilot/validation/source": "audit _historical_checks excerpts audit_pair crosswalk audit_source investigate memberships",
    "pilot/validation/loopback": "probe",
    "pilot/harbor/build": "load_pair",
    "pilot/harbor/overlay": "project",
    "pilot/harbor/package": "package",
    "pilot/harbor/runtime": "trial _stage_reader",
    "pilot/harbor/bridge": "bind _exec _receive RelayAgent.setup RelayAgent.run RelayAgent._transfer",
    "pilot/harbor/service": ("Archive.__init__ Archive.open Archive._save Proxy.__init__ Proxy.fetch "
                             "SerialServer.__init__ Handler.__init__ Handler.do_GET _append serve "
                             "run_archive _wait_for_seal main"),
    "pilot/baselines/host": "handoff local_stdio bridge_callback bridge_callback.submit",
    "pilot/baselines/preflight": "prepare",
    "pilot/baselines/probes": "compare_pair",
    "pilot/baselines/protocol": "drive",
    "pilot/baselines/relay": "Relay.__init__ Relay.advance Relay.require_pristine",
    "pilot/baselines/stdio": "StdioChannel.__init__ StdioChannel.call StdioChannel.turn StdioChannel._write",
    "single_case/run_local": "_stage trial _session controls main",
    "single_case/interface/__main__": "Desk.__init__ Desk.request Handler.dispatch main",
    "single_case/study/blind/stage": "_prompt _inspect stage verify",
    "investigation/cases": "build",
    "investigation/server": "Desk.__init__ Desk.start Desk.act Handler.handle_request main",
    "investigation/baselines": "run reference negative_control main",
    "harbor_adapter/export": "timing scenario emit",
    "harbor_adapter/check": "main check_task",
    "harbor_adapter/audit": "shortcut score audit",
}


def first(node):
    body = node.body
    if ast.get_docstring(node) is not None:
        body = body[1:]
    return next(stmt for stmt in body if not isinstance(stmt, (ast.Nonlocal, ast.Global)))


def protected(stmt):
    if isinstance(stmt, ast.Raise) and stmt.cause is None and isinstance(stmt.exc, ast.Call):
        call = stmt.exc
        return (ast.unparse(call.func) == "PermissionError" and not call.keywords
                and all(isinstance(arg, (ast.Name, ast.Constant)) for arg in call.args))
    if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
        return False
    call = stmt.value
    if call.keywords:
        return False
    name = ast.unparse(call.func)
    if name in {"_deny", "deny_legacy", "_deny_legacy", "_require_authority", "_deny_unbound"}:
        return not call.args
    return (name in {"authority.deny_unbound", "deny_unbound", "require_current"}
            and len(call.args) == 1 and isinstance(call.args[0], ast.Constant)
            and isinstance(call.args[0].value, str))


def check(root):
    gaps = []
    checked = 0
    for path, names in ROUTES.items():
        file = root / (path + ".py")
        if not file.is_file() or file.is_symlink():
            gaps.append(f"{path} missing or symlink")
            continue
        tree = ast.parse(file.read_bytes())
        for name in names.split():
            node = tree
            for part in name.split("."):
                matches = [item for item in node.body if getattr(item, "name", None) == part]
                if len(matches) != 1:
                    node = None
                    break
                node = matches[0]
            if node is None or not protected(first(node)):
                gaps.append(f"{path} {name} missing or unguarded")
            checked += 1
    # These helpers must remain terminal even when a shared check returns.
    for name, helper, pin in [
        ("pilot/harbor/authority", "deny_unbound",
         "da211a1f23e678074d5a01efd6b6c11759784f2738c12898160c20b48fad14a8"),
        ("pilot/harbor/runtime", "_require_authority",
         "e63e67c081555ecd09cc9efdc1c3df0ab3a361ee45babdcaa598d6122f45f553"),
        ("pilot/harbor/service", "_require_authority",
         "e63e67c081555ecd09cc9efdc1c3df0ab3a361ee45babdcaa598d6122f45f553"),
        ("pilot/data/freeze", "_deny_legacy",
         "15a8c41a95247b824ef0e1a4f2c998944d3be1d6f3374b9a0f136062ade22e14"),
        ("pilot/validation/loopback", "_deny_unbound",
         "5e4e29fb35be7012e6c3ad39f0a68007266faa4dd91219ae53f1249766bebe1d"),
        ("single_case/study/blind/stage", "_deny",
         "636595356f24cac53cf573da11f843ff24252048d9539d8e1474395292eba072"),
        ("investigation/retired", "deny_legacy",
         "b0977897cd971c8abbdec026e189a079fb1c8a246c119516917360e8f3009b17"),
    ]:
        raw = (root / (name + ".py")).read_text(encoding="utf-8")
        tree = ast.parse(raw)
        found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == helper]
        if (len(found) != 1 or found[0].decorator_list
                or sha256(ast.get_source_segment(raw, found[0]).encode()).hexdigest() != pin
                or not isinstance(found[0].body[-1], ast.Raise)
                or not protected(found[0].body[-1])
                or any(isinstance(n, (ast.Return, ast.Yield, ast.YieldFrom))
                       for n in ast.walk(found[0]))):
            gaps.append(f"{name} {helper} changed or lacks terminal refusal")
    print(checked, "declared routes inspected")
    if gaps:
        raise SystemExit("\n".join(gaps))


if __name__ == "__main__":
    check(Path(__file__).resolve().parents[2])
