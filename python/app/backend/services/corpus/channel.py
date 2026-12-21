"""Plugins that dial IN — a channel for holders the host cannot reach.

Every plugin so far is an address the host calls: `MPA_PLUGINS` says where it
is, and the host opens an HTTP connection whenever it wants something. That
works because those plugins are services this deployment runs.

A file store on somebody's workstation is not. It sits behind a router in
another building, its address is a DHCP lease, and the one thing it can
reliably do is call OUT. So it opens a WebSocket to the host and keeps it, and
the host asks its questions down that socket instead of dialling. Note what
does NOT change: the host still asks, the plugin still answers, the bytes still
come through one door. Only who opened the connection is inverted, and that is
a fact about firewalls rather than about trust.

Three properties this is built for:

  * **Many instances of one plugin.** `dir` is a KIND of holder; the laptop in
    the lab and the file server in the basement are two of them, connected at
    once, each with its own directories. A `storage_ref` therefore starts with
    the instance (`laptop-2/messwerte/probe-01.csv`), so two mirrors cannot
    produce one key for two different files.
  * **Nothing waits for a connection.** An instance that is not connected is a
    file the corpus knows about and cannot currently read — a state the tree
    already has a word for (`state`), and not an error at startup. The
    structure stays browsable and the search stays answerable, because those
    read the index and not the holder.
  * **The socket is a transport, not a second contract.** What travels on it is
    the same manifest, the same byte verbs and the same refusals as over HTTP
    (`ports.PluginTransport`), so the storage layer, the pipeline and the
    reconciliation loop cannot tell the two apart.

**The async/sync seam.** The socket lives in the server's event loop; the
corpus code that reads bytes is ordinary blocking code in a worker thread.
Every call from that side goes through `run_coroutine_threadsafe` and waits on
a future with a timeout, which is what keeps a hung agent from becoming a hung
request.
"""
from __future__ import annotations

import asyncio
import collections
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, field

_log = logging.getLogger("backend.connect")

#: The protocol a connecting agent must speak. Same versioning rule as the
#: plugin contract: a different MAJOR is a refusal, because that is what a
#: major means. 2.0 (2026-12-15): an entry may carry `aspects`, the scope a
#: rule of the agent's source set for that file (`mirrors.apply`); a 1.x agent
#: cannot say it and a 1.x host would drop it, so the two refuse each other.
#: 3.0 (2026-12-19): a read is paced by credit (`window`, `more`), stopped by
#: `cancel`, and may name a span (`offset`, `length`); a 2.x agent would send
#: a whole file at once into a host that no longer stops reading for it.
CHANNEL = "3.0"

#: How long the host waits for an agent to answer one question. Generous
#: compared to an HTTP plugin: the agent may be reading from a spinning disk on
#: a share over a VPN, and the alternative to waiting is a file that will not
#: open.
CALL_TIMEOUT = int(os.environ.get("MPA_CONNECT_TIMEOUT", "60"))

#: How long one byte transfer may take in total.
READ_TIMEOUT = int(os.environ.get("MPA_CONNECT_READ_TIMEOUT", "600"))

#: Correlation ids are fixed-width hex so a binary frame can carry one as a
#: prefix without a length field or a second message.
ID_LEN = 32

#: How many reports of an agent (listing messages, changes) may wait to be
#: applied before the socket stops reading. They wait so that the socket can
#: keep reading — the bytes of a file somebody opened arrive on it too — and
#: the limit is where waiting stops being cheaper than slowing the agent down.
EVENT_BACKLOG = int(os.environ.get("MPA_CONNECT_EVENT_BACKLOG", "256"))


#: How long an agent may be silent while the host is reading before it is
#: asked whether it is still there (`ping`), and again how long it then has to
#: say anything at all before its socket is closed. The host's keepalive and
#: not the server's: uvicorn's pong deadline ran while the host had stopped
#: reading on purpose (`EVENT_BACKLOG`) — the pong sat behind
#: the frames the host was not taking, and a channel designed to stall was
#: closed as a dead peer every twenty seconds, its listing walked again from
#: the start, forever (2026-12-16). So the server sends no pings
#: (`UVICORN_WS_PING_INTERVAL=0`, `backend.cli.serve`), and silence counts
#: only while the host reads (`Connection.silence`).
KEEPALIVE_S = float(os.environ.get("MPA_CONNECT_KEEPALIVE", "20"))


