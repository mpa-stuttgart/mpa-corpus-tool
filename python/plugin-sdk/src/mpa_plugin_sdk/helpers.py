"""Helpers: the part of a plugin that runs where nothing can reach out.

Some work a plugin needs is done best by a program nobody would let near the
corpus unguarded: a converter with a large parser written in C++, a renderer
that opens whatever a file says to open. A helper is that program behind a
door of its own — a separate service, in its own container, which the
deployment gives NO network at all: it can be called by its plugin and by
nobody else, and it can call nobody, not even a name server. What a crafted
file can do to it, it does inside a box that holds the one file it was given.

**The contract is bytes in, bytes out.** `POST /{op}` with the input as the
body answers 200 with the output, 422 when the input is not one the helper
does (the item's fault: `HelperRefused`), or anything else when the helper is
in trouble (the slice's: `HelperUnavailable`, which the host holds and retries
like any unreachable service). `GET /healthz` answers when it is up. There is
no secret: the deployment's network policy is the door, and a helper holds no
credential worth stealing.

**Where a plugin finds one.** By name, in `MPA_HELPER_<NAME>` — set by the
deployment next to the plugin (the Helm chart's `plugins.<id>.helpers`), and
by hand on a development machine. A plugin never builds the address itself.

Writing one:

    from mpa_plugin_sdk.helpers import Refused, helper_app, isolated

    def convert(data: bytes) -> tuple[bytes, str]:
        ...                       # isolated([...]) for the program itself
        return out, "application/octet-stream"

    app = helper_app("convert", {"convert": convert})

Calling one, from a handler:

    from mpa_plugin_sdk.helpers import call
    out = call("convert", "convert", data)

What is stored of the output is the plugin's decision; `Step.derived` keeps a
whole-file form as a rendition, so a helper runs once per file and generation.
"""
# No `from __future__ import annotations`: the routes of `helper_app` are
# annotated with FastAPI's classes, imported there because FastAPI is an extra,
# and FastAPI has to see those annotations as the classes, not as strings.
import os
import resource
import shutil
import signal
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from mpa_plugin_sdk import cpu
from mpa_plugin_sdk.plugin import HostUnreachable

#: The variable a helper's address is in: `MPA_HELPER_CONVERT` for "convert".
ENV_PREFIX = "MPA_HELPER_"

#: How long a call may take, in seconds, unless the caller says otherwise.
CALL_TIMEOUT = 300


class HelperUnavailable(HostUnreachable):
    """The helper could not be asked: not configured, not reachable, or in
    trouble. An environment failure — the host holds the step and charges the
    item nothing, exactly as for an unreachable host."""


class HelperRefused(LookupError):
    """The helper answered, and the answer is no: this input is not one it
    does. The item's own state, settled as its error."""


class Refused(Exception):
    """Raised by an operation of a helper for an input it will not do. The
    message is the one sentence the caller's item gets."""


def helper_url(name: str) -> str:
    """Where the helper `name` is, or empty when nobody configured it."""
    return os.environ.get(ENV_PREFIX + _env_name(name), "").strip().rstrip("/")


def call(name: str, op: str, data: bytes, timeout: int = CALL_TIMEOUT,
         media_type: str = "application/octet-stream") -> bytes:
    """Hand the helper `name` the input of `op` and wait for its output."""
    base = helper_url(name)
    if not base:
        raise HelperUnavailable(
            f"no helper {name!r} is configured — set {ENV_PREFIX}"
            f"{_env_name(name)} to its address")
    req = urllib.request.Request(f"{base}/{op}", data=data, method="POST",
                                 headers={"Content-Type": media_type})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
            _charge(res.headers)
            return res.read()
    except urllib.error.HTTPError as exc:
        _charge(exc.headers)
        why = _reason(exc)
        if exc.code == 422:
            raise HelperRefused(why) from exc
        raise HelperUnavailable(f"helper {name!r} failed: {why}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise HelperUnavailable(f"helper {name!r} is not reachable: {exc}") from exc


def ready(name: str, timeout: float = 3) -> tuple[bool, str]:
    """Whether the helper answers, and why not — for a plugin's readiness."""
    base = helper_url(name)
    if not base:
        return False, f"{ENV_PREFIX}{_env_name(name)} is not set"
    try:
        with urllib.request.urlopen(f"{base}/healthz", timeout=timeout):  # noqa: S310
            return True, ""
    except Exception as exc:  # noqa: BLE001 -- any failure is "not ready"
        return False, str(exc)[:200]


# --- writing one --------------------------------------------------------------

#: How many inputs a helper works on at once (`MPA_HELPER_PARALLEL`). Each is
#: a program of its own with its own memory limit, so this times that limit is
#: what the container needs.
PARALLEL = max(1, int(os.environ.get("MPA_HELPER_PARALLEL") or 2))

#: The largest input a helper accepts, in bytes (`MPA_HELPER_MAX_BYTES`).
MAX_BYTES = int(os.environ.get("MPA_HELPER_MAX_BYTES") or 256 * 1024 * 1024)


@dataclass
class Ran:
    """What an isolated program left behind."""
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


def isolated(argv: list[str], *, cwd: Path, timeout: float,
             memory_bytes: int | None = None, env: dict | None = None,
             max_file_bytes: int | None = None) -> Ran:
    """Run a program the way a helper should: alone, briefly, small.

    The environment is the one given and nothing inherited (no credential
    leaks in by accident), `HOME` is the working directory, the program gets a
    session of its own so the whole tree can be killed, and the kernel holds
    it to `memory_bytes` of address space and `max_file_bytes` per written
    file. A program over its time is killed with everything it started."""
    base = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(cwd), "TMPDIR": str(cwd), "LANG": "C.UTF-8"}
    limits: list[tuple[int, int]] = []
    if memory_bytes:
        limits.append((resource.RLIMIT_AS, int(memory_bytes)))
    if max_file_bytes:
        limits.append((resource.RLIMIT_FSIZE, int(max_file_bytes)))

    def confine() -> None:
        for which, value in limits:
            resource.setrlimit(which, (value, value))

    process = subprocess.Popen(  # noqa: S603 -- argv is the helper's own
        argv, cwd=cwd, env={**base, **(env or {})}, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True, preexec_fn=confine)
    # Reaped with its resource usage (`cpu.finish`), which is charged to the
    # call this program serves and answered in `cpu.HEADER`. A program over
    # its time is killed with its whole session, and what it used counts too.
    done = cpu.finish(process, None, timeout,
                      lambda pid: os.killpg(pid, signal.SIGKILL))
    cpu.charge_cpu(done.cpu_ms)
    return Ran(done.returncode, done.stdout or "", done.stderr or "",
               timed_out=done.timed_out)


