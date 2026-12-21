"""A helper: called by name, answering bytes, running its program in a box.

What the deployment adds — no network for the helper's pod — is the chart's
(`test_the_release_is_shielded.py`). What is here is the part every helper
shares: how a plugin finds and asks one, which failures are the item's and
which the slice's, and how a helper runs the program it wraps.
"""
from __future__ import annotations

import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

from mpa_plugin_sdk import helpers
from mpa_plugin_sdk.plugin import HostUnreachable


@pytest.fixture
def served(monkeypatch):
    """A helper with three operations, served for real, under the name `box`."""
    import uvicorn

    def upper(data: bytes) -> tuple[bytes, str]:
        return data.upper(), "text/plain"

    def picky(data: bytes) -> tuple[bytes, str]:
        raise helpers.Refused("not one I do")

    def broken(data: bytes) -> tuple[bytes, str]:
        raise RuntimeError("the program is missing")

    app = helpers.helper_app("box", {"upper": upper, "picky": picky,
                                     "broken": broken})
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    monkeypatch.setenv("MPA_HELPER_BOX", f"http://127.0.0.1:{port}")
    yield
    server.should_exit = True
    thread.join(5)


def test_a_helper_is_found_by_its_name_and_answers_bytes(served):
    assert helpers.call("box", "upper", b"abc") == b"ABC"
    assert helpers.ready("box") == (True, "")


def test_a_refusal_is_the_items(served):
    with pytest.raises(helpers.HelperRefused, match="not one I do"):
        helpers.call("box", "picky", b"abc")


def test_a_helper_in_trouble_is_the_slices(served):
    with pytest.raises(helpers.HelperUnavailable) as caught:
        helpers.call("box", "broken", b"abc")
    # Held and retried by the host like any unreachable service.
    assert isinstance(caught.value, HostUnreachable)


def test_a_helper_nobody_configured_is_not_reachable(monkeypatch):
    monkeypatch.delenv("MPA_HELPER_NOWHERE", raising=False)
    with pytest.raises(helpers.HelperUnavailable, match="MPA_HELPER_NOWHERE"):
        helpers.call("nowhere", "op", b"")
    assert helpers.ready("nowhere")[0] is False


def test_an_input_over_the_limit_is_refused_before_it_is_read(monkeypatch):
    monkeypatch.setattr(helpers, "MAX_BYTES", 4)
    client = TestClient(helpers.helper_app(
        "box", {"echo": lambda data: (data, "text/plain")}))
    assert client.post("/echo", content=b"0123456789").status_code == 413
    assert client.post("/echo", content=b"012").content == b"012"
    assert client.post("/nothing", content=b"").status_code == 404


def test_the_program_inherits_no_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("MPA_PLUGIN_SECRET", "do-not-pass-me")
    ran = helpers.isolated(
        [sys.executable, "-c", "import os; print(os.environ.get('MPA_PLUGIN_SECRET'))"],
        cwd=tmp_path, timeout=30)
    assert ran.returncode == 0 and ran.stdout.strip() == "None"


def test_a_program_over_its_time_is_killed_with_what_it_started(tmp_path):
    script = ("import subprocess, sys, time;"
              "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
              "time.sleep(60)")
    started = time.monotonic()
    ran = helpers.isolated([sys.executable, "-c", script], cwd=tmp_path,
                           timeout=1)
    assert ran.timed_out and time.monotonic() - started < 10


def test_a_program_is_held_to_its_memory(tmp_path):
    ran = helpers.isolated(
        [sys.executable, "-c", "b = bytearray(1024 * 1024 * 1024)"],
        cwd=tmp_path, timeout=30, memory_bytes=256 * 1024 * 1024)
    assert ran.returncode != 0 and "MemoryError" in ran.stderr
