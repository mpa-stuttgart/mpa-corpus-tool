"""Every result line says what its item cost: `cpu_ms` and `ms`.

The host attributes compute to the group whose holdings an item belongs to,
and one plugin serves every group, so the plugin measures per item: the
item's own thread on its CPU clock, plus what processes and helpers it ran
charged to it (`charge_cpu`). Waiting is not compute.
"""
from __future__ import annotations

import sys
import threading
import time

import pytest

from mpa_plugin_sdk import charge_cpu, cpu, helpers
from mpa_plugin_sdk import plugin as P
from mpa_plugin_sdk.plugin import Plugin, Result


def _busy(seconds: float) -> None:
    until = time.thread_time() + seconds
    while time.thread_time() < until:
        pass


def _plugin(handler, monkeypatch, parallel=1) -> Plugin:
    monkeypatch.setattr(P, "PARALLEL", parallel)
    p = Plugin(id="t", version="2026-12-16.1")
    p.node(kind="work", input_type="mpa/page", output_type="mpa/page",
           outputs=("out", "error"))(handler)
    return p


def _slice(n: int) -> dict:
    return {"kind": "work", "step_key": "k", "params": {},
            "input_type": "mpa/page", "output_type": "mpa/page",
            "items": [{"id": i, "file_id": 1} for i in range(1, n + 1)]}


@pytest.mark.parametrize("parallel", [1, 4])
def test_a_result_line_carries_its_items_cpu(monkeypatch, parallel):
    def handler(step, item):
        _busy(0.02 * item["id"])
        return Result(text="x")

    lines = _plugin(handler, monkeypatch, parallel).run(_slice(3))["results"]
    cost = {r["item_id"]: r["cpu_ms"] for r in lines}
    assert cost[1] >= 15 and cost[3] >= 55
    assert cost[3] > cost[1]
    assert all(r["ms"] >= r["cpu_ms"] - 5 for r in lines)


def test_waiting_costs_no_cpu(monkeypatch):
    def handler(step, item):
        time.sleep(0.05)
        return "x"

    [line] = _plugin(handler, monkeypatch).run(_slice(1))["results"]
    assert line["cpu_ms"] < 20 <= line["ms"]


def test_what_a_child_process_spent_is_charged_to_the_item(monkeypatch):
    def handler(step, item):
        charge_cpu(400)
        charge_cpu(100)
        return "x"

    [line] = _plugin(handler, monkeypatch).run(_slice(1))["results"]
    assert line["cpu_ms"] >= 500


def test_a_failed_item_says_what_it_cost_too(monkeypatch):
    def handler(step, item):
        charge_cpu(250)
        raise ValueError("unreadable")

    [line] = _plugin(handler, monkeypatch).run(_slice(1))["results"]
    assert line["outcome"] == "error" and line["cpu_ms"] >= 250


def test_a_charge_outside_an_item_goes_nowhere():
    charge_cpu(1000)      # no meter: a viewer's rendition, a test


def test_a_slice_handler_shares_its_cpu_evenly(monkeypatch):
    def handler(step, items):
        charge_cpu(300)
        return {item["id"]: Result(text="x") for item in items}

    lines = _plugin(handler, monkeypatch).run(_slice(3))["results"]
    assert [r["cpu_ms"] >= 100 for r in lines] == [True] * 3
    assert len({r["cpu_ms"] for r in lines}) == 1


def test_a_fanned_out_thread_charges_in_a_copy_of_the_context(monkeypatch):
    import contextvars

    def handler(step, item):
        worker = threading.Thread(target=contextvars.copy_context().run,
                                  args=(charge_cpu, 700))
        worker.start()
        worker.join()
        return "x"

    [line] = _plugin(handler, monkeypatch).run(_slice(1))["results"]
    assert line["cpu_ms"] >= 700


# --- a child process, reaped with its usage ---------------------------------------

_SPIN = "import time\nend = time.process_time() + 0.2\nwhile time.process_time() < end: pass\n"


def _start(code: str):
    import subprocess
    return subprocess.Popen([sys.executable, "-c", code],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)


def test_finish_reads_the_cpu_of_the_child_it_reaps():
    import os
    import signal
    process = _start(_SPIN + "import sys; sys.stdout.write(sys.stdin.read())")
    done = cpu.finish(process, b"hallo", 30,
                      lambda pid: os.kill(pid, signal.SIGKILL))
    assert done.returncode == 0 and done.stdout == b"hallo"
    assert done.cpu_ms >= 150 and not done.timed_out
    assert process.returncode == 0       # Popen knows it is reaped


def test_a_killed_child_still_says_what_it_spent():
    import os
    import signal
    process = _start(_SPIN + "while True: pass\n")
    done = cpu.finish(process, None, 0.5,
                      lambda pid: os.kill(pid, signal.SIGKILL))
    assert done.timed_out and done.returncode == -signal.SIGKILL
    assert done.cpu_ms >= 150


# --- a helper answers what its program cost ---------------------------------------

def _spinning(tmp_path):
    def op(data: bytes) -> tuple[bytes, str]:
        ran = helpers.isolated([sys.executable, "-c", _SPIN], cwd=tmp_path,
                               timeout=30)
        assert ran.returncode == 0
        return data, "text/plain"

    def refusing(data: bytes) -> tuple[bytes, str]:
        helpers.isolated([sys.executable, "-c", _SPIN], cwd=tmp_path,
                         timeout=30)
        raise helpers.Refused("not this one")
    return {"spin": op, "refuse": refusing}


def test_a_helper_answers_its_programs_cpu_in_a_header(tmp_path):
    from fastapi.testclient import TestClient
    client = TestClient(helpers.helper_app("box", _spinning(tmp_path)))
    answer = client.post("/spin", content=b"abc")
    assert answer.status_code == 200 and answer.content == b"abc"
    assert int(answer.headers[cpu.HEADER]) >= 150
    refused = client.post("/refuse", content=b"abc")
    assert refused.status_code == 422
    assert int(refused.headers[cpu.HEADER]) >= 150


def test_calling_a_helper_charges_the_item(tmp_path, monkeypatch):
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(
        helpers.helper_app("box", _spinning(tmp_path)), host="127.0.0.1",
        port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    monkeypatch.setenv("MPA_HELPER_BOX", f"http://127.0.0.1:{port}")
    try:
        with cpu.metered() as spent:
            assert helpers.call("box", "spin", b"abc") == b"abc"
            with pytest.raises(helpers.HelperRefused):
                helpers.call("box", "refuse", b"abc")
        assert spent.cpu_ms >= 300
    finally:
        server.should_exit = True
        thread.join(5)
