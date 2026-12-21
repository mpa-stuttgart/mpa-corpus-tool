"""A plugin answers its door while it is working (2026-09-04).

The rule this holds is the one `/run` was taught on 2026-09-01: work belongs
in the threadpool, because a coroutine that computes holds the event loop and
a process that holds its event loop answers NOTHING — `GET /` and `/ready`
included. A kubelet reads that silence as "not ready", pulls the pod out of
its Service, and the caller gets a refused connection *instantly*, which
reads like a crash and is in fact a plugin busy doing exactly its job.

`/run` was fixed then; `/media` and `PUT /content` were left as they were, and
they are the same shape — a rendering rasterises a page, a store writes to a
disk that may be somebody's network share. `/media` is the worse of the two,
because it is the route the READER calls: a person paging through a report
takes the probe down with them.

The test does not read the source for `run_in_threadpool`. It blocks a handler
and asks the door a question while it is in there — the probe must come back
promptly AND the handler must still be waiting when it does, so a probe that
answered only because the handler gave up cannot pass.
"""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from mpa_plugin_sdk import Media, Plugin
from mpa_plugin_sdk.plugin import Result

#: Long enough that a blocked loop cannot finish inside the probe's patience,
#: short enough that a broken build fails in seconds instead of hanging.
HELD_S = 5.0
PROBE_PATIENCE_S = 2.0


class _Handle:
    """A handler held open from the test, and what happened to it."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.gave_up = threading.Event()

    def wait(self) -> None:
        self.started.set()
        if not self.release.wait(HELD_S):
            self.gave_up.set()


def _busy_plugin(held: _Handle) -> Plugin:
    plugin = Plugin(id="pdf", version="1")
    plugin.content_type("figure", name={"de": "Abbildung", "en": "Figure"},
                        visual="drawn")

    @plugin.node(kind="work", input_type="mpa/page", output_type="mpa/page")
    def _work(step, item):          # noqa: ARG001 -- the signature is the API
        held.wait()
        return Result(text="done")

    @plugin.media("figure")
    def _draw(step, item):          # noqa: ARG001 -- the signature is the API
        held.wait()
        return Media(data=b"\x89PNG", media_type="image/png")

    return plugin


async def _probe_while_busy(busy_call):
    """Fire the slow call, wait until it is really inside, then knock."""
    pytest.importorskip("fastapi")
    httpx = pytest.importorskip("httpx")
    from mpa_plugin_sdk import asgi_app

    held = _Handle()
    app = asgi_app(_busy_plugin(held), host="http://host.invalid", secret="")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport,
                                 base_url="http://plugin.invalid") as client:
        busy = asyncio.create_task(busy_call(client))
        try:
            for _ in range(int(HELD_S * 100)):
                if held.started.is_set():
                    break
                await asyncio.sleep(0.01)
            assert held.started.is_set(), "the handler never started"

            began = time.monotonic()
            probe = await client.get("/")
            took = time.monotonic() - began
        finally:
            held.release.set()
        await busy

    assert not held.gave_up.is_set(), (
        "the door only answered after the handler timed out — the loop was "
        "held for the whole call")
    assert took < PROBE_PATIENCE_S, f"the manifest took {took:.2f}s to answer"
    assert probe.status_code == 200, probe.text
    assert probe.json()["id"] == "pdf"


def test_a_drawing_does_not_make_the_plugin_deaf():
    """`POST /media` — the reader's route, and the one still on the loop."""
    async def draw(client):
        return await client.post("/media", json={
            "content_type": "pdf/figure",
            "item": {"id": 1, "type": "pdf/figure", "file_id": 1,
                     "locator": {"page_no": 1}}})

    asyncio.run(_probe_while_busy(draw))


