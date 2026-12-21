"""A reader that stops taking holds back its own file, and nobody else's.

The chunks of a file an agent sends arrive on the event loop and are taken by
a worker thread. They used to wait in a bounded `queue.Queue`, put from the
loop: when the reader stopped taking — a browser that aborted a large file,
which pdf.js does on every first load — the 65th chunk blocked the loop, and
with it every request of the process, the health check included (2026-10-23).

Then the loop waited for room as a coroutine. That held only the socket — but
the socket carries every transfer of the agent, so one reader that fell behind
stopped all of them: one slow reader among eight took the channel from 1 GB/s
to 19 MB/s, and a full re-analysis was fed through it at 10-28 MB/s
(2026-12-19). Now each transfer has credit: the agent sends `STREAM_WINDOW`
chunks ahead and one more for every chunk its reader takes, so a chunk always
has room and the loop never waits for a reader.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest

from backend.services.corpus import channel


class FakeSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_text(self, text):
        self.sent.append(json.loads(text))

    def told(self, event: str) -> list[dict]:
        return [m["args"] for m in self.sent if m.get("ev") == event]


def _connection(loop) -> channel.Connection:
    return channel.Connection(FakeSocket(), loop,
                              channel.Instance(plugin_id="dir", instance_id="lab"))


async def _open(connection, take=None, args=None):
    """Start a read in a thread; `take` decides what the reader does with it."""
    known = set(connection._streams)
    stream = connection.stream("read", {"path": "gross.pdf", **(args or {})})
    reader = threading.Thread(target=take, args=(stream,), daemon=True)
    reader.start()
    while not set(connection._streams) - known:
        await asyncio.sleep(0.01)
    return next(iter(set(connection._streams) - known)), reader


async def _until(predicate, patience: float = 5) -> None:
    deadline = time.monotonic() + patience
    while not predicate():
        assert time.monotonic() < deadline, "waited in vain"
        await asyncio.sleep(0.01)


def test_a_read_asks_for_a_window():
    async def main():
        connection = _connection(asyncio.get_running_loop())
        await _open(connection, take=lambda s: next(s, None))
        # The stream is known before its `read` is sent, which the reader's
        # thread hands to the loop: wait for the message, not the stream.
        sent = connection._socket.sent
        await _until(lambda: any(m.get("op") == "read" for m in sent))
        return sent

    sent = asyncio.run(main())
    read = next(m for m in sent if m.get("op") == "read")
    assert read["args"]["window"] == channel.STREAM_WINDOW


def test_a_reader_that_stopped_holds_back_only_its_own_file():
    """One reader takes nothing; a second transfer on the same socket still
    gets every chunk, and the loop never waits."""
    got: list[bytes] = []

    def stalls(stream):
        next(stream)
        time.sleep(30)

    def takes(stream):
        got.extend(stream)

    async def main():
        connection = _connection(asyncio.get_running_loop())
        stalled, _ = await _open(connection, take=stalls)
        flowing, reader = await _open(connection, take=takes)
        socket = connection._socket

        # The stalled transfer is sent its window and nothing more.
        for _ in range(channel.STREAM_WINDOW):
            await asyncio.wait_for(
                connection.handle_bytes(stalled.encode() + b"s"), timeout=0.5)
        # The other one goes on, paced by its own credit.
        sent = 0
        total = channel.STREAM_WINDOW * 5
        while sent < total:
            granted = channel.STREAM_WINDOW + sum(
                a["chunks"] for a in socket.told("more") if a["id"] == flowing)
            for _ in range(min(granted, total) - sent):
                await asyncio.wait_for(connection.handle_bytes(
                    flowing.encode() + sent.to_bytes(4, "big")), timeout=0.5)
                sent += 1
            await asyncio.sleep(0.01)
        await connection.handle_text(f'{{"id": "{flowing}", "ok": true}}', None)
        await asyncio.to_thread(reader.join, 5)
        return socket, stalled

    socket, stalled = asyncio.run(main())
    assert [int.from_bytes(p, "big") for p in got] == \
        list(range(channel.STREAM_WINDOW * 5))
    # The stalled reader took one chunk, which is less than half a window:
    # no credit for it.
    assert not [a for a in socket.told("more") if a["id"] == stalled]


def test_credit_follows_the_reader():
    """Credit comes back in halves of the window as the reader takes."""
    taken: list[bytes] = []
    step = threading.Event()

    def stepwise(stream):
        for piece in stream:
            taken.append(piece)
            step.wait(5)
            step.clear()

    async def main():
        connection = _connection(asyncio.get_running_loop())
        ident, reader = await _open(connection, take=stepwise)
        for _ in range(channel.STREAM_WINDOW):
            await connection.handle_bytes(ident.encode() + b"x")
        await _until(lambda: len(taken) == 1)
        assert not connection._socket.told("more")
        half = max(1, channel.STREAM_WINDOW // 2)
        for n in range(half):
            step.set()
            await _until(lambda: len(taken) == n + 2 or
                         len(taken) == channel.STREAM_WINDOW)
        await _until(lambda: connection._socket.told("more"))
        step.set()
        connection.fail_all("done")
        await asyncio.to_thread(reader.join, 5)
        return connection._socket.told("more"), ident

    more, ident = asyncio.run(main())
    assert more[0] == {"id": ident,
                       "chunks": max(1, channel.STREAM_WINDOW // 2)}


def test_a_reader_that_closed_cancels_the_transfer():
    async def main():
        connection = _connection(asyncio.get_running_loop())
        ident, reader = await _open(connection, take=lambda s: (next(s), s.close()))
        await connection.handle_bytes(ident.encode() + b"first")
        await asyncio.to_thread(reader.join, 5)
        assert ident not in connection._streams
        await _until(lambda: connection._socket.told("cancel"))
        # A frame that was already on its way for the closed transfer.
        await asyncio.wait_for(
            connection.handle_bytes(ident.encode() + b"late"), timeout=1)
        return connection._socket.told("cancel"), ident

    cancels, ident = asyncio.run(main())
    assert cancels == [{"id": ident}]


def test_a_finished_transfer_is_not_cancelled():
    async def main():
        connection = _connection(asyncio.get_running_loop())
        ident, reader = await _open(connection, take=lambda s: list(s))
        await connection.handle_bytes(ident.encode() + b"all")
        await connection.handle_text(f'{{"id": "{ident}", "ok": true}}', None)
        await asyncio.to_thread(reader.join, 5)
        await asyncio.sleep(0.05)
        return connection._socket.told("cancel")

    assert asyncio.run(main()) == []


def test_an_agent_that_overruns_its_credit_is_stopped():
    received: list = []

    def keeps(stream):
        try:
            next(stream)
            time.sleep(0.3)
            received.extend(stream)
        except channel.ChannelError as exc:
            received.append(exc)

    async def main():
        connection = _connection(asyncio.get_running_loop())
        ident, reader = await _open(connection, take=keeps)
        for _ in range(channel.STREAM_WINDOW + 2):
            await connection.handle_bytes(ident.encode() + b"x")
        await asyncio.to_thread(reader.join, 5)
        return connection, ident

    connection, ident = asyncio.run(main())
    assert ident not in connection._streams
    assert connection._socket.told("cancel") == [{"id": ident}]
    assert isinstance(received[-1], channel.ChannelError)


@pytest.mark.parametrize("outcome", [None, channel.ChannelError("gone")])
def test_the_end_of_a_transfer_never_waits_for_room(outcome):
    transfer = channel._Transfer(lambda n: None)
    for _ in range(channel.STREAM_WINDOW):
        assert transfer.put(b"x")
    transfer.finish(outcome)        # one past the window, and the last
    assert transfer._chunks[-1] is outcome


def test_a_span_is_asked_of_the_agent_as_a_span(monkeypatch):
    """A probe of the first byte, and a resumed fetch, name their span; read
    from byte 0 each was the whole file down the socket, thrown away."""
    from mpa_corpus import storage

    asked = {}

    class Connection:
        def stream(self, op, args):
            asked.update(args, op=op)
            return iter([b"x"])

    monkeypatch.setattr(channel, "get", lambda instance: Connection())
    store = storage.PluginStorage("dir", [{"priority": 1}], channel.TRANSPORT,
                                  endpoint="/content")
    assert b"".join(store.stream_range("lab/a/gross.pdf", 7, 1)) == b"x"
    assert asked == {"op": "read", "path": "a/gross.pdf", "offset": 7,
                     "length": 1}


def test_a_transport_without_spans_reads_past_the_head():
    from mpa_corpus import storage

    class Http:
        pass

    store = storage.PluginStorage("pdf", [{"priority": 1}], Http())
    assert store.stream_range("a.pdf", 0, 1) is None
