"""The content door has threads of its own (2026-12-18).

Every plugin of the fleet reads its files through `/api/content`. The route
was synchronous and its body a plain iterator, so its setup and every chunk of
every transfer ran in Starlette's one default pool of 40 threads, beside every
other synchronous route — and nothing raised the 40. At 99 slices the plugins
sat at 3 millicores waiting on bytes and 64 fetches timed out in ten minutes.

The route is asynchronous, a transfer is read in a pool of its own
(`MPA_CONTENT_TRANSFERS`), an abandoned body is closed, and the API's own pool
is as wide as the deployment says (`MPA_API_THREADS`).
"""
from __future__ import annotations

import asyncio
import inspect

import anyio

from backend import api
from backend.api.routes import content


def test_the_content_route_is_asynchronous():
    assert inspect.iscoroutinefunction(content.api_content)


def test_the_api_pool_is_as_wide_as_the_deployment_says(monkeypatch):
    monkeypatch.setattr(api, "API_THREADS", 321)

    async def widened():
        api._widen_the_thread_pool()
        return anyio.to_thread.current_default_thread_limiter().total_tokens

    assert anyio.run(widened) == 321


def test_a_transfer_is_read_in_its_own_pool(monkeypatch):
    monkeypatch.setattr(content, "_transfers", anyio.CapacityLimiter(2))
    seen: list[int] = []

    def chunks():
        for chunk in (b"a", b"b", b"c"):
            seen.append(content._transfers.borrowed_tokens)
            yield chunk

    async def read():
        return [c async for c in content._transferred(chunks())]

    assert anyio.run(read) == [b"a", b"b", b"c"]
    assert seen == [1, 1, 1]


def test_an_abandoned_transfer_closes_its_body():
    closed = []

    def chunks():
        try:
            while True:
                yield b"x" * 10
        finally:
            closed.append(True)

    async def read_one_and_leave():
        body = content._transferred(chunks())
        await body.__anext__()
        await body.aclose()

    asyncio.run(read_one_and_leave())
    assert closed == [True]