def test_a_slice_does_not_make_the_plugin_deaf():
    """`POST /run` — fixed on 2026-09-01, kept honest here."""
    async def run(client):
        return await client.post("/run", json={
            "kind": "work", "step_key": "k", "params": {},
            "input_type": "mpa/page", "output_type": "mpa/page",
            "items": [{"id": 1, "file_id": 1}]})

    asyncio.run(_probe_while_busy(run))


# --- The door an orchestrator may actually knock on --------------------------
#
# Moving the work off the event loop was only half of it. `GET /` was declared
# `def`, so FastAPI ran it in the anyio THREADPOOL — the same pool `/run` and
# `/media` occupy for minutes at a time. With the pool full the probe waits for
# a slot, and a probe that waits is a probe that fails.
#
# And it could not be a cheap `httpGet` in the first place, because it is
# behind `X-Plugin-Secret` and a kubelet probe cannot read a Secret. So the
# deployed pdf-plugin probed itself by EXEC'ing a fresh CPython every fifteen
# seconds, inside its own cgroup, against a three-second budget — and reported
# 5425 Unhealthy events in three days for a process that answers in 0.01s when
# it is idle (2026-09-08).
#
# `/healthz` is the answer to the question a probe is really asking: is this
# process up and is its loop turning. Unauthenticated, `async`, and empty.

def _limited_pool(tokens: int):
    """Shrink the anyio threadpool for the duration of a test — a full pool
    with forty slots takes forty blocked handlers to demonstrate, and the
    property under test is "full", not "forty"."""
    import anyio.to_thread
    limiter = anyio.to_thread.current_default_thread_limiter()
    was = limiter.total_tokens
    limiter.total_tokens = tokens
    return limiter, was


def test_the_health_path_needs_no_secret():
    """A kubelet has no `X-Plugin-Secret` to present, which is the whole
    reason the deployed probe was an `exec` and not an `httpGet`."""
    pytest.importorskip("fastapi")
    httpx = pytest.importorskip("httpx")
    from mpa_plugin_sdk import asgi_app

    app = asgi_app(_busy_plugin(_Handle()), host="http://host.invalid",
                   secret="s3cret")

    async def ask():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport,
                base_url="http://plugin.invalid") as client:
            return (await client.get("/healthz"),
                    # Everything that says something about the corpus stays
                    # behind the secret.
                    await client.get("/"),
                    await client.get("/ready"))

    health, manifest, ready = asyncio.run(ask())
    assert health.status_code == 200, health.text
    assert health.json()["ok"] is True
    assert health.json()["plugins"] == ["pdf"]
    assert manifest.status_code == 401
    assert ready.status_code == 401


def test_the_health_path_answers_with_the_threadpool_full():
    """The failure as it happened: not a busy loop, a busy POOL."""
    async def scenario():
        pytest.importorskip("fastapi")
        httpx = pytest.importorskip("httpx")
        from mpa_plugin_sdk import asgi_app

        held = _Handle()
        app = asgi_app(_busy_plugin(held), host="http://host.invalid",
                       secret="")
        limiter, was = _limited_pool(1)
        transport = httpx.ASGITransport(app=app)
        try:
            async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://plugin.invalid") as client:
                busy = asyncio.create_task(client.post("/run", json={
                    "kind": "work", "step_key": "k", "params": {},
                    "input_type": "mpa/page", "output_type": "mpa/page",
                    "items": [{"id": 1, "file_id": 1}]}))
                try:
                    for _ in range(int(HELD_S * 100)):
                        if held.started.is_set():
                            break
                        await asyncio.sleep(0.01)
                    assert held.started.is_set(), "the handler never started"

                    began = time.monotonic()
                    probe = await client.get("/healthz")
                    took = time.monotonic() - began
                finally:
                    held.release.set()
                await busy
        finally:
            limiter.total_tokens = was

        assert not held.gave_up.is_set(), (
            "the probe only got through after the slice gave up its slot")
        assert took < PROBE_PATIENCE_S, f"/healthz took {took:.2f}s"
        assert probe.status_code == 200, probe.text

    asyncio.run(scenario())
