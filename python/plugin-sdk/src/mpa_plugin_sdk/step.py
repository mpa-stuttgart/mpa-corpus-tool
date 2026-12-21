"""The work in front of a handler (`Step`): its parameters, and the doors
back to the host for bytes, models and renditions."""
from __future__ import annotations

import atexit
import base64
import contextlib
import hashlib
import http.client
import json
import os
import shutil
import tempfile
import threading
import urllib.error
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable, Iterator

from mpa_plugin_sdk import tokens
from mpa_plugin_sdk.values import Answer, HostUnreachable, Rendition

#: How long a read from the host may stay SILENT before it is given up — per
#: read, not for the whole transfer: a 690 MB workbook arriving slowly is not
#: cut, a host that sends nothing for this long is (`MPA_PLUGIN_FETCH_TIMEOUT`).
FETCH_TIMEOUT_S = float(os.environ.get("MPA_PLUGIN_FETCH_TIMEOUT") or 60)

#: The largest file `fetch` takes into memory, in MiB (`MPA_PLUGIN_FETCH_MAX_MB`,
#: 0 = no limit). A larger one is the item's own state — refused from the size
#: the host announces, before a byte of the body is read, so the attempts the
#: host gives an item cost nothing. Without it a file nothing can hold was
#: dragged across the wire a gigabyte at a time and retried for ever.
FETCH_MAX_BYTES = (int(os.environ.get("MPA_PLUGIN_FETCH_MAX_MB") or 2048)
                   * 1024 * 1024) or float("inf")

#: How often one fetch picks a cut transfer up where it stopped.
FETCH_RESUMES = 5

#: One read off the socket.
_READ_BLOCK = 1024 * 1024


class TooLarge(ValueError):
    """The host says the file is larger than this plugin takes in."""

    def __init__(self, size: int):
        mib = 1024 * 1024
        super().__init__(
            f"the file is {size // mib:,} MiB, larger than the"
            f" {int(FETCH_MAX_BYTES // mib):,} MiB a plugin fetches"
            " (MPA_PLUGIN_FETCH_MAX_MB)")
        self.size = size


class _Cut(Exception):
    """A transfer that failed on the way, with what it had brought."""

    def __init__(self, got: int, size: int | None, reason: str):
        super().__init__(reason)
        self.got, self.size, self.reason = got, size, reason


def _span_of(res) -> tuple[int, int | None]:
    """(first byte, file size) of an answer: a 206 says both in its
    `Content-Range`, a 200 starts at 0 and is as long as it says."""
    if res.status == 206:
        span = (res.headers.get("Content-Range") or "").removeprefix("bytes ")
        first, _, total = span.partition("/")
        try:
            return int(first.split("-")[0]), (None if total == "*" else int(total))
        except ValueError:
            return -1, None
    length = res.headers.get("Content-Length")
    try:
        return 0, int(length) if length else None
    except ValueError:
        return 0, None


def _tag_of(headers) -> str:
    """What names the bytes behind an address: the host's `ETag`, else the
    size it announces, else nothing (the address alone)."""
    tag = headers.get("ETag")
    if tag:
        return tag.strip().strip('"')
    span = headers.get("Content-Range") or ""
    if "/" in span and not span.endswith("/*"):
        return "size=" + span.rsplit("/", 1)[1].strip()
    size = headers.get("Content-Length")
    return f"size={size}" if size and not span else ""


#: What goes wrong on the way, as opposed to what the host ANSWERED
#: (`HTTPError`, caught before these). Not only `URLError`: urllib wraps a
#: failure to connect, but once the response is open a stalled read raises a
#: bare `TimeoutError` ("timed out"), a body cut short `IncompleteRead`, a
#: dropped connection `ConnectionError`. Each of those escaped as the item's
#: own final error until 2026-12-18 — 2,301 good Office files on the house
#: installation, all within three hours of heavy load, settled as "timed out".
_TRANSPORT = (urllib.error.URLError, TimeoutError, ConnectionError,
              http.client.HTTPException)


#: How often a wait ON THE HOST says so while it lasts, in seconds
#: (`MPA_PLUGIN_PROGRESS_S`).
#:
#: The host gives a slice no total budget any more — it gives it a SILENCE
#: budget, and a plugin that keeps saying what it is doing may take as long as
#: the work takes. That leaves one gap a handler cannot report across on its
#: own: the minutes it spends blocked inside `fetch`, `chat`, `wake_model` or
#: `put_rendition`, where no line of the plugin's own code is running to say
#: anything. So those four say it for it, from a thread of their own, and what
#: they say names the door they are waiting at — a plugin waiting on the host's
#: model has not stalled, and the host is the one party that knows how long its
#: own model is taking.
PROGRESS_S = max(1, int(os.environ.get("MPA_PLUGIN_PROGRESS_S") or 15))

#: How much of the whole-file forms `Step.derived` made or fetched this process
#: keeps in memory, in MiB (`MPA_PLUGIN_DERIVED_CACHE_MB`, 0 disables it). The
#: host's rendition is the cache that lasts; this one saves the round trip for
#: the steps of the same file that follow each other within minutes.
DERIVED_CACHE_BYTES = max(0, int(os.environ.get("MPA_PLUGIN_DERIVED_CACHE_MB")
                                 or 256)) * 1024 * 1024