#: How many chunks (1 MB each) of one byte transfer the agent may send ahead of
#: its reader. The agent sends that many, then one more for every chunk the
#: reader takes (`more`), so a transfer never holds more than this in the host
#: and the socket never has to stop for it.
#:
#: Credit per transfer, because back-pressure on the socket was back-pressure
#: on every transfer at once: one reader that fell behind stopped the loop
#: that reads the socket, and with it every other file of that agent. One slow
#: reader among eight took a channel that carries 1 GB/s to 19 MB/s, which is
#: what a full re-analysis was fed through (2026-12-19, 10-28 MB/s for 83
#: slices). Eight is the window a reader one network hop away needs to keep
#: the agent busy; at 256 open transfers it is 2 GB at most.
STREAM_WINDOW = max(1, int(os.environ.get("MPA_CONNECT_STREAM_WINDOW", "8")))


class ChannelError(RuntimeError):
    """The agent could not answer, or is not there. A byte read that fails this
    way is a file that cannot be shown right now — never a file that is gone."""


@dataclass
class Instance:
    """One connected agent, as it introduced itself."""
    plugin_id: str
    instance_id: str
    name: str = ""
    #: The directories this agent offers to bind a project to, each with what
    #: may be done to it (`write`) and whether it asks for a project of its own
    #: (`create`). The host never guesses one: what a person may pick, and what
    #: they may then do with it, is what the agent listed.
    #:
    #: Not frozen, because it is not a fact about the connection but about the
    #: directory behind it — a folder made on the share while the socket is
    #: open is a new offer, and the agent says so (`ev: "roots"`).
    roots: tuple[dict, ...] = ()
    #: May a person put files INTO this holder at all? The summary of the
    #: offers, kept for the surface that lists machines; what a WRITE is
    #: allowed to do is decided per directory, in `permits`.
    uploads: bool = False
    connected_at: str = ""

    def json(self) -> dict:
        return {"plugin_id": self.plugin_id, "instance_id": self.instance_id,
                "name": self.name or self.instance_id,
                "roots": [dict(r) for r in self.roots],
                "uploads": self.uploads, "connected_at": self.connected_at}

    def offer(self, path: str) -> dict | None:
        """The offered directory a key falls inside, or None.

        The LONGEST match wins: an agent that offers a share and one directory
        in it means the deeper answer for the deeper path, the same way a more
        specific rule beats a general one everywhere else. An offer of "" is
        the whole of that agent and matches anything, which is what the first
        version of this protocol meant by the root itself."""
        path = (path or "").strip("/")
        best: dict | None = None
        for root in self.roots:
            candidate = str(root.get("path") or "").strip("/")
            if candidate and path != candidate and not path.startswith(candidate + "/"):
                continue
            if best is None or len(candidate) > len(str(best.get("path") or "")):
                best = dict(root)
        return best

    def permits(self, path: str, permission: str) -> bool:
        """Whether this agent allows `upload`, `delete` or `rename` here.

        Asked of the DIRECTORY and not of the agent: one machine mirrors a
        read-only archive and a working folder at the same time, and the
        difference between them is the whole point of the configuration file
        the agent was started with. A path in no offer permits nothing — a
        directory that is no longer offered is not one to write into."""
        offer = self.offer(path)
        if offer is None:
            return False
        return permission in [str(p) for p in (offer.get("write") or ())]


