"""Start backend + Vite on the audit ports, run the probes, tear everything down.

The whole process tree goes at the end (taskkill /T on Windows, the process
group elsewhere): uvicorn or node orphans keep the ports, and the next run
silently serves stale state.

  * ports 8140/5273 instead of the dev pair's 8040/5173, so this runs beside
    a dev instance without touching it; the database, blobs and checkpoints
    live in a scratch directory;
  * the interpreter comes from the venv directly instead of `uv run` — a `uv`
    invocation may re-sync the environment, and in this tree the venv is a
    junction into the main checkout, which another session is using.

    .venv/bin/python python/app/tests/e2e/run_audit.py [--all | --axe | …]

Playwright is the optional `e2e` dependency group: `uv sync --group e2e`,
then `.venv/bin/playwright install chromium` once.
"""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
VENV_PY = (REPO_ROOT / ".venv" / "Scripts" / "python.exe" if os.name == "nt"
           else REPO_ROOT / ".venv" / "bin" / "python")

BACKEND_PORT = 8140
FRONTEND_PORT = 5273
# The swarm probe watches a recorded swarm play slowly: swarm_stream_stub.py
# sits between a second Vite and the backend and answers `POST /api/agent`
# itself. Its own Vite, so the other probes keep talking to the real backend.
STUB_PORT = 8191
SWARM_FRONTEND_PORT = 5274
BACKEND_CMD = [str(VENV_PY), "-c", "from backend.cli import dev; dev()"]
FRONTEND_CMD = f"npm run dev -- --port {FRONTEND_PORT} --strictPort"
_E2E = Path(__file__).resolve().parent

# Which probe runs behind the servers. `--all` runs every one of them against a
# SINGLE pair of servers, which is what makes a repeated full pass affordable —
# starting backend and Vite costs about as much as an entire probe.
_PROBES = {
    "--smoke": "smoke_ui.py",
    "--swarm": "swarm_column_probe.py",
    "--composer": "composer_audit.py",
    "--models": "model_switch.py",
    "--dialogs": "dialog_audit.py",
    "--axe": "axe_audit.py",
    "--keyboard": "keyboard_audit.py",
    "--mobile": "mobile_audit.py",
    "--states": "states_audit.py",
    "--stress": "stress_audit.py",
    "--zoom": "zoom_audit.py",
    "--layout": "layout_adapt_audit.py",
}
ALL_ORDER = ["smoke_ui.py", "ui_audit.py", "axe_audit.py", "composer_audit.py",
             "model_switch.py", "dialog_audit.py", "keyboard_audit.py",
             "mobile_audit.py", "states_audit.py", "stress_audit.py",
             "zoom_audit.py", "layout_adapt_audit.py", "swarm_column_probe.py"]
SWARM = "swarm_column_probe.py"

if "--all" in sys.argv:
    SCRIPTS = ALL_ORDER
else:
    SCRIPTS = [next((s for flag, s in _PROBES.items() if flag in sys.argv),
                    "ui_audit.py")]


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("localhost", port), timeout=1):
            return True
    except OSError:
        return False


