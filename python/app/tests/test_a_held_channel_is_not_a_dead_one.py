"""A channel the host holds on purpose is not a dead agent (2026-12-16).

The host applies back-pressure to an agent: once `channel.EVENT_BACKLOG`
reports wait, the loop that reads the socket waits too, and so does it while a
reader has not taken its chunks. uvicorn's keepalive did not know: its pong
deadline (20 s) ran on while the host was not reading, the pong sat behind the
frames nobody took, and the channel was closed as "keepalive ping timeout".
The agent reconnected and walked its share again from the start — a listing of
125,000 files stuck at 17,542, a close every ninety seconds.

So the server sends no pings, and the channel keeps itself alive: it asks an
agent that has been silent, and counts silence only while the host reads.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from backend.api.routes import connect as route
from backend.services.corpus import channel

ROOT = Path(__file__).resolve().parents[3]
BEAT = 0.1


@pytest.fixture(autouse=True)
def _short_keepalive(monkeypatch):
    monkeypatch.setattr(channel, "KEEPALIVE_S", BEAT)
    yield
    channel.reset()


class Agent:
    """The socket as the read loop sees it: frames queued by the test, and
    what the host sent. With `answers`, every ping is answered."""

    def __init__(self, answers: bool = False) -> None:
        self.frames: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.answers = answers

    async def receive(self):
        return await self.frames.get()

    async def send_text(self, text):
        message = json.loads(text)
        self.sent.append(message)
        if self.answers and message.get("op") == "ping":
            self.say({"id": message["id"], "ok": True, "result": {}})

    def say(self, message: dict) -> None:
        self.frames.put_nowait({"type": "websocket.receive",
                                "text": json.dumps(message)})

    def pings(self) -> int:
        return sum(1 for m in self.sent if m.get("op") == "ping")


def _connection(socket, loop):
    return channel.Connection(socket, loop, channel.Instance(
        plugin_id="dir", instance_id="labor"))


def _listing_message(n: int) -> dict:
    return {"ev": "inventory", "args": {"project_id": 1, "listing": "7",
                                        "final": False, "entries": []}}


def test_silence_does_not_count_while_the_host_holds_a_frame():
    connection = _connection(Agent(), loop=None)
    connection.hold()
    assert connection.silence() == 0.0
    connection.release()
    assert connection.silence() < BEAT


def test_a_back_pressured_channel_is_kept_and_not_asked():
    """The backlog is full and nothing drains it, for many times the
    keepalive: the read loop waits, the agent is never asked and never taken
    for dead. Once the backlog drains and the agent then falls silent, it is
    asked, and given up on only when it says nothing to that either."""

    async def scenario():
        loop = asyncio.get_running_loop()
        agent = Agent()
        connection = _connection(agent, loop)
        connection.events = asyncio.Queue(maxsize=1)
        for n in range(5):
            agent.say(_listing_message(n))
        reader = asyncio.create_task(route._read_until_gone(
            agent, connection, "dir", connection.instance))
        keeper = asyncio.create_task(route._keep_alive(connection))

        await asyncio.sleep(10 * BEAT)
        assert not keeper.done() and not reader.done()
        assert agent.pings() == 0
        assert connection.events.full()

        # The backlog drains; the agent has nothing more to say.
        while not agent.frames.empty() or not connection.events.empty():
            await connection.events.get()
            await asyncio.sleep(0)
        await asyncio.wait_for(keeper, 20 * BEAT)
        assert agent.pings() >= 1
        reader.cancel()

    asyncio.run(scenario())


def test_an_agent_that_answers_is_kept():
    async def scenario():
        loop = asyncio.get_running_loop()
        agent = Agent(answers=True)
        connection = _connection(agent, loop)
        reader = asyncio.create_task(route._read_until_gone(
            agent, connection, "dir", connection.instance))
        keeper = asyncio.create_task(route._keep_alive(connection))
        await asyncio.sleep(15 * BEAT)
        assert agent.pings() >= 2 and not keeper.done()
        keeper.cancel()
        reader.cancel()

    asyncio.run(scenario())


def test_the_server_sends_no_pings_of_its_own(monkeypatch):
    """Every way the backend is started turns uvicorn's keepalive off: the
    image for the chart and compose (their command is the `uvicorn` CLI, which
    reads `UVICORN_*`), and `backend.cli.serve` for `uv run dev`/`serve`."""
    dockerfile = (ROOT / "deploy" / "Dockerfile.backend").read_text()
    assert re.search(r"^ENV UVICORN_WS_PING_INTERVAL=0$", dockerfile, re.M)
    for launcher in (ROOT / "deploy" / "helm" / "mpa-corpus" / "templates"
                     / "backend.yaml", ROOT / "deploy" / "compose"
                     / "compose.yaml"):
        assert "ws-ping" not in launcher.read_text()
        assert "UVICORN_WS_PING" not in launcher.read_text()

    import uvicorn

    from backend import cli
    seen: dict = {}
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: seen.update(kw))
    monkeypatch.setattr(cli, "_load_dotenv", lambda: None)
    cli.serve()
    assert seen.get("ws_ping_interval") == 0
