"""An agent's reports are applied beside its socket, not in its way, and a
listing in many messages is one listing (2026-10-04).

Restarting an agent over a share of thousands of files had two effects a
person saw: a file they opened took seconds to arrive, and then did not arrive
at all, because it had been deleted. Both came from the platform's half of
the socket:

* the loop that reads the socket applied every report of the agent to the
  database before it read the next frame — and the bytes of an open file come
  in on the same socket, behind forty listing messages;
* each listing message was judged on its own, so the final one, holding the
  last few files, said that everything the others had named was gone.
"""
from __future__ import annotations

import asyncio
import json
import threading

import pytest

from backend.api.routes import connect as route
from backend.services.corpus import channel, mirrors
from mpa_corpus import tree

ID = "0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def _clean():
    yield
    channel.reset()


class FakeSocket:
    async def send_text(self, text):
        pass


def _connection(loop):
    instance = channel.Instance(plugin_id="dir", instance_id="labor")
    return channel.Connection(FakeSocket(), loop, instance)


def test_an_answer_gets_through_while_a_listing_is_being_applied(monkeypatch):
    """A listing message whose database work has not finished does not stop
    the next frame — here, the answer a reader is waiting for."""
    gate = threading.Event()
    applied: list[str] = []

    def apply_slowly(connection, event, args):
        gate.wait(5)
        applied.append(event)

    monkeypatch.setattr(route, "_apply_event", apply_slowly)

    async def scenario():
        loop = asyncio.get_running_loop()
        connection = _connection(loop)
        worker = asyncio.create_task(route._apply_events(connection))
        answer = loop.create_future()
        connection._pending[ID] = answer
        for n in range(3):
            await connection.handle_text(json.dumps({
                "ev": "inventory", "args": {"project_id": 1, "entries": [],
                                            "listing": "7", "final": n == 2}}),
                route._on_event)
        await connection.handle_text(
            json.dumps({"id": ID, "ok": True, "result": {"files": 0}}),
            route._on_event)
        # Answered while the first listing message is still being written.
        assert answer.done() and applied == []
        gate.set()
        for _ in range(100):
            if len(applied) == 3:
                break
            await asyncio.sleep(0.02)
        worker.cancel()
        # And the reports were applied after all, in the order they came.
        assert applied == ["inventory"] * 3

    asyncio.run(scenario())


def test_a_listing_in_many_messages_deletes_only_what_none_of_them_named(db):
    """Through the route's own application, with a listing id: three messages
    of one listing keep every file they named, and the one that is no longer
    on the share goes."""
    conn = db.connect()
    pid = tree.create_project(conn, "Freigabe")
    mirrors.bind(conn, pid, "dir", "labor", "freigabe")
    conn.commit()

    def entry(name):
        return {"path": name, "size": 10, "revision": "r1",
                "content_type": "text/csv"}

    names = [f"ordner-{i % 3}/akte-{i}.csv" for i in range(9)]
    connection = _connection(loop=None)

    def listing(ident, files):
        pages = [files[i:i + 4] for i in range(0, len(files), 4)]
        for n, page in enumerate(pages):
            route._apply_event(connection, "inventory", {
                "project_id": pid, "entries": [entry(f) for f in page],
                "listing": ident, "final": n == len(pages) - 1})

    listing("1", names)
    ids = {r["path_in_project"]: r["id"] for r in conn.execute(
        "SELECT id, path_in_project FROM files WHERE project_id = ?", (pid,))}
    listing("2", [n for n in names if n != "ordner-2/akte-5.csv"])
    after = {r["path_in_project"]: r["id"] for r in conn.execute(
        "SELECT id, path_in_project FROM files WHERE project_id = ?", (pid,))}
    expected = {k: v for k, v in ids.items() if k != "ordner-2/akte-5.csv"}
    # Every file keeps its row — and its id, which citations hang on.
    assert after == expected
    # A finished listing leaves nothing behind on the connection.
    assert connection.listings == {}
    conn.close()


def test_an_agent_without_listing_ids_is_read_as_one_listing_per_final(db):
    """An agent built before listings had ids still lists in batches. Every
    inventory message of a project up to its final one is taken for one
    listing, which is what that agent meant."""
    conn = db.connect()
    pid = tree.create_project(conn, "Alt")
    mirrors.bind(conn, pid, "dir", "labor", "alt")
    conn.commit()
    connection = _connection(loop=None)
    for n, name in enumerate(["a.csv", "b.csv", "c.csv"]):
        route._apply_event(connection, "inventory", {
            "project_id": pid, "final": n == 2,
            "entries": [{"path": name, "size": 1, "revision": "r",
                         "content_type": "text/csv"}]})
    assert sorted(r["path_in_project"] for r in conn.execute(
        "SELECT path_in_project FROM files WHERE project_id = ?", (pid,))) \
        == ["a.csv", "b.csv", "c.csv"]
    conn.close()


def test_a_change_report_deletes_nothing(db):
    """The watcher's reports name what moved, never what the share holds."""
    conn = db.connect()
    pid = tree.create_project(conn, "Freigabe")
    mirrors.bind(conn, pid, "dir", "labor", "freigabe")
    conn.commit()
    connection = _connection(loop=None)
    files = [{"path": n, "size": 1, "revision": "r", "content_type": "text/csv"}
             for n in ("a.csv", "b.csv")]
    route._apply_event(connection, "inventory", {
        "project_id": pid, "entries": files, "listing": "1", "final": True})
    route._apply_event(connection, "changed", {
        "project_id": pid, "entries": files[:1], "final": True})
    assert len(conn.execute("SELECT id FROM files WHERE project_id = ?",
                            (pid,)).fetchall()) == 2
    conn.close()