def workdir() -> "tempfile.TemporaryDirectory[str]":
    """A fresh directory for one input, removed with everything in it."""
    return tempfile.TemporaryDirectory(prefix="mpa-helper-")


def helper_app(name: str, ops: dict[str, Callable[[bytes], tuple[bytes, str]]],
               ready_check: Callable[[], bool] | None = None):
    """The ASGI service of a helper: `GET /healthz` and `POST /{op}`.

    Each operation takes the input bytes and returns `(output, media_type)`,
    or raises `Refused`. It runs in a worker thread, at most `PARALLEL` at a
    time; the rest wait their turn rather than share the memory limit."""
    from fastapi import FastAPI, HTTPException, Request, Response
    from starlette.concurrency import run_in_threadpool

    app = FastAPI(title=f"helper {name}", docs_url=None, redoc_url=None,
                  openapi_url=None)
    turns = threading.BoundedSemaphore(PARALLEL)

    @app.get("/healthz")
    async def healthz() -> dict:
        if ready_check is not None and not await run_in_threadpool(ready_check):
            raise HTTPException(503, "not ready")
        return {"ok": True}

    def work(op: Callable, data: bytes) -> tuple[bytes, str, int]:
        """The operation, with what it cost in CPU: this thread's and every
        program it ran (`isolated` charges them)."""
        with turns:
            with cpu.metered() as spent:
                try:
                    out, media_type = op(data)
                except Refused as exc:
                    # Filled in when the block is left, before it is read.
                    exc.spent = spent
                    raise
            return out, media_type, spent.cpu_ms

    @app.post("/{op_name}")
    async def run(op_name: str, request: Request) -> Response:
        op = ops.get(op_name)
        if op is None:
            raise HTTPException(404, f"no operation {op_name!r}")
        declared = int(request.headers.get("content-length") or 0)
        if declared > MAX_BYTES:
            raise HTTPException(413, f"input over {MAX_BYTES} bytes")
        data = await request.body()
        if len(data) > MAX_BYTES:
            raise HTTPException(413, f"input over {MAX_BYTES} bytes")
        try:
            out, media_type, cpu_ms = await run_in_threadpool(work, op, data)
        except Refused as exc:
            spent = getattr(exc, "spent", None)
            raise HTTPException(422, str(exc)[:300], headers={
                cpu.HEADER: str(spent.cpu_ms or 0) if spent else "0"}) from None
        return Response(content=out, media_type=media_type,
                        headers={cpu.HEADER: str(cpu_ms)})

    return app


def which(program: str, env_var: str = "") -> str | None:
    """A program by an explicit setting first, then on PATH."""
    explicit = os.environ.get(env_var, "").strip() if env_var else ""
    if explicit:
        return explicit if Path(explicit).exists() else None
    return shutil.which(program)


def _charge(headers) -> None:
    """Charge the CPU a helper reports for a call to the item that made it."""
    try:
        cpu.charge_cpu(float((headers or {}).get(cpu.HEADER) or 0))
    except (TypeError, ValueError):
        pass      # a number we cannot read is no number


def _env_name(name: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in name).upper()


def _reason(exc: urllib.error.HTTPError) -> str:
    try:
        import json
        body = exc.read()
        detail = json.loads(body).get("detail") if body else None
        return str(detail or exc.reason or exc.code)[:300]
    except Exception:  # noqa: BLE001 -- a body that is not JSON
        return str(exc.reason or exc.code)[:300]


__all__ = ["CALL_TIMEOUT", "ENV_PREFIX", "HelperRefused", "HelperUnavailable",
           "MAX_BYTES", "PARALLEL", "Ran", "Refused", "call", "helper_app",
           "helper_url", "isolated", "ready", "which", "workdir"]