class _Sink:
    """Where a download goes: `write` a block, `restart` from byte 0."""

    def write(self, block: bytes) -> None:
        raise NotImplementedError

    def restart(self) -> None:
        raise NotImplementedError


class _Chunks(_Sink):
    """A download kept in memory, as `fetch` answers it."""

    def __init__(self) -> None:
        self.blocks: list[bytes] = []

    def write(self, block: bytes) -> None:
        self.blocks.append(block)

    def restart(self) -> None:
        self.blocks.clear()

    def joined(self) -> bytes:
        return b"".join(self.blocks)


class _FileSink(_Sink):
    """A download written to a file, as `fetch_path` answers it."""

    def __init__(self, handle) -> None:
        self.handle = handle

    def write(self, block: bytes) -> None:
        self.handle.write(block)

    def restart(self) -> None:
        self.handle.seek(0)
        self.handle.truncate()


#: How much disk the files fetched to disk (`fetch_path`) may keep while no
#: step uses them, in MiB (`MPA_PLUGIN_SPOOL_MB`); `MPA_PLUGIN_SPOOL_DIR`
#: says where (default: the system's temporary directory).
SPOOL_BYTES = max(0, int(os.environ.get("MPA_PLUGIN_SPOOL_MB") or 8192)) * 1024 * 1024


def _sweep_orphans(base: str) -> None:
    """Remove the spools of processes that are gone. A plugin killed for its
    memory leaves its files behind, and a pod's `/tmp` outlives the container:
    without this, every restart would leave up to `SPOOL_BYTES` on its disk.
    A spool named with this process's own id is an earlier container's (a
    process id repeats across restarts), never this one's: it has none yet."""
    try:
        names = os.listdir(base)
    except OSError:
        return
    for name in names:
        parts = name.split("-")
        if len(parts) < 4 or parts[:2] != ["mpa", "spool"] \
                or not parts[2].isdigit():
            continue
        pid = int(parts[2])
        if pid != os.getpid():
            try:
                os.kill(pid, 0)
                continue                      # alive: another process's
            except ProcessLookupError:
                pass
            except OSError:                   # alive, someone else's
                continue
        shutil.rmtree(os.path.join(base, name), ignore_errors=True)