def wait_for_port(port: int, timeout: float = 180.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if port_open(port):
            return True
        time.sleep(0.5)
    return False


def wait_for_api(url: str, timeout: float = 120.0) -> bool:
    """Wait until /api answers THROUGH the chain the probes use.

    An open port is not readiness: Vite opens 5273 before its proxy can reach
    the backend, and a misconfigured proxy target answers 502 forever without
    ever closing the port. Every probe signs in over this exact path, so this
    is the thing to wait for.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as res:
                if res.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        # The servers run in their own session (see _start_servers), so the whole
        # group goes: a terminated `sh -c npm …` would leave node holding 5273.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            proc.kill()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


def _audit_env(scratch: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["MPA_PORT"] = str(BACKEND_PORT)
    # Where Vite proxies /api. Without it the dev server keeps its default port
    # and every API call answers 502 — the probes then audit a signed-out app
    # with no documents in it and report each empty page as clean.
    env["MPA_API_TARGET"] = f"http://127.0.0.1:{BACKEND_PORT}"
    # Everything that holds state goes to the scratch directory. The backend
    # fills what is missing from .env, and the dev .env points at the dev
    # instance's database, blobs and checkpoints — an audit must not write
    # there, nor sign in as the admin .env would seed.
    env.setdefault("MPA_SQLITE_PATH", str(scratch / "mpa.db"))
    env.setdefault("MPA_BLOB_DIR", str(scratch / "blobs"))
    env.setdefault("MPA_AGENT_CHECKPOINT_DB", str(scratch / "checkpoints.db"))
    env.setdefault("MPA_AUTH_ADMIN_PASSWORD", "")
    env.setdefault("MPA_RELOAD", "0")
    env.setdefault("MPA_ANALYSIS_WORKER", "0")
    env.setdefault("MPA_EVAL_WORKER", "0")
    env.setdefault("MPA_E2E_URL", f"http://localhost:{FRONTEND_PORT}")
    env.setdefault("MPA_E2E_SHOT_DIR", str(scratch))
    return env


def _spawn(cmd, cwd: Path, env: dict[str, str], log_path: Path,
           procs: list[subprocess.Popen]) -> None:
    """A server in its own session (see kill_tree), its output in a log."""
    with open(log_path, "wb") as log:
        procs.append(subprocess.Popen(
            cmd, shell=isinstance(cmd, str), cwd=cwd, env=env,
            start_new_session=os.name != "nt",
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL))


def _start_servers(env: dict[str, str], scratch: Path,
                   procs: list[subprocess.Popen]) -> bool:
    """Backend, then Vite, then the API through Vite's proxy; False (with the
    log tail printed) when one of them does not come up."""
    backend_log, vite_log = scratch / "backend.log", scratch / "vite.log"
    print(f"starting backend on {BACKEND_PORT}")
    _spawn(BACKEND_CMD, REPO_ROOT, env, backend_log, procs)
    if not wait_for_port(BACKEND_PORT):
        print(f"error: backend did not open {BACKEND_PORT} (see {backend_log})")
        print(backend_log.read_text(encoding="utf-8", errors="replace")[-3000:])
        return False

    print(f"starting vite on {FRONTEND_PORT}")
    _spawn(FRONTEND_CMD, REPO_ROOT / "js" / "app", env, vite_log, procs)
    if not wait_for_port(FRONTEND_PORT):
        print(f"error: vite did not open {FRONTEND_PORT} (see {vite_log})")
        print(vite_log.read_text(encoding="utf-8", errors="replace")[-3000:])
        return False

    api = f"http://localhost:{FRONTEND_PORT}/api/health"
    if not wait_for_api(api):
        print(f"error: {api} never answered 200 — the probes would sign in "
              f"against a proxy that cannot reach the backend, and audit a "
              f"signed-out app while calling every empty page clean.")
        print(vite_log.read_text(encoding="utf-8", errors="replace")[-2000:])
        return False
    return True


def _swarm_env(env: dict[str, str], scratch: Path,
               procs: list[subprocess.Popen]) -> dict[str, str] | None:
    """The stub in front of the backend and a Vite that proxies to it; the
    environment the swarm probe runs in, or None when either stays down."""
    stub_log, vite_log = scratch / "stub.log", scratch / "vite-swarm.log"
    print(f"starting the stream stub on {STUB_PORT} and vite on {SWARM_FRONTEND_PORT}")
    _spawn([str(VENV_PY), str(_E2E / "swarm_stream_stub.py"), "--port", str(STUB_PORT),
            "--backend", str(BACKEND_PORT)], REPO_ROOT, env, stub_log, procs)
    swarm = dict(env, MPA_API_TARGET=f"http://127.0.0.1:{STUB_PORT}",
                 MPA_E2E_URL=f"http://localhost:{SWARM_FRONTEND_PORT}")
    _spawn(f"npm run dev -- --port {SWARM_FRONTEND_PORT} --strictPort",
           REPO_ROOT / "js" / "app", swarm, vite_log, procs)
    if wait_for_api(f"http://localhost:{SWARM_FRONTEND_PORT}/api/health"):
        return swarm
    print(f"error: the swarm pair never answered (see {stub_log}, {vite_log})")
    return None


def _run_probes(env: dict[str, str], scratch: Path,
                procs: list[subprocess.Popen]) -> int:
    results: dict[str, int] = {}
    for script in SCRIPTS:
        if len(SCRIPTS) > 1:
            print(f"\n{'─' * 70}\n{script}\n{'─' * 70}", flush=True)
        probe_env = _swarm_env(env, scratch, procs) if script == SWARM else env
        results[script] = 1 if probe_env is None else subprocess.run(
            [str(VENV_PY), str(_E2E / script)], cwd=REPO_ROOT, env=probe_env,
        ).returncode

    if len(SCRIPTS) > 1:
        print(f"\n{'=' * 70}\nOVERALL")
        for script, code in results.items():
            print(f"  {'OK  ' if code == 0 else 'FAIL'}  {script}")
        failed = [s for s, c in results.items() if c != 0]
        print(f"\n{'ALL CLEAN' if not failed else str(len(failed)) + ' with findings: ' + ', '.join(failed)}")
    return 0 if all(c == 0 for c in results.values()) else 1


def main() -> int:
    ports = [BACKEND_PORT, FRONTEND_PORT]
    if SWARM in SCRIPTS:
        ports += [STUB_PORT, SWARM_FRONTEND_PORT]
    busy = [p for p in ports if port_open(p)]
    if busy:
        print(f"error: port(s) already in use: {busy}")
        return 2

    scratch = Path(tempfile.mkdtemp(prefix="mpa_audit_"))
    env = _audit_env(scratch)
    print(f"scratch: {scratch}")

    procs: list[subprocess.Popen] = []
    try:
        if not _start_servers(env, scratch, procs):
            return 1
        print("servers ready\n")
        return _run_probes(env, scratch, procs)
    finally:
        for proc in reversed(procs):
            kill_tree(proc)
        left = [p for p in ports if port_open(p)]
        print(f"\nports still open: {left}" if left else "\nservers stopped")

if __name__ == "__main__":
    sys.exit(main())
