"""Validate exported tasks over loopback HTTP without requiring a container daemon."""
if not __package__:
    raise PermissionError("Retired standalone launcher")
try:
    from pilot.harbor.authority import deny_unbound
except ImportError as exc:
    raise PermissionError("Legacy authority unavailable") from exc
import argparse
import json
import os
import runpy
import shutil
import subprocess
import sys
import shlex
import tempfile
import threading
from pathlib import Path


def require(value, message):
    if not value:
        raise AssertionError(message)


def check_task(task):
    deny_unbound("legacy")
    env = task / "environment"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in ("tests", "solution"):
            shutil.copytree(task / name, work / name)
        app = work / "app"
        app.mkdir()
        logs = work / "logs"
        logs.mkdir()
        for name in ("read.py", "index.json"):
            shutil.copy(env / name, app)
        make_server = runpy.run_path(str(env / "archive/serve.py"))["make_server"]
        with make_server(("127.0.0.1", 0), env / "archive/records.json") as srv:
            host, port = srv.server_address
            thread = threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            try:
                # Translate only host, port and container paths in disposable copies.
                for f in (work / "solution/solve.py", work / "tests/check.py", work / "tests/test.sh", work / "solution/solve.sh",
                          app / "read.py"):
                    if f.suffix == ".sh":
                        f.write_text(f.read_text().replace("python -I", shlex.quote(sys.executable) + " -I")
                                     .replace("/logs/verifier", shlex.quote(str(logs))))
                        continue
                    f.write_text(f.read_text().replace('host="archive"', f'host="{host}"')
                                 .replace("port=8080", f"port={port}")
                                 .replace("/app", str(app)).replace("/logs/verifier", str(logs)))
                def launch(entry):
                    subprocess.run(["bash", str(work / entry)], cwd=work, check=True, timeout=15)
                def check_score(want):
                    reward = logs / "reward.txt"
                    reward.unlink(missing_ok=True)
                    launch("tests/test.sh")
                    require(reward.read_text().strip() == str(want), f"{task}: expected {want}")
                answer = app / "answer.json"
                gold = json.loads((work / "tests/gold.json").read_text())
                check_score(0)  # nop
                answer.write_text(json.dumps(gold))
                check_score(0)  # correct citations guessed without reading
                answer.unlink()
                launch("solution/solve.sh")
                check_score(1)
                require(len(srv.seen) == 6, "unexpected oracle read count")
                answer.write_text(json.dumps(dict(gold, amount=gold["amount"] + 1)))
                check_score(0)
                answer.write_text(json.dumps(dict(gold, evidence=gold["evidence"] * 2)))
                check_score(0)
                answer.write_text('{"verdict":"clear","verdict":"clear"}')
                check_score(0)
                read = runpy.run_path(str(app / "read.py"))["read"]
                more = sorted(set(srv.records) - srv.seen)
                for key in more[:6]:
                    read(key)
                require(read(more[0])["remaining"] == 0, "repeat charged")
                try:
                    read(more[6])
                except ValueError as exc:
                    require("exhausted" in str(exc), str(exc))
                else:
                    raise AssertionError("thirteenth read allowed")
            finally:
                srv.shutdown()
                thread.join(2)


def main():
    deny_unbound("legacy")
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path, nargs="?", default=Path("harbor_tasks"))
    parser.add_argument("--harbor", action="store_true", help="also use installed Harbor and Compose")
    args = parser.parse_args()
    tasks = sorted(p.parent.resolve() for p in args.path.glob("*/task.toml"))
    require(tasks, "no tasks")
    for path in tasks:
        if args.harbor:
            import harbor
            from harbor.models.task.task import Task
            task = Task(path)
            require(task.name == path.name and task.instruction.strip(), str(path))
            base = Path(harbor.__file__).parent / "environments/docker/docker-compose-build.yaml"
            env = path / "environment"
            subprocess.run(["docker", "compose", "--project-directory", str(env), "-f",
                            str(base), "-f", str(env / "docker-compose.yaml"), "config", "-q"],
                           env=dict(os.environ, CONTEXT_DIR=str(env)), check=True, timeout=20)
        check_task(path)
        print(path.name, "OK", flush=True)
    print(len(tasks), "tasks passed local checks. Docker trials not included.")


if __name__ == "__main__":
    main()