class _Spool:
    """Files fetched to disk, one per `content_url` and the host's tag of the
    bytes behind it (`ETag`), shared by every slice and drawing of the process.
    The tag because the address alone is not the bytes for a process that
    outlives the host's database: a reinstalled host numbers its files and
    their versions from 1 again.

    A file a step holds is pinned; one nobody holds stays for the next step of
    the same file — a page step of a 2 GB report is many slices, and a drawing
    of one of its pages is another request — until the files nobody holds pass
    `SPOOL_BYTES`, the least recently used first."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.entries: "OrderedDict[str, dict]" = OrderedDict()
        self.gates: dict[str, threading.Lock] = {}
        self._dir: str | None = None

    def directory(self) -> str:
        with self.lock:
            if self._dir is None:
                base = (os.environ.get("MPA_PLUGIN_SPOOL_DIR")
                        or tempfile.gettempdir())
                _sweep_orphans(base)
                self._dir = tempfile.mkdtemp(
                    prefix=f"mpa-spool-{os.getpid()}-", dir=base)
                # An orderly end takes its spool along; a killed process's
                # is the next one's to sweep.
                atexit.register(shutil.rmtree, self._dir, ignore_errors=True)
            return self._dir

    def take(self, url: str, download: Callable[["_Sink"], None]) -> str:
        """The path of `url`'s file, fetched once, pinned for the caller."""
        with self.lock:
            gate = self.gates.setdefault(url, threading.Lock())
        with gate:
            with self.lock:
                entry = self.entries.get(url)
                if entry is not None:
                    entry["users"] += 1
                    self.entries.move_to_end(url)
                    return entry["path"]
            path = os.path.join(self.directory(),
                                hashlib.blake2b(url.encode(), digest_size=16).hexdigest())
            part = path + ".part"
            try:
                with open(part, "wb") as handle:
                    download(_FileSink(handle))
                os.replace(part, path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.remove(part)
                raise
            with self.lock:
                self.entries[url] = {"path": path, "users": 1,
                                     "size": os.path.getsize(path)}
            return path

    def give_back(self, url: str) -> None:
        """The caller is done with `url`'s file."""
        with self.lock:
            entry = self.entries.get(url)
            if entry is not None:
                entry["users"] = max(0, entry["users"] - 1)
            self._trim()

    def _trim(self) -> None:
        """Drop the least recently used files nobody holds past the budget.
        Under `lock`."""
        idle = sum(e["size"] for e in self.entries.values() if not e["users"])
        for url in list(self.entries):
            if idle <= SPOOL_BYTES:
                return
            entry = self.entries[url]
            if entry["users"]:
                continue
            with contextlib.suppress(OSError):
                os.remove(entry["path"])
            idle -= entry["size"]
            del self.entries[url]
            self.gates.pop(url, None)


_spool = _Spool()


@dataclass
class Step:
    """The work in front of a handler: which step, with which parameters, and
    a way to reach the bytes.

    Bytes are NEVER in the request. `fetch` goes back through the host with the
    plugin's own credential, which is what lets the host see and refuse a
    request for something the plugin has no business reading — and what keeps
    the confidential corpus from travelling in a JSON body by accident."""
    kind: str
    step_key: str
    params: dict
    input_type: str
    output_type: str
    #: Where the host serves content. Set by the deployment; without it a
    #: handler that needs bytes says so instead of guessing at a URL.
    host: str = ""
    secret: str = ""
    #: The model this step is set to, from the parameter the node declared as
    #: its `model_param`. Empty for a step that spends none. Resolved by the
    #: host rather than read out of `params` here, because WHICH parameter is
    #: the model one is the node's declaration and a handler should not have to
    #: repeat its own manifest to use it.
    model: str = ""
    #: The renditions this step's node declared (`node(renditions=)`): the
    #: kinds a `derived` call of this step records for the file.
    renditions: tuple[str, ...] = ()

    #: The files fetched for this slice, by `content_url`. A `Step` is built
    #: per SLICE, and a slice of a part-level step is mostly the pages of one
    #: file — so this is the difference between fetching a report once and
    #: fetching it once per page. Measured before it existed: 883 fetches of
    #: the same 10 MB report in one visible log window, about 9 GB over the
    #: loopback for a single document, because `pdf:figures` and
    #: `pdf:transcribe` both open the file per item.
    #:
    #: Kept for as long as the slice still owes an item of that file
    #: (`_owed`, set by `Plugin.run`), then let go: a slice can span files, and
    #: remembering all of them would grow a plugin's memory by the size of the
    #: batch. Without that bookkeeping — a handler called from a test, a slice
    #: handler — only the last file is kept, as before.
    _held: dict[str, bytes] = field(default_factory=dict, repr=False)
    #: Items of this slice not yet settled, per `content_url`.
    _owed: dict[str, int] | None = field(default=None, repr=False)
    #: One fetch per file however many threads ask at once: the first one in
    #: holds the file's gate, the others wait at it and are answered from
    #: `_held`. Sixteen pages of one report starting together used to be
    #: sixteen fetches and sixteen copies of it in memory.
    _gates: dict[str, threading.Lock] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    #: Forms the host was asked for in this slice and does not have
    #: (`rendition_of`). Per slice and not per process: a form is made while a
    #: plugin runs, and an absence remembered for longer would hide it.
    _absent: set[tuple[str, str]] = field(default_factory=set, repr=False)
    #: Files this step holds on disk (`fetch_path`), by `content_url`.
    #: `content_url` → (spool key, path) of the files this step holds on disk.
    _spooled: dict[str, tuple[str, str]] = field(default_factory=dict,
                                                 repr=False)

    #: Where a note about progress goes, set by whatever is serving this slice.
    #: `None` when nobody is listening — a plugin mounted in a third party's own
    #: framework, or a handler called straight from a test — and then
    #: `progress` is a no-op rather than a thing to guard at every call site.
    _report: Callable[[dict], None] | None = field(default=None, repr=False)

    #: Set when whoever asked for this slice has stopped listening — the host
    #: gave it up (`server.asgi_app`). `None` when nobody can tell, as with
    #: `_report`.
    _gone: threading.Event | None = field(default=None, repr=False)

    @property
    def gone(self) -> bool:
        """Whether the host has given this slice up.

        A thread cannot be taken back, so what is under way runs to its end;
        what this is for is a wait that would otherwise outlast the asker —
        a parse queued behind a budget, an item not yet started — and then
        computes for nobody. Such a wait looks here and leaves (raising
        `HostUnreachable`, which charges no item). Until 2026-12-20 such waits
        said "still waiting" every fifteen seconds for hours, and the host,
        which took every note as a sign of life, waited with them."""
        return self._gone is not None and self._gone.is_set()

    def progress(self, note: str = "", **facts) -> None:
        """Say that this slice has moved.

        The host no longer gives a slice a total budget: it gives it a SILENCE
        budget, and every note resets it. So a step whose single item takes
        longer than that budget — a scan of two hundred pages under one
        `pdf:searchable` — is not a step that needs a bigger number
        somewhere. It is a step that has to say what it is doing, and then it
        may take as long as it takes.

        Anything worth reading in a log goes in `facts`; `done` and `total` are
        the two the host prints when they are there. Cheap enough to call per
        page: a note is a line on a socket that is open anyway.
        """
        report = self._report
        if report is None:
            return
        report({"note": note, **facts})

    @contextlib.contextmanager
    def _waiting(self, on: str) -> Iterator[None]:
        """Report a wait on the HOST for as long as it lasts.

        Not a heartbeat for the plugin at large — nothing here says the work is
        going well. It says which door this thread is standing at, and that is
        worth the host's patience for the same reason a step is not charged for
        `HostUnreachable`: a model taking eleven minutes is the host's own
        service taking eleven minutes.
        """
        if self._report is None:
            yield
            return
        over = threading.Event()

        def tick() -> None:
            waited = 0
            while not over.wait(PROGRESS_S):
                waited += PROGRESS_S
                self.progress(f"waiting on {on}", waited_s=waited)

        watcher = threading.Thread(target=tick, daemon=True,
                                   name=f"mpa-waiting-{on}")
        watcher.start()
        try:
            yield
        finally:
            over.set()

    def fetch(self, item: dict, timeout: float | None = None) -> bytes:
        """The bytes of the file this item belongs to.

        A transfer that fails on the way — the host silent for `timeout`
        (default `FETCH_TIMEOUT_S`) on one read, a body cut short, a dropped
        connection — raises `HostUnreachable`: the item is not at fault, the
        slice is given back uncharged and tried again.

        Repeated within one slice for the same file, this answers from memory.
        Bytes are addressed by `content_url`, which carries the file and its
        version, so a hit is the same bytes and not merely the same file."""
        url = item.get("content_url")
        if not url:
            raise LookupError(f"item {item.get('id')} carries no content_url")
        with self._lock:
            raw = self._held.get(url)
            if raw is not None:
                return raw
            gate = self._gates.setdefault(url, threading.Lock())
        with gate:
            with self._lock:
                raw = self._held.get(url)
            if raw is not None:
                return raw
            raw = self._download(url, timeout or FETCH_TIMEOUT_S)
            with self._lock:
                if self._owed is None:
                    self._held = {url: raw}
                elif self._owed.get(url, 0) > 0:
                    self._held[url] = raw
            return raw

    def fetch_path(self, item: dict, timeout: float | None = None) -> str:
        """The file this item belongs to, on disk: a path to read it from.

        For a reader that takes a path (PDFium, pypdf, zipfile, openpyxl):
        the file is fetched to disk once per process and generation, not into
        memory, so a 2 GB report costs a pod its disk and not its memory, and
        the slices and drawings of the same file share one copy (`_Spool`).
        The path is this step's until its slice no longer owes an item of the
        file, or until the slice or drawing ends; read it, never write it.
        Failures as `fetch`: `HostUnreachable` for the way, `TooLarge` for
        a file over `FETCH_MAX_BYTES`."""
        url = item.get("content_url")
        if not url:
            raise LookupError(f"item {item.get('id')} carries no content_url")
        return self._spooled_path(url, timeout or FETCH_TIMEOUT_S)

    def rendition_path(self, item: dict, kind: str,
                       timeout: float | None = None) -> str | None:
        """`rendition_of` on disk: the path of the host's `kind` form of this
        item's file, or None where it has none.

        For a form as large as its file — the searchable copy of a 2 GB scan,
        read by every page step of it — which `rendition_of` would hold whole
        in memory and fetch again in every slice. Kept in the spool beside
        the file, under its own address, until the slice or drawing ends."""
        url = item.get("content_url")
        if not url:
            raise LookupError(f"item {item.get('id')} carries no content_url")
        key = (url, kind)
        timeout = timeout or FETCH_TIMEOUT_S
        with self._lock:
            if key in self._absent:
                return None
        joiner = "&" if "?" in url else "?"
        form = f"{url}{joiner}rendition={kind}"
        with self._lock:
            held = self._spooled.get(form)
        if held is not None:
            return held[1]
        headers = self._probe(form, timeout)
        if headers.get("X-Content-Rendition") != kind:
            with self._lock:
                self._absent.add(key)
            return None
        return self._spooled_path(form, timeout, _tag_of(headers))

    def _spooled_path(self, url: str, timeout: float,
                      tag: str | None = None) -> str:
        """`url`'s body in the spool, held by this step until it lets go.

        Asked for its tag first (one byte), unless the caller has it: the
        spool keeps a file under its address AND the tag, so bytes another
        host gave under the same address are never handed out."""
        with self._lock:
            held = self._spooled.get(url)
            gate = self._gates.setdefault(url, threading.Lock())
        if held is not None:
            return held[1]
        with gate:                          # one probe per slice and file
            with self._lock:
                held = self._spooled.get(url)
            if held is not None:
                return held[1]
            if tag is None:
                tag = _tag_of(self._probe(url, timeout))
            key = f"{url}#{tag}" if tag else url
            path = _spool.take(key, lambda sink: self._download(url, timeout,
                                                                sink))
            with self._lock:
                self._spooled[url] = (key, path)
            return path

    def _let_go(self) -> None:
        """The slice or drawing is over: every file it held on disk is given
        back to the spool."""
        with self._lock:
            held, self._spooled = list(self._spooled.values()), {}
        for key, _path in held:
            _spool.give_back(key)

    def _settled(self, item: dict) -> None:
        """One item of this slice is done; its file goes once none is left."""
        url = item.get("content_url")
        with self._lock:
            if self._owed is None or url not in self._owed:
                return
            self._owed[url] -= 1
            if self._owed[url] > 0:
                return
            del self._owed[url]
            self._held.pop(url, None)
            self._gates.pop(url, None)
            spooled = self._spooled.pop(url, None)
        if spooled is not None:
            _spool.give_back(spooled[0])

    def _download(self, url: str, timeout: float,
                  sink: "_Sink | None" = None) -> bytes:
        """The whole file, resumed where a cut transfer stopped.

        A transfer cut short is asked again from the byte it reached
        (`Range: bytes=N-`), up to `FETCH_RESUMES` times and only while each
        try brings bytes the last did not: a 1,076 MB report cut at 1,020 MB
        was fetched from byte 0 three times an hour (2026-12-18). A host that
        answers a range with the whole file (200) is read from the start; one
        whose answer names no size is not resumed, since nothing says where
        it ended. A file the host says is larger than `FETCH_MAX_BYTES` is
        refused before its body is read (`TooLarge`)."""
        if not self.host:
            raise LookupError(
                "no host address configured — set MPA_HOST so the plugin can "
                "fetch content back through the host")
        full = f"{self.host.rstrip('/')}{url}"
        chunks = _Chunks() if sink is None else sink
        got, size, resumes = 0, None, 0
        with self._waiting("the host's content"):
            while True:
                reached = got
                try:
                    got, size = self._read_into(full, url, timeout, chunks,
                                                got, size)
                    return chunks.joined() if sink is None else b""
                except _Cut as cut:
                    got, size = cut.got, cut.size
                    if (size is None or got <= reached
                            or resumes >= FETCH_RESUMES):
                        raise HostUnreachable(
                            f"could not fetch {url}: {cut.reason}") from cut.__cause__
                    resumes += 1

    def _read_into(self, full: str, url: str, timeout: float,
                   chunks: "_Sink", got: int, size: int | None,
                   ) -> tuple[int, int | None]:
        """One request, writing to `chunks` from byte `got` on. Returns the
        bytes held and the file's size; raises `_Cut` with both when the
        transfer fails on the way."""
        headers = {"X-Plugin-Secret": self.secret} if self.secret else {}
        if got:
            headers["Range"] = f"bytes={got}-"
        req = urllib.request.Request(full, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
                start, total = _span_of(res)
                if start != got:
                    if start != 0:
                        # A range that is not the one asked for: nothing in
                        # it can be placed, so the resume ends here.
                        raise _Cut(got, None, f"answered a range from {start},"
                                              f" asked from {got}")
                    chunks.restart()
                    got = 0
                size = total if total is not None else size
                if size is not None and size > FETCH_MAX_BYTES:
                    raise TooLarge(size)
                while True:
                    try:
                        block = res.read(_READ_BLOCK)
                    except _TRANSPORT as exc:
                        raise _Cut(got, size,
                                   f"{type(exc).__name__}: {exc}") from exc
                    if not block:
                        break
                    chunks.write(block)
                    got += len(block)
                if size is not None and got < size:
                    raise _Cut(got, size,
                               f"IncompleteRead({got} bytes read,"
                               f" {size - got} more expected)")
                return got, size
        except urllib.error.HTTPError as exc:
            # The host ANSWERED. A 404 is about this item — its bytes are gone,
            # which is the item's own state — and stays an item error. A 5xx is
            # the host in trouble and belongs to the slice.
            if exc.code >= 500:
                raise HostUnreachable(
                    f"could not fetch {url}: {exc}") from exc
            raise LookupError(f"could not fetch {url}: {exc}") from exc
        except _TRANSPORT as exc:
            raise _Cut(got, size, f"{type(exc).__name__}: {exc}") from exc

    def derived(self, item: dict, kind: str,
                make: Callable[[bytes], bytes],
                media_type: str = "application/octet-stream",
                timeout: float | None = None) -> "Derived":
        """This item's whole file in another form — made once, then kept.

        For a form that is expensive to make and needed by more than one step:
        a conversion through a helper, a normalised copy. The host's rendition
        of `kind` is the cache: when the file has one for its current
        generation, those bytes are the answer and `make` is not called. When
        it has none, `make` gets the file's bytes and what it returns is the
        answer — and is handed to the host to keep, if this step's node
        declared `kind` in its `renditions`; return `Derived.rendition` in your
        `Result` then, as with `put_rendition`. A step that did not declare it
        (a figure step, a drawing) uses the bytes and keeps nothing: what is
        recorded about a file is said by the step that says it makes it.

        A declaring step records the form even when the host already had it,
        because a rendition belongs to the step that records it, and the step
        that made it first may be swept with its run."""
        url = item.get("content_url")
        if not url:
            raise LookupError(f"item {item.get('id')} carries no content_url")
        key = (url, kind)
        made = False
        # One maker per form, process-wide: the pages of one file arrive
        # together on several threads, and each finding the cache empty used
        # to make the whole form again beside the others. The first one in
        # makes it; the rest wait at the gate and are answered from memory.
        with self._derived_gate(key, kind):
            data = _derived_get(key)
            if data is None:
                data = self._stored_rendition(url, kind, timeout)
            if data is None:
                data = make(self.fetch(item, timeout))
                made = True
            _derived_put(key, data)
        rendition = (self.put_rendition(item, kind, data, media_type)
                     if kind in self.renditions else None)
        return Derived(data=data, rendition=rendition, made=made)

    def rendition_of(self, item: dict, kind: str,
                     timeout: float | None = None) -> bytes | None:
        """The host's `kind` form of this item's file, or None where it has
        none — and never made here.

        For a step that can USE a form another step makes and can do without
        it: a page step reading the OCR'd copy of its scan when there is one,
        and recognising the page itself when there is not. `derived` is the
        wrong door for that, because a missing form is something it makes, of
        the whole file, inside one item.

        Asked with a one-byte range first. The host answers a form it does not
        have with the FILE, and a step asking once per page would otherwise
        download the whole report every time to learn that there is no copy.
        An absence is remembered for the rest of the slice; a form that is
        there is kept like a derived one, by its content address."""
        url = item.get("content_url")
        if not url:
            raise LookupError(f"item {item.get('id')} carries no content_url")
        key = (url, kind)
        with self._lock:
            if key in self._absent:
                return None
        with self._derived_gate(key, kind):
            data = _derived_get(key)
            timeout = timeout or FETCH_TIMEOUT_S
            if data is None and self._has_rendition(url, kind, timeout):
                data = self._stored_rendition(url, kind, timeout)
            if data is None:
                with self._lock:
                    self._absent.add(key)
                return None
            _derived_put(key, data)
            return data

    @contextlib.contextmanager
    def _derived_gate(self, key: tuple[str, str], kind: str) -> Iterator[None]:
        """Hold the one seat for making `key`. A thread that has to wait for
        another to finish says so (`_waiting`): the form it waits for may be
        two hundred pages through OCR, and another slice's silence budget does
        not know that."""
        with _derived_lock:
            entry = _derived_gates.setdefault(key, [threading.Lock(), 0])
            entry[1] += 1
        try:
            if not entry[0].acquire(blocking=False):
                with self._waiting(f"another item's {kind} form"):
                    entry[0].acquire()
            try:
                yield
            finally:
                entry[0].release()
        finally:
            with _derived_lock:
                entry[1] -= 1
                if entry[1] <= 0:
                    _derived_gates.pop(key, None)

    def _has_rendition(self, url: str, kind: str, timeout: float) -> bool:
        """Whether the host would serve `kind` for this content address —
        asked for its first byte, read off `X-Content-Rendition`."""
        joiner = "&" if "?" in url else "?"
        headers = self._probe(f"{url}{joiner}rendition={kind}", timeout)
        return headers.get("X-Content-Rendition") == kind

    def _probe(self, url: str, timeout: float) -> http.client.HTTPMessage:
        """The headers the host answers `url` with, for its first byte."""
        if not self.host:
            raise LookupError(
                "no host address configured — set MPA_HOST so the plugin can "
                "fetch content back through the host")
        full = f"{self.host.rstrip('/')}{url}"
        headers = {"Range": "bytes=0-0"}
        if self.secret:
            headers["X-Plugin-Secret"] = self.secret
        req = urllib.request.Request(full, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
                return res.headers
        except urllib.error.HTTPError as exc:
            if exc.code >= 500:
                raise HostUnreachable(f"could not fetch {url}: {exc}") from exc
            raise LookupError(f"could not fetch {url}: {exc}") from exc
        except _TRANSPORT as exc:
            raise HostUnreachable(
                f"could not fetch {url}: {type(exc).__name__}: {exc}") from exc

    def _stored_rendition(self, url: str, kind: str,
                          timeout: float) -> bytes | None:
        """The host's rendition of `kind` for this content address, or None.

        The host answers a rendition it does not have with the FILE, and says
        which it served (`X-Content-Rendition`), so the header and not the
        status is the answer."""
        if not self.host:
            raise LookupError(
                "no host address configured — set MPA_HOST so the plugin can "
                "fetch content back through the host")
        joiner = "&" if "?" in url else "?"
        full = f"{self.host.rstrip('/')}{url}{joiner}rendition={kind}"
        headers = {"X-Plugin-Secret": self.secret} if self.secret else {}
        req = urllib.request.Request(full, headers=headers)
        try:
            with self._waiting(f"the host's {kind} rendition"), \
                    urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
                if res.headers.get("X-Content-Rendition") != kind:
                    return None
                return res.read()
        except urllib.error.HTTPError as exc:
            if exc.code >= 500:
                raise HostUnreachable(f"could not fetch {url}: {exc}") from exc
            raise LookupError(f"could not fetch {url}: {exc}") from exc
        except _TRANSPORT as exc:
            raise HostUnreachable(
                f"could not fetch {url}: {type(exc).__name__}: {exc}") from exc

    def chat(self, prompt: str, images: list[bytes] | None = None,
             model: str | None = None, num_ctx: int = 16384,
             num_predict: int = 2000, temperature: float | None = None,
             timeout: int = 600, structured: bool = False) -> "Answer":
        """Spend one model call — the host's model, through the host.

        **Why not your own.** A plugin is its own process and could perfectly
        well hold an endpoint of its own. Three things would stop working if it
        did. The deployment has one brake that holds every step spending a
        model so the GPU can go to the chat, and it can only hold calls it can
        see. A corpus may be confidential and "no page image leaves the house"
        is a promise the HOST makes; a plugin dialling out on its own is
        exactly what that promise forbids, and no manifest can be trusted to
        keep it instead. And an endpoint the operator has to configure a second
        time in every plugin is an endpoint that will be configured wrong once.

        **Declare it.** The node must carry `model_param`, the same
        declare-then-do rule as `text`, `attributes` and `renditions` — the
        brake reads that declaration BEFORE your step is dispatched, so a step
        that spends a model without saying so is one the operator cannot stop.
        The host refuses the call rather than letting that stand.

        `images` are raw PNG bytes, base64'd on the way. They DO travel in the
        request body, which is the one place this contract puts bytes in a
        payload: `fetch` and `put_rendition` both avoid it, and the reason they
        can is that both ends already know where the bytes live. A page you
        have just rendered exists nowhere but in your process, and the model is
        the host's — so either the picture goes host-ward or the promise above
        does. Keep them to what a model can actually read; a page at 150 dpi is
        the size this was built for.

        `model` defaults to whatever the operator set in this step's model
        parameter, which is almost always what you want: the picker in the
        editor is what that parameter is FOR.

        **Say what SHAPE your answer is, not how to decode it.** `structured`
        is true when you are asking for a form — JSON, an id, a list of ids —
        and false when you are asking for language. That is the whole of the
        sampling contract, and it is deliberately this small: which sampler is
        safe is a property of the MODEL, and the model is the host's. A
        transcription decoded greedily falls into a repetition loop and a form
        decoded with a repetition penalty loses the tokens a form is built out
        of, and neither of those is a fact about your plugin.

        `temperature` used to default to **0.0** here, which is greedy
        decoding — the documented way to make the model family behind this host
        repeat itself forever, and the one setting a retry cannot escape. It
        defaults to nothing now, and nothing means the host's preset for the
        shape you declared. Setting it still works and still wins, for the
        cases where you really do want one pinned answer.
        """
        if not self.host:
            raise LookupError(
                "no host address configured — set MPA_HOST so the plugin can "
                "reach the model through the host")
        payload = {
            "kind": self.kind, "step_key": self.step_key,
            "prompt": prompt, "model": model or self.model,
            "num_ctx": int(num_ctx), "num_predict": int(num_predict),
            "structured": bool(structured),
            "images": [base64.b64encode(png).decode()
                       for png in (images or ())],
        }
        # Absent, not null: an older host reads a missing key as "use your
        # default" and a null as a temperature of zero.
        if temperature is not None:
            payload["temperature"] = float(temperature)
        url = f"{self.host.rstrip('/')}/api/plugins/model/chat"
        headers = {"Content-Type": "application/json"}
        if self.secret:
            headers["X-Plugin-Secret"] = self.secret
        # The call's tokens travel with the item (`tokens.py`) when one is
        # being worked on here; the door then books nothing itself.
        if tokens.active():
            headers[tokens.ACCOUNTED] = tokens.BY_ITEM
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode(), headers=headers,
            method="POST")
        try:
            with self._waiting("the host's model"), \
                    urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
                body = json.loads(res.read())
        except urllib.error.HTTPError as exc:
            # A refusal is the host telling you something about YOUR step —
            # an undeclared model parameter, an unknown kind — so it comes back
            # as text rather than as a stack trace three layers down.
            return Answer(ok=False, error=f"{exc.code}: {exc.read()[:400]!r}")
        except _TRANSPORT as exc:
            return Answer(ok=False, error=f"{type(exc).__name__}: {exc}")
        # Also for a refused answer (`ok: false`): it was computed all the same.
        tokens.charge_answer(body.get("usage") if isinstance(body, dict)
                             else None)
        return Answer(ok=bool(body.get("ok")), text=str(body.get("text") or ""),
                      error=body.get("error"),
                      duration_s=body.get("duration_s"))

    def wake_model(self, model: str | None = None, timeout: int = 420) -> bool:
        """Ask the host to wake the service that serves a model, and wait.

        You do not need this to call {@link chat}: that door wakes the service
        itself before it forwards. You need it when your work reaches a model
        WITHOUT going through the door — you post to a service of your own that
        calls a model on your behalf, so the host has no request of yours to be
        patient with, and what comes back to you is that service relaying a
        failure it did not cause.

        On a deployment that scales its GPU services to zero, that failure is
        just "not awake yet". Reported against the item, it reads as a model
        that could not read the page, and the next slice hits it again. Call
        this ONCE before such a slice.

        Waking is the host's to do and not yours, for the same reason spending
        is: which services exist, which one serves a model name and how one is
        started belongs to the deployment. A plugin that could do it itself
        would be a plugin holding a second address.

        Cheap on repetition — the host remembers a service it has just woken —
        so calling it per slice and per item cost the same. Returns False when
        the host says the service will not come up (no VRAM, budget spent).
        That is an environment failure of the whole slice and not a fault of
        the item you happened to be holding, so say so — `raise
        HostUnreachable(...)` and the host holds the step and charges nobody.
        Returning an error result instead spends every item's attempts on a
        service that was never asked anything.
        """
        if not self.host:
            raise LookupError(
                "no host address configured — set MPA_HOST so the plugin can "
                "reach the model through the host")
        payload = {"kind": self.kind, "step_key": self.step_key,
                   "model": model or self.model}
        url = f"{self.host.rstrip('/')}/api/plugins/model/wake"
        headers = {"Content-Type": "application/json"}
        if self.secret:
            headers["X-Plugin-Secret"] = self.secret
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode(), headers=headers,
            method="POST")
        try:
            with self._waiting("a model service waking up"), \
                    urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
                return bool(json.loads(res.read()).get("ok"))
        except _TRANSPORT:      # HTTPError is a URLError
            return False

    def put_rendition(self, item: dict, kind: str,
                      data: "bytes | str | os.PathLike",
                      media_type: str = "application/octet-stream",
                      timeout: int = 120) -> "Rendition":
        """Hand the host a derived form of this item's whole file.

        The door OUT, and the mirror of `fetch`: bytes never travel in a run
        payload in either direction, so a variant you have made goes to the
        host — its blob store, its retention sweep, its decision about what a
        confidential corpus may hold — and you get back a key.

        Storing and RECORDING are two steps on purpose. This stores; the
        `Rendition` it hands back is what you return in your `Result`, and the
        host writes the row when it applies the result, step-keyed, in the same
        transaction as everything else your step said. Fail after this call and
        you have left an orphan blob, which the sweep collects; the other order
        would leave a row pointing at bytes nobody accepted, which is a
        reader's 404.

        `data` may be the path of a file holding the form instead of its
        bytes: it is then streamed from disk, so a searchable copy of a 2 GB
        scan is not held in memory to be sent.
        """
        file_id = item.get("file_id") or item.get("id")
        if not file_id:
            raise LookupError(f"item {item.get('id')} names no file")
        if not self.host:
            raise LookupError(
                "no host address configured — set MPA_HOST so the plugin can "
                "hand a rendition back to the host")
        url = f"{self.host.rstrip('/')}/api/content/{int(file_id)}/rendition/{kind}"
        headers = {"Content-Type": media_type}
        if self.secret:
            headers["X-Plugin-Secret"] = self.secret
        try:
            with contextlib.ExitStack() as stack:
                body = data
                if isinstance(data, (str, os.PathLike)):
                    headers["Content-Length"] = str(os.path.getsize(data))
                    body = stack.enter_context(open(data, "rb"))  # noqa: SIM115
                req = urllib.request.Request(url, data=body, headers=headers,
                                             method="PUT")
                with self._waiting(f"the host taking a {kind} rendition"), \
                        urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
                    answer = json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code >= 500:
                raise HostUnreachable(
                    f"could not store a {kind} rendition: {exc}") from exc
            raise LookupError(
                f"could not store a {kind} rendition: {exc}") from exc
        except _TRANSPORT as exc:
            raise HostUnreachable(f"could not store a {kind} rendition: "
                                  f"{type(exc).__name__}: {exc}") from exc
        return Rendition(kind=kind, blob_ref=str(answer["blob_ref"]),
                         media_type=media_type)


@dataclass
class Derived:
    """What `Step.derived` answered: the bytes, the rendition to return when
    the step records one, and whether they were made by this call."""
    data: bytes
    rendition: "Rendition | None" = None
    made: bool = False


_derived_cache: "OrderedDict[tuple[str, str], bytes]" = OrderedDict()
_derived_size = 0
_derived_lock = threading.Lock()
#: One seat per form being made: `(content_url, kind)` -> [lock, holders].
#: Guarded by `_derived_lock`, dropped when nobody holds or waits for it.
_derived_gates: dict[tuple[str, str], list] = {}


def _derived_get(key: tuple[str, str]) -> bytes | None:
    with _derived_lock:
        data = _derived_cache.get(key)
        if data is not None:
            _derived_cache.move_to_end(key)
        return data


def _derived_put(key: tuple[str, str], data: bytes) -> None:
    """Keep a form by its content address — which names the file's
    generation, so a changed file is a different key and never a stale hit."""
    global _derived_size
    if not DERIVED_CACHE_BYTES or len(data) > DERIVED_CACHE_BYTES:
        return
    with _derived_lock:
        old = _derived_cache.pop(key, None)
        if old is not None:
            _derived_size -= len(old)
        _derived_cache[key] = data
        _derived_size += len(data)
        while _derived_size > DERIVED_CACHE_BYTES and _derived_cache:
            _, dropped = _derived_cache.popitem(last=False)
            _derived_size -= len(dropped)


def _derived_clear() -> None:
    """For tests: forget every kept form."""
    global _derived_size
    with _derived_lock:
        _derived_cache.clear()
        _derived_size = 0
