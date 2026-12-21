"""The door an agent knocks on — `/api/connect/{plugin_id}`.

A plugin that this deployment runs is an address the host dials. An agent that
mirrors a directory on somebody's workstation is not: it sits behind a router,
its address is a DHCP lease, and the only thing it can reliably do is call out.
So it opens a socket here and keeps it, and the host asks its questions down
that socket. The direction of the CALL is inverted; nothing else is.

The socket is not a second contract. What travels on it is the same manifest,
the same refusals and the same byte verbs as over HTTP — see
`backend.services.corpus.connect`.

**Authentication is the plugin's own secret**, the one already configured for
its id in `MPA_PLUGIN_SECRETS`, presented as a header on the handshake. An
agent whose plugin id has no secret configured is refused unless the deployment
has deliberately turned that off: an open socket that mirrors a directory into
the corpus is not a thing to leave unlocked by accident.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
import time

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect

from backend.api.deps import require_admin
from backend.data import connect as db_connect
from backend.services.corpus import channel
from backend.services.corpus import mirrors, plugins

router = APIRouter()
_log = logging.getLogger("backend.connect")

#: Development only: accept an agent for a plugin id that has no secret. The
#: dev instance runs everything on one machine and configures no secrets; a
#: deployment that sets this deliberately gets what it asked for and a warning
#: in the log every time an agent connects.
ALLOW_UNSECURED = os.environ.get("MPA_CONNECT_ALLOW_UNSECURED", "0") == "1"


def _authorised(plugin_id: str, presented: str | None) -> bool:
    expected = plugins.secret_for(plugin_id)
    if not expected:
        if ALLOW_UNSECURED:
            _log.warning("connect: %s has no secret configured and unsecured"
                         " connections are allowed", plugin_id)
            return True
        return False
    return bool(presented) and hmac.compare_digest(presented, expected)


async def _handshake(socket: WebSocket, plugin_id: str) -> dict | None:
    """Accept the socket and read the agent's hello; None when it was refused
    and the socket is already closed."""
    presented = socket.headers.get("x-plugin-secret")
    if not _authorised(plugin_id, presented):
        # Closed before accepting: an agent with the wrong secret never gets to
        # send a frame, and the log line is the only trace it leaves.
        _log.warning("connect: refused an agent for %r", plugin_id)
        await socket.close(code=4401)
        return None
    await socket.accept()

    try:
        hello = await asyncio.wait_for(socket.receive_json(), timeout=30)
    except Exception:      # noqa: BLE001 -- a silent or babbling client
        await socket.close(code=4400)
        return None
    if str(hello.get("channel") or "").split(".")[0] != channel.CHANNEL.split(".")[0]:
        await socket.send_json({"ev": "refused", "args": {
            "reason": f"this host speaks channel {channel.CHANNEL}"}})
        await socket.close(code=4426)
        return None
    return hello


def _instance_of(plugin_id: str, hello: dict) -> channel.Instance:
    return channel.Instance(
        plugin_id=plugin_id,
        instance_id=str(hello.get("instance") or "").strip() or f"{plugin_id}-1",
        name=str(hello.get("name") or ""),
        roots=tuple(hello.get("roots") or ()),
        uploads=bool(hello.get("uploads")),
        connected_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )


async def _read_until_gone(socket: WebSocket, connection, plugin_id: str,
                           instance) -> None:
    """The read loop of one connection: frames in until the socket goes.

    Bytes never wait: the agent sends a transfer only as far ahead as its
    reader has room (`channel.STREAM_WINDOW`), so one reader that falls behind
    holds back its own file and not the loop every other file arrives on. A
    report may wait for room in the backlog (`channel.EVENT_BACKLOG`), and
    while it does the loop does not read: `hold`/`release` tell the keepalive
    so (`_keep_alive`)."""
    try:
        while True:
            message = await socket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            connection.hold()
            try:
                if (text := message.get("text")) is not None:
                    await connection.handle_text(text, _on_event)
                elif (data := message.get("bytes")) is not None:
                    await connection.handle_bytes(data)
            finally:
                connection.release()
    except WebSocketDisconnect:
        pass
    except Exception as exc:      # noqa: BLE001
        _log.warning("connect: %s/%s dropped — %s", plugin_id,
                     instance.instance_id, exc)


async def _keep_alive(connection) -> None:
    """Return when the agent has gone silent: asked after `KEEPALIVE_S` of
    silence, and silent for as long again after the question.

    Silence counts only while the host reads (`Connection.silence`). The host
    stops reading on purpose — a full backlog of reports — and then nothing the agent sends can arrive, its answer
    least of all. A deadline that ran through that was a deadline for the
    host's own work: uvicorn's pong timeout, which closed every held channel
    after twenty seconds and had its agent walk its share again from the
    start (2026-12-16). A deadline for silence it is, then, and the server
    sends no pings of its own (`channel.KEEPALIVE_S`)."""
    wait = channel.KEEPALIVE_S
    asked: float | None = None
    while True:
        await asyncio.sleep(wait / 4)
        if connection.silence() < wait:
            asked = None
            continue
        now = time.monotonic()
        if asked is None:
            asked = now
            try:
                # Bounded: a write that does not go out is an agent that is
                # not reading either.
                await asyncio.wait_for(connection.ping(), wait)
            except Exception:      # noqa: BLE001 -- the socket is gone or stuck
                return
            continue
        if now - asked >= wait and connection.silence() >= now - asked:
            return


@router.websocket("/api/connect/{plugin_id}")
async def api_connect(socket: WebSocket, plugin_id: str) -> None:
    hello = await _handshake(socket, plugin_id)
    if hello is None:
        return

    loop = asyncio.get_running_loop()
    instance = _instance_of(plugin_id, hello)
    connection = channel.Connection(socket, loop, instance)

    # The manifest arrives with the handshake rather than being fetched: there
    # is nothing to fetch it FROM. It goes through exactly the same believing
    # and refusing as one that was.
    manifest = hello.get("manifest") or {}
    state, reason = await loop.run_in_executor(
        None, _adopt, plugin_id, manifest)
    if state == "refused":
        await socket.send_json({"ev": "refused", "args": {"reason": reason}})
        await socket.close(code=4403)
        _log.error("connect: %s refused — %s", plugin_id, reason)
        return

    channel.register(connection)
    channel.TRANSPORT.manifests[plugin_id] = manifest
    _log.info("connect: %s/%s is here (%d roots, uploads=%s)", plugin_id,
              instance.instance_id, len(instance.roots), instance.uploads)
    await socket.send_json({"ev": "welcome", "args": {"channel": channel.CHANNEL}})

    # What the agent reports is applied by one worker, in order, while this
    # loop goes on reading: an answer or the bytes of a file that somebody
    # has open never wait behind a listing being written to the database.
    worker = asyncio.create_task(_apply_events(connection))

    # The one-way sync at connect time. In a thread, because it asks the agent
    # and writes to the database, and this loop has other sockets to serve.
    loop.run_in_executor(None, _sync, connection)

    reader = asyncio.create_task(
        _read_until_gone(socket, connection, plugin_id, instance))
    keeper = asyncio.create_task(_keep_alive(connection))
    try:
        await asyncio.wait({reader, keeper},
                           return_when=asyncio.FIRST_COMPLETED)
        if keeper.done() and not reader.done():
            _log.warning("connect: %s/%s said nothing for %.0f s while the"
                         " host was reading — closing", plugin_id,
                         instance.instance_id, 2 * channel.KEEPALIVE_S)
            await _close(socket, 1011, "no answer to keepalive")
    finally:
        # What was still waiting goes with the socket. A listing whose final
        # message was never applied deletes nothing, which is the safe way
        # round: the next connection lists again.
        reader.cancel()
        keeper.cancel()
        worker.cancel()
        channel.unregister(connection)
        _log.info("connect: %s/%s is gone", plugin_id, instance.instance_id)


async def _close(socket: WebSocket, code: int, reason: str) -> None:
    """Close, but never wait long for it: a peer that does not read keeps a
    close frame in the buffer, and returning from the route ends the
    transport anyway."""
    try:
        await asyncio.wait_for(socket.close(code=code, reason=reason), 5)
    except Exception:      # noqa: BLE001 -- already closed, or stuck
        pass


def _adopt(plugin_id: str, manifest: dict) -> tuple[str, str | None]:
    conn = db_connect()
    try:
        return plugins.adopt(conn, plugin_id, manifest)
    finally:
        conn.close()


def _sync(connection) -> None:
    """What happens the moment an agent is here: the directories it says
    should be projects become projects, and then everything bound to it is
    listed. In that order — a project made in the first half is listed by the
    second, so a share with `create = "auto"` is browsable one round trip
    after the agent connects and not one restart later."""
    conn = db_connect()
    try:
        mirrors.adopt_offers(conn, connection)
        mirrors.ask_for_listing(connection, conn)
    finally:
        conn.close()


async def _on_event(connection, event: str, args: dict) -> None:
    """What an agent tells us on its own initiative: queued for
    `_apply_events`, so the loop reading the socket goes straight on. It waits
    here only when `channel.EVENT_BACKLOG` reports are already waiting — the
    point where slowing the agent down is cheaper than holding more."""
    if event not in ("inventory", "changed", "removed", "roots"):
        return
    await connection.events.put((event, args))


async def _apply_events(connection) -> None:
    """Apply what the agent reported, one report at a time, in its order."""
    while True:
        event, args = await connection.events.get()
        try:
            await _apply(connection, event, args)
        except Exception as exc:      # noqa: BLE001 -- one bad report, not the socket
            _log.warning("connect: %s could not be applied — %s", event, exc)


async def _apply(connection, event: str, args: dict) -> None:
    """One report.

    Three kinds. Two are the same thing at different sizes — here is what I
    hold (the listing), here is what just changed (the watcher) — and the third
    is about the agent rather than the files: what it offers has changed,
    because somebody made a project folder on the share.

    Applying any of them is database work, so it runs off the event loop."""
    loop = asyncio.get_running_loop()
    if event == "roots":
        # The offers are replaced wholesale and not merged: this list IS what
        # the agent offers now, and a directory that fell out of it is one
        # nobody may bind or write to any more.
        connection.instance.roots = tuple(args.get("roots") or ())
        if "uploads" in args:
            connection.instance.uploads = bool(args.get("uploads"))
        _log.info("connect: %s/%s now offers %d directories",
                  connection.instance.plugin_id,
                  connection.instance.instance_id,
                  len(connection.instance.roots))
        # NOT awaited, and that is the whole of it: adopting an offer asks the
        # agent for a listing, and the answer to that question can only be read
        # by this loop. Waiting here for a thread that is waiting for this loop
        # is a deadlock that resolves itself sixty seconds later, when the call
        # times out and the inventory nobody read is applied to a project the
        # surface has already shown as empty.
        loop.run_in_executor(None, _adopt_offers, connection)
        return
    await loop.run_in_executor(None, _apply_event, connection, event, args)


def _adopt_offers(connection) -> None:
    """A new offer that asks for a project gets one, and only the new ones are
    listed."""
    conn = db_connect()
    try:
        created = mirrors.adopt_offers(conn, connection)
        if created:
            mirrors.ask_for_listing(connection, conn, only=created)
    except Exception as exc:      # noqa: BLE001 -- one bad announcement, not the socket
        _log.warning("connect: the offers could not be adopted — %s", exc)
    finally:
        conn.close()


def _apply_event(connection, event: str, args: dict) -> None:
    project_id = args.get("project_id")
    if not project_id:
        return
    conn = db_connect()
    try:
        instance = connection.instance
        if event == "removed":
            # A deletion is a complete listing of what is left in that corner
            # of the tree, said the short way: the paths that are gone.
            entries: list[dict] = []
            report = mirrors.apply_removed(
                conn, int(project_id), [str(p) for p in (args.get("paths") or ())])
        else:
            entries = list(args.get("entries") or ())
            # Only a listing can be complete; a change report says what
            # moved, whatever its flag says.
            final = event == "inventory" and bool(args.get("final", True))
            # The messages of one listing are one listing: what they named
            # together is what decides what is gone. A change report is not
            # a listing and deletes nothing.
            listing = str(args.get("listing") or "")
            listed = (connection.listed(int(project_id), listing)
                      if event == "inventory" else None)
            report = mirrors.apply(
                conn, int(project_id), instance.plugin_id, instance.instance_id,
                entries, final=final, listed=listed)
            if event == "inventory" and final:
                connection.listing_done(int(project_id), listing)
        # Only a pass that changed something: an inventory comes round every
        # few seconds, and "everything unchanged" is not news.
        if report and any(n for key, n in report.items() if key != "unchanged"):
            _log.info("connect: %s -> project %s %s",
                      instance.instance_id, project_id, report)
    except Exception as exc:      # noqa: BLE001 -- one bad event, not the socket
        _log.warning("connect: %s could not be applied — %s", event, exc)
    finally:
        conn.close()


@router.get("/api/admin/connections")
def api_connections(request: Request) -> dict:
    """Who is connected right now. Admin-only and deliberately unpersisted:
    a connection either exists in this process or it does not."""
    require_admin(request)
    return {"instances": channel.instances()}