class _Transfer:
    """The chunks of one byte transfer that its reader has not taken yet, and
    the credit that paces the agent sending them.

    Two sides on two kinds of thread: the event loop puts what arrives on the
    socket, a worker thread takes it. The loop side never waits. It was a
    bounded `queue.Queue` once, whose `put` held the whole event loop the
    moment a reader stopped taking (2026-10-23); then a coroutine that waited
    for room, which held only the socket — and the socket carries every other
    transfer of the agent (2026-12-19). Now the agent sends no more than the
    reader has room for (`STREAM_WINDOW`), and the reader hands credit back as
    it takes (`grant`), so there is always room and nothing waits but the
    reader, which is what a worker thread is for.
    """

    #: What `take` returns when nothing arrived within its timeout.
    EMPTY = object()

    def __init__(self, grant, window: int = STREAM_WINDOW) -> None:
        self._chunks: collections.deque = collections.deque()
        self._ready = threading.Condition()
        self._gone = False
        self._finished = False
        #: Tells the agent that n more chunks may come; called on the reader's
        #: thread, once per half window taken.
        self._grant = grant
        self._window = window
        self._every = max(1, window // 2)
        self._taken = 0

    # -- the loop's side ------------------------------------------------------

    def put(self, piece: bytes) -> bool:
        """Hand on one chunk, never waiting. False when the reader has left,
        or when the agent sent past its credit: drop the rest."""
        with self._ready:
            if self._gone or len(self._chunks) >= self._window:
                return False
            self._chunks.append(piece)
            self._ready.notify()
            return True

    def finish(self, outcome: Exception | None) -> None:
        """The end of the transfer: None, or the error the reader raises.
        Never waits — it is one item past the window, and the last."""
        with self._ready:
            self._finished = True
            self._chunks.append(outcome)
            self._ready.notify()

    # -- the reader's side ----------------------------------------------------

    def take(self, timeout: float):
        grant = 0
        with self._ready:
            if not self._chunks:
                self._ready.wait(timeout)
            if not self._chunks:
                return self.EMPTY
            piece = self._chunks.popleft()
            if isinstance(piece, bytes):
                self._taken += 1
                if self._taken >= self._every:
                    grant, self._taken = self._taken, 0
        if grant:
            self._grant(grant)
        return piece

    def leave(self) -> bool:
        """The reader is done with it. True when the agent may still be
        sending, and should be told to stop."""
        with self._ready:
            self._gone = True
            self._chunks.clear()
            return not self._finished


class Connection:
    """One live socket, with a request/response layer over it.

    Both ends may ask: the host asks for bytes and for a listing, the agent
    reports what changed under it. Requests carry an id and are answered with
    the same id; anything without one is an event and expects no answer.
    """

    def __init__(self, socket, loop, instance: Instance) -> None:
        self._socket = socket
        self._loop = loop
        self.instance = instance
        #: What the agent reports on its own, waiting to be applied — in the
        #: order it said it, by one worker (`connect._apply_events`), so the
        #: loop that reads the socket never waits for the database.
        self.events: asyncio.Queue = asyncio.Queue(maxsize=EVENT_BACKLOG)
        #: The paths each listing in progress has named so far, by
        #: (project, listing id): a listing is many messages, and only all of
        #: them together say what is gone (`mirror.apply_inventory`).
        self.listings: dict[tuple[int, str], set[str]] = {}
        self._pending: dict[str, asyncio.Future] = {}
        #: Byte transfers in flight: correlation id -> what the reading thread
        #: drains. Bounded rather than a buffer, so a 400 MB file is streamed
        #: to whoever asked instead of assembled in the event loop.
        self._streams: dict[str, _Transfer] = {}
        self._lock = threading.Lock()
        #: When the host last heard the agent, or last went back to reading
        #: it; and whether it is holding a frame right now (`hold`).
        self._heard = time.monotonic()
        self._holding = False

    # -- receiving ------------------------------------------------------------

    async def handle_text(self, raw: str, on_event) -> None:
        try:
            message = json.loads(raw)
        except ValueError:
            _log.warning("connect %s: unparseable frame", self.instance.instance_id)
            return
        if not isinstance(message, dict):
            return
        ident = message.get("id")
        if ident and ("ok" in message or "error" in message):
            self._settle(str(ident), message)
            return
        if message.get("ev"):
            # An event does the work of a request without one waiting for it.
            # It runs OFF the loop, because applying an inventory is database
            # work and the loop has other sockets to serve — and it is HANDED
            # OFF rather than awaited (`on_event` queues it), because the
            # answers and the bytes somebody is waiting for come in on this
            # same socket, behind it.
            await on_event(self, str(message["ev"]), message.get("args") or {})

    async def handle_bytes(self, frame: bytes) -> None:
        """One chunk to the transfer it names. Waits for nothing: a chunk
        arrives only with credit, so there is room for it (`_Transfer.put`)."""
        if len(frame) < ID_LEN:
            return
        ident = frame[:ID_LEN].decode("ascii", "replace")
        stream = self._streams.get(ident)
        if stream is None or stream.put(frame[ID_LEN:]):
            # Delivered, or for a transfer whose reader has left: the agent
            # was told to stop, and what was already on its way is dropped.
            return
        # Past its credit: an agent that does not keep the protocol. Its
        # reader gets an error rather than a short file, and the agent is told
        # to stop rather than flood the host.
        if self._streams.pop(ident, None) is not None:
            stream.finish(ChannelError(
                f"{self.instance.instance_id}: sent past its credit"))
            _log.warning("connect %s: a transfer overran its window",
                         self.instance.instance_id)
            await self._send({"ev": "cancel", "args": {"id": ident}})

    def _settle(self, ident: str, message: dict) -> None:
        stream = self._streams.get(ident)
        if stream is not None:
            # The end of a byte transfer: None is the sentinel the reader stops
            # on, and an error arrives as the exception it will raise.
            stream.finish(None if message.get("ok") else
                          ChannelError(str(message.get("error") or "read failed")))
            return
        future = self._pending.pop(ident, None)
        if future is not None and not future.done():
            future.set_result(message)

    # -- liveness -------------------------------------------------------------

    def hold(self) -> None:
        """A frame arrived and is being handed on — which may wait: for room
        in the backlog, for a reader to take a chunk. That is back-pressure,
        and while it lasts the host is not reading, so the agent cannot be
        heard and its silence does not count."""
        self._holding = True
        self._heard = time.monotonic()

    def release(self) -> None:
        """The frame is handed on and the host reads again: silence counts
        from now, not from when it stopped reading."""
        self._holding = False
        self._heard = time.monotonic()

    def silence(self) -> float:
        """How long the agent has said nothing while the host was listening;
        0 while the host holds a frame."""
        return 0.0 if self._holding else time.monotonic() - self._heard

    async def ping(self) -> None:
        """Ask the agent to say something. Nobody waits for the answer: any
        frame that arrives is a sign of life (`hold`), the answer included,
        and an id nobody waits for is dropped by `_settle`. An agent that does
        not know the op answers with an error, which is a sign of life too."""
        await self._send({"id": uuid.uuid4().hex, "op": "ping", "args": {}})

    def listed(self, project_id: int, listing: str) -> set[str]:
        """The paths a listing in progress has named so far (a fresh set for
        its first message). An agent from before listings had ids sends none,
        and then every inventory message of a project until the final one is
        taken for one listing."""
        return self.listings.setdefault((int(project_id), listing), set())

    def listing_done(self, project_id: int, listing: str) -> None:
        self.listings.pop((int(project_id), listing), None)

    def fail_all(self, reason: str) -> None:
        """The socket is gone: everything waiting on it stops waiting."""
        for future in list(self._pending.values()):
            if not future.done():
                future.set_result({"ok": False, "error": reason})
        self._pending.clear()
        for stream in list(self._streams.values()):
            stream.finish(ChannelError(reason))
        self._streams.clear()

    # -- asking ---------------------------------------------------------------

    async def _send(self, payload: dict) -> None:
        await self._socket.send_text(json.dumps(payload, ensure_ascii=False))

    def _tell(self, event: str, args: dict) -> None:
        """Tell the agent something from a worker thread, without waiting:
        credit and cancels go out as they arise. A socket that is gone takes
        nothing, and needs no telling."""
        message = self._send({"ev": event, "args": args})
        try:
            asyncio.run_coroutine_threadsafe(message, self._loop)
        except RuntimeError:      # the loop is closed
            message.close()

    def call(self, op: str, args: dict | None = None,
             timeout: int | None = None) -> dict:
        """Ask the agent something and wait. Blocking, for the worker threads
        the corpus runs in."""
        ident = uuid.uuid4().hex
        future = self._loop.create_future()
        self._pending[ident] = future

        async def send():
            await self._send({"id": ident, "op": op, "args": args or {}})
            return await future

        try:
            answer = asyncio.run_coroutine_threadsafe(
                send(), self._loop).result(timeout or CALL_TIMEOUT)
        except Exception as exc:      # noqa: BLE001 -- timeout, closed socket
            self._pending.pop(ident, None)
            raise ChannelError(f"{self.instance.instance_id}: {exc}") from None
        if not answer.get("ok"):
            raise ChannelError(str(answer.get("error") or "refused"))
        return answer.get("result") or {}

    def stream(self, op: str, args: dict | None = None,
               timeout: int | None = None):
        """Ask for bytes and yield them as they arrive.

        The agent answers with binary frames carrying the correlation id, and
        closes with an ordinary response — so a failure halfway through a file
        is reported as a failure and not as a short read, which is the
        difference between an error and a corrupt document.

        The agent sends `STREAM_WINDOW` chunks ahead, then as many as this
        reader takes (`more`); a reader that leaves early tells it to stop
        (`cancel`), so what nobody reads does not travel."""
        ident = uuid.uuid4().hex
        chunks = _Transfer(
            lambda n: self._tell("more", {"id": ident, "chunks": n}))
        self._streams[ident] = chunks
        deadline = time.monotonic() + (timeout or READ_TIMEOUT)
        try:
            asyncio.run_coroutine_threadsafe(
                self._send({"id": ident, "op": op, "args": {
                    **(args or {}), "window": STREAM_WINDOW}}),
                self._loop).result(CALL_TIMEOUT)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ChannelError(f"{self.instance.instance_id}: read timed out")
                piece = chunks.take(min(remaining, 5))
                if piece is _Transfer.EMPTY:
                    continue
                if piece is None:
                    return
                if isinstance(piece, Exception):
                    raise piece
                yield piece
        finally:
            self._streams.pop(ident, None)
            if chunks.leave():
                self._tell("cancel", {"id": ident})


# --- who is connected --------------------------------------------------------
#
# In memory and per process, deliberately. A connection is not state to be
# persisted — it either exists in this process or it does not, and a row saying
# an agent is connected would be a row that is wrong every time a worker
# restarts. What IS persisted is the binding of a project to an instance, which
# is a decision and not a state.

_CONNECTIONS: dict[str, Connection] = {}
_GUARD = threading.Lock()


def register(connection: Connection) -> None:
    key = connection.instance.instance_id
    with _GUARD:
        existing = _CONNECTIONS.get(key)
        _CONNECTIONS[key] = connection
    if existing is not None and existing is not connection:
        # A reconnect after a network drop: the old socket is dead, whoever
        # waits on it should be told rather than time out.
        existing.fail_all("replaced by a new connection from the same instance")
        _log.info("connect: instance %s reconnected", key)


def unregister(connection: Connection) -> None:
    key = connection.instance.instance_id
    with _GUARD:
        if _CONNECTIONS.get(key) is connection:
            _CONNECTIONS.pop(key, None)
    connection.fail_all("the agent disconnected")


def get(instance_id: str) -> Connection | None:
    return _CONNECTIONS.get(instance_id)


def for_plugin(plugin_id: str) -> list[Connection]:
    return [c for c in _CONNECTIONS.values()
            if c.instance.plugin_id == plugin_id]


def instances(plugin_id: str | None = None) -> list[dict]:
    return [c.instance.json() for c in _CONNECTIONS.values()
            if plugin_id is None or c.instance.plugin_id == plugin_id]


def reset() -> None:
    """For tests: forget every connection."""
    with _GUARD:
        _CONNECTIONS.clear()


# --- the transport -----------------------------------------------------------

@dataclass
class SocketTransport:
    """`ports.PluginTransport` over whatever is connected right now.

    The storage layer calls this exactly as it calls the HTTP one, which is the
    point: a mirrored directory is a holder like any other. What it adds is the
    routing — the first segment of a ref names the INSTANCE, because a plugin
    id alone does not say which of three connected agents holds the file.
    """

    manifests: dict[str, dict] = field(default_factory=dict)

    # -- routing ---------------------------------------------------------------
    @staticmethod
    def split(path: str) -> tuple[str, str]:
        """`/content/laptop-2/messwerte/a.csv` -> ('laptop-2', 'messwerte/a.csv')."""
        text = (path or "").lstrip("/")
        for prefix in ("content/",):
            if text.startswith(prefix):
                text = text[len(prefix):]
        instance, _, rest = text.partition("/")
        return instance, rest

    def _connection(self, path: str) -> tuple[Connection, str]:
        instance_id, rest = self.split(path)
        connection = get(instance_id)
        if connection is None:
            raise ChannelError(
                f"the holder {instance_id!r} is not connected — its files stay"
                f" in the corpus and cannot be read until it comes back")
        return connection, rest

    # -- the contract ---------------------------------------------------------
    def manifest(self, plugin_id: str) -> dict:
        known = self.manifests.get(plugin_id)
        if known is None:
            raise LookupError(f"no agent of plugin {plugin_id!r} has connected")
        return known

    def available(self, plugin_id: str) -> bool:
        return bool(for_plugin(plugin_id))

    def invoke(self, plugin_id: str, path: str, payload: dict,
               timeout: int | None = None,
               on_progress=None) -> dict:
        """`on_progress` is accepted and never called: an agent answers a call
        in one frame, so there is no stretch of silence to report across. What
        that costs is that `timeout` here is still a budget for the whole call,
        which is the right shape for the work an agent does — listing a
        directory, reading a file — and would be the wrong one the day an agent
        does something long."""
        connections = for_plugin(plugin_id)
        if not connections:
            raise ChannelError(f"no agent of plugin {plugin_id!r} is connected")
        return connections[0].call("invoke", {"path": path, "payload": payload},
                                   timeout=timeout)

    def invoke_bytes(self, plugin_id: str, path: str, payload: dict,
                     timeout: int | None = None) -> tuple[str, bytes]:
        raise ChannelError(
            f"plugin {plugin_id!r} draws nothing — it holds files")

    def get_bytes(self, plugin_id: str, path: str, chunk: int = 1 << 20):
        connection, ref = self._connection(path)
        return connection.stream("read", {"path": ref})

    def get_range(self, plugin_id: str, path: str, start: int, length: int,
                  chunk: int = 1 << 20):
        """`length` bytes from `start`, read as a span by the agent. A probe
        of the first byte and a resumed fetch were the whole file down the
        socket before, most of it thrown away on arrival."""
        connection, ref = self._connection(path)
        return connection.stream("read", {"path": ref, "offset": int(start),
                                          "length": int(length)})

    def head_bytes(self, plugin_id: str, path: str) -> dict | None:
        # None means "I do not know", and every caller of this treats it that
        # way. Not reachable is not "not there": the reconciliation loop must
        # never read a laptop that is closed as a corpus of deleted files, so
        # the missing holder is caught here with the failed call.
        try:
            connection, ref = self._connection(path)
            answer = connection.call("head", {"path": ref})
        except ChannelError:
            return None
        return answer or None

    def put_bytes(self, plugin_id: str, path: str, data: bytes) -> None:
        connection, ref = self._connection(path)
        _allowed(connection, ref, "upload")
        connection.call("write", {"path": ref, "data": _b64(data)})

    def delete_bytes(self, plugin_id: str, path: str) -> None:
        connection, ref = self._connection(path)
        _allowed(connection, ref, "delete")
        connection.call("delete", {"path": ref})

    def rename_bytes(self, plugin_id: str, path: str, to: str) -> None:
        """Move a file inside its holder. Not part of the storage protocol —
        a blob store has no names to move — and the reason it is here anyway
        is that a mirrored tree HAS them: the shape a person sees is somebody's
        directory, and renaming a row without renaming the file would be a lie
        the next listing corrects."""
        connection, ref = self._connection(path)
        _, onto = self.split(to)
        _allowed(connection, ref, "rename")
        _allowed(connection, onto, "rename")
        connection.call("rename", {"path": ref, "to": onto})


def _allowed(connection: Connection, ref: str, permission: str) -> None:
    """One refusal, worded once. The agent checks this again on its own side —
    it is the one holding the disk — and the host checks it here so that a
    refusal costs a round trip only when somebody is trying."""
    if not connection.instance.permits(ref, permission):
        raise ChannelError(
            f"{connection.instance.instance_id} does not allow {permission}"
            f" in {ref.split('/')[0] or 'that directory'}")


def _b64(data: bytes) -> str:
    import base64
    return base64.b64encode(data).decode("ascii")


#: The one transport the host installs for connecting plugins. A single
#: instance because the manifests it caches are per plugin id, not per caller.
TRANSPORT = SocketTransport()
