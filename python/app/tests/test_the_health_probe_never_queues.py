"""The liveness probe must be answered on the event loop, never out of the
worker threadpool.

Starlette runs a plain `def` endpoint — and the body of every streaming
response — in the anyio worker threadpool. A research turn drains its SSE
generator through `iterate_in_threadpool`, so it pins one worker for its whole
duration; measured 2026-09-01 on the live instance at 726 s for one broad
question. The browser's own polling routes are sync as well and queue in the
same pool.

The probe allows a single second and kills the container after five misses, so
a `def` health check turns "several people are researching at once" into "the
kubelet SIGKILLs the backend", which takes every in-flight chat down with it.
That was observed live the same day (`Liveness probe failed: context deadline
exceeded`, exit 137, restart 1).

A one-keyword regression here is invisible in review — the handler reads
identically — and invisible in operation until the instance is busy, which is
exactly when it must not happen. Hence a test and not an agreement.
"""
from __future__ import annotations

import inspect


def test_health_is_answered_on_the_event_loop():
    from backend.api.routes import models as models_route

    assert inspect.iscoroutinefunction(models_route.api_health), (
        "/api/health must be `async def`: a sync handler is run in the anyio"
        " worker threadpool and queues behind long-running research streams,"
        " which is how the liveness probe kills a busy backend."
    )


def test_health_does_no_io():
    """It exists to prove the process is alive, so it must not depend on
    anything that can be slow or down — a probe that touches the database
    turns one slow query into a restart loop."""
    from backend.api.routes import models as models_route

    src = inspect.getsource(models_route.api_health)
    body = src.split('"""')[-1]
    for forbidden in ("connect(", "urlopen", "requests.", "execute("):
        assert forbidden not in body, (
            f"/api/health must not do I/O, found {forbidden!r}")
