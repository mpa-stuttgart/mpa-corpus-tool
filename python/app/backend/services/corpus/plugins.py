"""This tool as a host of plugins: addresses, secrets, and the startup gate.

The package holds the CONTRACT (`mpa_corpus.plugins`) and no address, no
credential and no `MPA_*`. This module is the other side of that seam. It
reads the deployment's inventory, talks HTTP, caches what it learns, and
decides — with a stated reason, every time — whether a plugin is enabled.

    MPA_PLUGINS="pdf=http://pdf-plugin:8080,docx=http://docx-plugin:8080"
    MPA_PLUGIN_SECRETS="pdf=…,docx=…"

Two variables and not one, on purpose. The inventory is ordinary configuration
and belongs where it can be read and reviewed — a compose file, a ConfigMap.
The secrets belong in whatever the deployment uses for secrets. Splitting them
costs one parse and keeps the inventory reviewable without exposing anything.

**An address is always a socket.** There is no shortcut for a first-party
plugin: the PDF plugin is reached exactly the way a third party's is, and the
development instance runs it as its own process too (`scripts/dev.sh`). The
host once had an `inprocess:` address form that imported a plugin into this
process, and it was removed — it saved a round trip and cost the only thing
worth having here, which is that the path our own plugin takes is the path we
are asking outside authors to take. A bug on that path had to be able to reach
us first.

**Startup never fails because a plugin is down.** An unreachable plugin whose
manifest was cached earlier is enabled from the cache and marked so; one that
has never been reached is recorded as unreachable and its nodes are simply
absent. What DOES stop a plugin being enabled is a manifest the host will not
believe — a changed digest under an unchanged version, a contract mismatch, a
missing dependency, a cycle. Each is written into `plugins.reason`, because a
plugin that is quietly not enabled looks exactly like one that is enabled and
does nothing.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import time
import urllib.error
import urllib.request
from typing import Callable

from backend.services import http_detail
from mpa_corpus import plugins as contract

_log = logging.getLogger("backend.plugins")

#: How long the host waits for a manifest at startup. Short: a plugin that
#: cannot answer in this is a plugin the tool starts without, and starting is
#: not the moment to wait on somebody else's cold start.
MANIFEST_TIMEOUT = int(os.environ.get("MPA_PLUGIN_MANIFEST_TIMEOUT", "5"))
#: How long a plugin may be SILENT during a call that does work. Overridable
#: per call, because a transcription step and a placement question are not the
#: same kind of wait.
#:
#: It used to be the budget for the whole call, and that is the thing that
#: changed (2026-09-08). A budget for the whole call is a number about work
#: whose size this host does not know: sixty-four pages of OCR is five minutes
#: on one report and fifty on the next, so the value had to be large enough for
#: the worst slice anyone might submit — and a plugin that had genuinely hung
#: then held a scheduler slot for exactly that long, every pass.
#:
#: `POST /run` now answers as it works (`mpa_plugin_sdk.server.NDJSON`): a line
#: for every page the plugin gets through, and a line for every stretch it
#: spends waiting at one of the host's own doors. Each one resets this. So the
#: work may take as long as the work takes, and the number here is asking the
#: only question the host can actually answer — has this plugin said anything
#: in the last five minutes.
#:
#: A plugin that streams nothing gets exactly what it had: the whole call under
#: this budget, which is what a third party mounting `dispatch` in their own
#: framework serves.
INVOKE_TIMEOUT = int(os.environ.get("MPA_PLUGIN_TIMEOUT", "300"))

#: How long a slice may go without MOVING, in seconds (`MPA_PLUGIN_STALL`,
#: 0 = no limit): no item settled and no count advanced, however much it says.
#:
#: The silence budget above trusts every note, and a note can be true for
#: ever. A parse queued behind the office plugin's byte budget says "waiting
#: for the parse budget" every fifteen seconds for as long as the parse ahead
#: of it takes, and one of those ran for hours; a thread computing a document
#: says "computing" for as long as it computes. On 2026-12-20 forty-five slices
#: had been open for seven to fourteen hours that way, nineteen of them on a
#: step that owed nothing, holding the slice ceiling from the files that were
#: still owed. So the host keeps a second clock: a result line or a note
#: naming a count it has not heard before (`done`) moves it; a note that the
#: plugin is waiting or computing does not. Past this the slice is cut like a
#: silent one, and the items that were computing at the end are the ones it
#: is laid at (`SliceCut.computing`, `executors.remote`).
#:
#: An hour: a healthy slice of the slowest step settles an item every few
#: minutes, and the longest single item measured (a 1.6 GB deck) parsed in
#: well under that.
STALL_S = int(os.environ.get("MPA_PLUGIN_STALL", "3600"))

#: How recent a "computing" note must be to name the items a stall is laid
#: at, in seconds: an item that computed an hour ago and has waited since is
#: not the one holding the slice.
_COMPUTING_FRESH_S = 120


class _Motion:
    """Whether a slice is moving, read off the lines it sends (`STALL_S`)."""

    def __init__(self, patience: float) -> None:
        self.patience = patience
        self.since = time.monotonic()
        self.counts: set[tuple] = set()
        self.computing: tuple[float, list[int]] = (0.0, [])

    def heard(self, note: dict) -> None:
        if note.get("note") == "computing":
            items = [int(i) for i in note.get("items") or ()
                     if isinstance(i, int) or str(i).isdigit()]
            self.computing = (time.monotonic(), items)
            return
        if note.get("done") is None:
            return                  # a wait, or a note without a count
        count = (note.get("note"), note.get("item"), note.get("done"),
                 note.get("total"))
        if count not in self.counts:
            self.counts.add(count)
            self.moved()

    def moved(self) -> None:
        self.since = time.monotonic()

    def check(self, delivered: list[dict]) -> None:
        """Raise `SliceCut(stalled=True)` once the slice has not moved for
        longer than the patience."""
        idle = time.monotonic() - self.since
        if not self.patience or idle <= self.patience:
            return
        when, items = self.computing
        fresh = items if time.monotonic() - when <= _COMPUTING_FRESH_S else []
        done = {int(r.get("item_id", -1)) for r in delivered}
        raise contract.SliceCut(
            f"the slice did not move for {int(idle)} s — no item settled and "
            "no count advanced, only notes that it was waiting or computing",
            delivered, stalled=True,
            computing=[i for i in fresh if i not in done])


#: And how long a DRAWING may take, which is a different question with a
#: different asker. `/run` is a batch: nobody is watching, and five minutes of
#: patience costs a scheduler slot. `/media` for the browser is a person
#: looking at a blank frame — five minutes there is not patience, it is a page
#: that never says it failed. The budget is the same kind (silence at a socket)
#: and the number is the one the waiting party would choose.
#:
#: Only the browser's door uses it. The same call made by a vision step
#: (`visuals.draw`) is batch work like any other and keeps `INVOKE_TIMEOUT`.
DRAWING_TIMEOUT = int(os.environ.get("MPA_PLUGIN_DRAW_TIMEOUT", "60"))

#: The content type a plugin answers `POST /run` with when it reports itself.
#: One JSON object per line; the last one is the answer.
NDJSON = "application/x-ndjson"

#: What the host does with a note a slice makes about itself. A callable and
#: not a return value, because the point of a note is that it arrives while the
#: call it belongs to is still running.
ProgressNote = Callable[[dict], None]


def _pairs(value: str) -> dict[str, str]:
    """`a=1,b=2` -> {'a': '1', 'b': '2'}. Entries without an `=` are ignored
    rather than guessed at — a malformed inventory should lose one plugin
    loudly in the log, not shift every address by one."""
    out: dict[str, str] = {}
    for chunk in (value or "").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            _log.warning("MPA_PLUGINS: ignoring %r — expected id=address", chunk)
            continue
        key, _, val = chunk.partition("=")
        key, val = key.strip(), val.strip()
        if key and val:
            out[key] = val
    return out


def _reported(res, on_progress: ProgressNote | None) -> dict:
    """Read an answer that arrives as it is made.

    Every line is a JSON object. `{"progress": …}` is a note and resets the
    socket's patience, but only a note with a count it has not named before
    tells the host the slice MOVED (`STALL_S`); `{"result": …}` is one item's result, sent the moment
    the item was done (`stream_results`); `{"error": …}` is the plugin saying
    it could not do the slice, in a place where the status line has long
    since gone out; anything else is the answer, and the last one wins. The
    answer's `results` are the delivered lines plus its own.

    A slice that is not answered to its end raises `SliceCut` with the lines
    that did arrive, so the items they settle are written and only the rest
    go back.

    An answer that never arrives is an error and not an empty result. A plugin
    killed halfway through a slice — the OOM killer during a large OCR, which
    is the case this whole mechanism exists for — would otherwise come back as
    `{}`, and `{}` reads to the applier as a plugin that returned no result for
    any item: sixty-four notes against sixty-four perfectly good pages, and
    nothing anywhere saying the process died.
    """
    answer: dict | None = None
    delivered: list[dict] = []
    motion = _Motion(STALL_S)
    try:
        for raw in res:
            line = raw.strip()
            if not line:
                continue
            message = json.loads(line.decode("utf-8"))
            note = message.get("progress")
            if note is not None:
                note = note if isinstance(note, dict) else {}
                motion.heard(note)
                if on_progress is not None:
                    on_progress(note)
                motion.check(delivered)
                continue
            if isinstance(message.get("result"), dict):
                delivered.append(message["result"])
                motion.moved()
                continue
            if "error" in message:
                raise contract.SliceCut(str(message["error"]), delivered)
            answer = message
    except TimeoutError as exc:
        # The socket's patience ran out: what was delivered stays delivered.
        raise contract.SliceCut(str(exc) or type(exc).__name__,
                                delivered) from exc
    except (OSError, http.client.HTTPException) as exc:
        # The connection went with the process — reset, or a chunk cut off
        # in the middle. Delivered stays delivered, and the cut says the
        # process died, which silence does not.
        raise contract.SliceCut(str(exc) or type(exc).__name__,
                                delivered, died=True) from exc
    if answer is None:
        raise contract.SliceCut(
            "the plugin stopped answering in the middle of a slice — "
            f"{len(delivered)} of its items were settled", delivered)
    if delivered:
        answer = {**answer,
                  "results": delivered + list(answer.get("results") or [])}
    return answer


class PluginRefused(RuntimeError):
    """A plugin's error answer, with the status it answered: a door that
    tells "this file will not convert" (422) from "not here" (404) from "away"
    (503) has to read it, not the sentence."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _failed(exc: urllib.error.HTTPError) -> RuntimeError:
    """The error to raise for a plugin's error answer.

    `HTTPError.__str__` is the status line and nothing else, and it is what
    ends up in the operator's face as the step's reason. The sentence the
    plugin wrote is in the body — a 503 saying the HOST was unreachable from
    the plugin reads as "Service Unavailable" without this, which points at the
    wrong end of the wire.

    Every door raises through here, the ones carrying BYTES included. Those
    were the half this rule did not reach when it was written: a crop that a
    plugin could not draw came back as "HTTP Error 500: Internal Server Error"
    on every scheduler pass, and the sentence naming the rectangle stayed in
    the plugin's log."""
    return PluginRefused(exc.code, f"{exc.code} {http_detail.detail(exc)}")


def addresses() -> dict[str, str]:
    return _pairs(os.environ.get("MPA_PLUGINS", ""))


def _secrets() -> dict[str, str]:
    return _pairs(os.environ.get("MPA_PLUGIN_SECRETS", ""))


class HttpTransport:
    """`ports.PluginTransport` over plain HTTP.

    The secret goes in a header on every call. The plugin presents it back when
    it fetches content or delegates, which is what lets the host tell WHO is
    asking for a byte and refuse a hop no `requires` entry allows."""

    def __init__(self, where: dict[str, str] | None = None,
                 secrets: dict[str, str] | None = None) -> None:
        self.addresses = dict(where if where is not None else addresses())
        self.secrets = dict(secrets if secrets is not None else _secrets())

    def _url(self, plugin_id: str, path: str) -> str:
        base = self.addresses.get(plugin_id)
        if not base:
            raise LookupError(f"no address configured for plugin {plugin_id!r}")
        return f"{base.rstrip('/')}/{path.lstrip('/')}"

    def _headers(self, plugin_id: str) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        secret = self.secrets.get(plugin_id)
        if secret:
            headers["X-Plugin-Secret"] = secret
        return headers

    def _request(self, url: str, plugin_id: str, data: bytes | None,
                 timeout: int, on_progress: ProgressNote | None = None) -> dict:
        """One call, and `timeout` is what the SOCKET is given.

        Which is the whole of the idle rule and the reason it needs no clock of
        its own: a socket timeout in Python is per read, not per call, so a
        plugin that keeps writing lines keeps being waited for, and one that
        stops is abandoned this many seconds later. Nothing here counts how
        long the work took, because nothing here knows how long the work should
        have taken.
        """
        headers = self._headers(plugin_id)
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST" if data else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
                if res.headers.get_content_type() == NDJSON:
                    return _reported(res, on_progress)
                body = res.read()
        except urllib.error.HTTPError as exc:
            raise _failed(exc) from exc
        return json.loads(body.decode("utf-8")) if body else {}

    def manifest(self, plugin_id: str) -> dict:
        return self._request(self._url(plugin_id, "/"), plugin_id, None,
                             MANIFEST_TIMEOUT)

    def ready(self, plugin_id: str) -> dict:
        """`GET /ready` — what the plugin can do at this moment.

        On the MANIFEST timeout and not the work one: this is a status check
        and a plugin that takes five minutes to say whether its mount is there
        has answered the question. A slow readiness check must never hold a
        status page for as long as a page of OCR is allowed to take."""
        return self._request(self._url(plugin_id, "/ready"), plugin_id, None,
                             MANIFEST_TIMEOUT)

    def invoke(self, plugin_id: str, path: str, payload: dict,
               timeout: int | None = None,
               on_progress: ProgressNote | None = None) -> dict:
        data = json.dumps(payload).encode("utf-8")
        return self._request(self._url(plugin_id, path), plugin_id, data,
                             timeout or INVOKE_TIMEOUT, on_progress)

    def available(self, plugin_id: str) -> bool:
        return plugin_id in self.addresses

    # -- bytes ----------------------------------------------------------------

    def put_bytes(self, plugin_id: str, path: str, data: bytes) -> None:
        req = urllib.request.Request(
            self._url(plugin_id, path), data=data, method="PUT",
            headers={**self._headers(plugin_id),
                     "Content-Type": "application/octet-stream"})
        try:
            with urllib.request.urlopen(req, timeout=INVOKE_TIMEOUT):  # noqa: S310
                pass
        except urllib.error.HTTPError as exc:
            raise _failed(exc) from exc

    def get_bytes(self, plugin_id: str, path: str, chunk: int = 1 << 20):
        """Streamed, never buffered whole: a 1.5 GB report has to be able to
        pass through this host without becoming a 1.5 GB string in it."""
        req = urllib.request.Request(self._url(plugin_id, path),
                                     headers=self._headers(plugin_id))
        try:
            res = urllib.request.urlopen(req, timeout=INVOKE_TIMEOUT)  # noqa: S310
        except urllib.error.HTTPError as exc:
            raise _failed(exc) from exc
        with res:
            while True:
                piece = res.read(chunk)
                if not piece:
                    return
                yield piece

    def invoke_bytes(self, plugin_id: str, path: str, payload: dict,
                     timeout: int | None = None) -> tuple[str, bytes]:
        """A JSON address in, bytes out — a rendering of one item.

        Not `invoke`: a page raster is 300 kB and base64 in a JSON body would
        make it 400 kB of string in two processes for a picture. Not
        `get_bytes` either: what goes IN is a locator and a content URL, which
        is a body and not a path."""
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self._url(plugin_id, path), data=body, method="POST",
            headers={**self._headers(plugin_id),
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(  # noqa: S310
                    req, timeout=timeout or INVOKE_TIMEOUT) as res:
                return (res.headers.get("Content-Type")
                        or "application/octet-stream"), res.read()
        except urllib.error.HTTPError as exc:
            raise _failed(exc) from exc

    def head_bytes(self, plugin_id: str, path: str) -> dict | None:
        req = urllib.request.Request(self._url(plugin_id, path), method="HEAD",
                                     headers=self._headers(plugin_id))
        try:
            with urllib.request.urlopen(req, timeout=MANIFEST_TIMEOUT) as res:  # noqa: S310
                headers = res.headers
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        size = headers.get("Content-Length")
        return {"size": int(size) if size is not None else None,
                "revision": headers.get("X-Content-Revision"),
                "etag": headers.get("ETag")}

    def delete_bytes(self, plugin_id: str, path: str) -> None:
        req = urllib.request.Request(self._url(plugin_id, path), method="DELETE",
                                     headers=self._headers(plugin_id))
        try:
            with urllib.request.urlopen(req, timeout=INVOKE_TIMEOUT):  # noqa: S310
                pass
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise


def plugin_for_secret(secret: str | None) -> str | None:
    """Which plugin presented this secret, if any.

    By VALUE rather than by name: a plugin says who it is by holding the secret
    the deployment gave that plugin, not by claiming an id in a header. Lives
    here rather than in a route because two routes ask it now, and "who is
    asking for the corpus" is not a question two copies may answer."""
    if not secret:
        return None
    for plugin_id, known in transport().secrets.items():
        if known and secret == known:
            return plugin_id
    return None


_transport: HttpTransport | None = None


def transport() -> HttpTransport:
    global _transport
    if _transport is None:
        _transport = HttpTransport()
    return _transport


def set_transport(value) -> None:
    """Replace the transport — for tests, and for a host that speaks something
    other than HTTP to its plugins."""
    global _transport
    _transport = value


# --- the cache ----------------------------------------------------------------

def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def cached(conn) -> dict[str, dict]:
    return {r["id"]: dict(r) for r in conn.execute("SELECT * FROM plugins")}


def _remember(conn, plugin_id: str, *, state: str, reason: str | None = None,
              manifest: dict | None = None, version: str | None = None,
              contract_version: str | None = None,
              digest: str | None = None, fetched: bool = False) -> None:
    row = conn.execute("SELECT id FROM plugins WHERE id = ?",
                       (plugin_id,)).fetchone()
    now = _now()
    if row is None:
        conn.execute(
            "INSERT INTO plugins (id, version, contract, digest, manifest_json,"
            " state, reason, fetched_at, checked_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (plugin_id, version, contract_version, digest,
             json.dumps(manifest) if manifest is not None else None,
             state, reason, now if fetched else None, now))
        return
    sets = ["state = ?", "reason = ?", "checked_at = ?"]
    params: list = [state, reason, now]
    if manifest is not None:
        sets += ["version = ?", "contract = ?", "digest = ?",
                 "manifest_json = ?", "fetched_at = ?"]
        params += [version, contract_version, digest, json.dumps(manifest), now]
    conn.execute(f"UPDATE plugins SET {', '.join(sets)} WHERE id = ?",
                 (*params, plugin_id))


# --- readiness ----------------------------------------------------------------
#
# The asking itself is the engine's (`mpa_corpus.plugins.refresh_readiness`),
# because the SCHEDULER is a caller too: a plugin's step that named a
# capability is held back while its plugin says the capability is missing, and
# a report only ever fetched by the status route would mean the hold happened
# only while somebody had the page open. What is left here is the name, so the
# route reads as it always did.

READY_TTL = contract.READY_TTL


def refresh_readiness(force: bool = False) -> None:
    """Ask every plugin that says it has an answer, at most every `READY_TTL`."""
    contract.refresh_readiness(force)


# --- startup ------------------------------------------------------------------

def secret_for(plugin_id: str) -> str:
    """The secret configured for a plugin id, empty when there is none."""
    return _secrets().get(plugin_id, "")


def adopt(conn, plugin_id: str, raw: dict) -> tuple[str, str | None]:
    """Believe (or refuse) a manifest that ARRIVED instead of being fetched.

    An agent that dials in brings its manifest on the handshake, because there
    is no address to fetch one from. Everything else is the same as at startup
    and deliberately so: the digest must not have moved under an unchanged
    version, the manifest must parse, and the contributions are registered
    through the same call. A connecting agent must not be an easier way into
    the registries than a configured address.

    Returns (state, reason). The caller closes the socket on `refused`.
    """
    if not isinstance(raw, dict) or not raw:
        return "refused", "the agent sent no manifest"
    was = cached(conn).get(plugin_id)
    fresh = contract.digest(raw)
    version = str(raw.get("version") or "")
    if was and was["digest"] and was["version"] == version \
            and was["digest"] != fresh:
        reason = (f"the manifest changed under an unchanged version ({version}):"
                  f" cached {was['digest']}, presented {fresh}. The version"
                  f" enters every step fingerprint, so this would silently"
                  f" re-use results the old code made.")
        _remember(conn, plugin_id, state="refused", reason=reason)
        conn.commit()
        return "refused", reason
    try:
        manifest = contract.parse(raw, expect_id=plugin_id)
    except contract.ManifestError as exc:
        _remember(conn, plugin_id, state="refused", reason=str(exc))
        conn.commit()
        return "refused", str(exc)
    try:
        # The transport is the socket one: this plugin has no address, and the
        # storage provider it may register has to reach it the way it arrived.
        from backend.services.corpus import channel

        contract.enable(manifest, transport=channel.TRANSPORT)
    except contract.ManifestError as exc:
        contract.disable(plugin_id)
        _remember(conn, plugin_id, state="refused", reason=str(exc))
        conn.commit()
        return "refused", str(exc)
    _remember(conn, plugin_id, state="enabled", reason=None, manifest=raw,
              version=manifest.version, contract_version=manifest.contract,
              digest=fresh, fetched=True)
    conn.commit()
    return "enabled", None


def _refuse(conn, states: dict[str, str], plugin_id: str, reason) -> None:
    _remember(conn, plugin_id, state="refused", reason=str(reason))
    states[plugin_id] = "refused"
    _log.error("plugin %s refused: %s", plugin_id, reason)


def _cached_manifest(conn, states: dict[str, str], plugin_id: str, was,
                     exc: Exception) -> dict | None:
    """The manifest on file for a plugin that does not answer, or None when it
    never answered (it is then marked unreachable either way)."""
    if was and was["manifest_json"] and was["state"] == "enabled":
        # It answered before and its manifest is on file: run from that.
        # A plugin being down degrades the runs page, not the corpus.
        raw = json.loads(was["manifest_json"])
        _remember(conn, plugin_id, state="unreachable",
                  reason=f"using the manifest cached at {was['fetched_at']}"
                         f" — {exc}")
        states[plugin_id] = "unreachable"
        _log.warning("plugin %s unreachable, using the cached manifest: %s",
                     plugin_id, exc)
        return raw
    _remember(conn, plugin_id, state="unreachable", reason=str(exc))
    states[plugin_id] = "unreachable"
    _log.warning("plugin %s unreachable and never cached: %s",
                 plugin_id, exc)
    return None


def _moved_under_version(was, raw: dict) -> str | None:
    """Why a served manifest is refused although its version did not move, or
    None when it is consistent with what is on file."""
    fresh = contract.digest(raw)
    version = str(raw.get("version") or "")
    if was and was["digest"] and was["version"] == version \
            and was["digest"] != fresh:
        # The version is what enters every step fingerprint. If the
        # content moved under it, the fingerprint is a lie: either the
        # plugin was rebuilt without bumping its version, or something
        # that is not the plugin is answering at that address.
        return (f"the manifest changed under an unchanged version "
                f"({version}): cached {was['digest']}, served {fresh}."
                f" The version enters every step fingerprint, so this"
                f" would silently re-use results the old code made."
                f" Bump the plugin's version, or check what is"
                f" answering at its address.")
    return None


def _manifest_of(conn, states: dict[str, str], plugin_id: str,
                 was) -> "contract.Manifest | None":
    """Fetch (or fall back to the cached) manifest of one plugin and parse it;
    None when the plugin is unreachable without a cache or refused."""
    try:
        raw = transport().manifest(plugin_id)
    except (urllib.error.URLError, OSError, ValueError, LookupError) as exc:
        raw = _cached_manifest(conn, states, plugin_id, was, exc)
        if raw is None:
            return None
    else:
        reason = _moved_under_version(was, raw)
        if reason is not None:
            _refuse(conn, states, plugin_id, reason)
            return None

    try:
        manifest = contract.parse(raw, expect_id=plugin_id)
    except contract.ManifestError as exc:
        _refuse(conn, states, plugin_id, exc)
        return None

    # An unreachable-but-cached plugin keeps the state and the reason set
    # above; a plugin that answered is provisionally enabled and may still
    # be refused by the dependency resolution below.
    if plugin_id not in states:
        _remember(conn, plugin_id, state="enabled", reason=None,
                  manifest=raw, version=manifest.version,
                  contract_version=manifest.contract,
                  digest=contract.digest(raw), fetched=True)
    return manifest


def _enable_in_order(states: dict[str, str], conn,
                     manifests: dict[str, "contract.Manifest"],
                     order) -> None:
    for plugin_id in order:
        try:
            # The transport goes with it: a plugin that holds bytes needs a way
            # to be asked for them, unlike a node type or a content type, which
            # are declarations and make no calls.
            contract.enable(manifests[plugin_id], transport=transport())
        except contract.ManifestError as exc:
            contract.disable(plugin_id)
            _refuse(conn, states, plugin_id, exc)
            continue
        states.setdefault(plugin_id, "enabled")
        _log.info("plugin %s@%s %s (%d nodes, %d content types)",
                  plugin_id, manifests[plugin_id].version, states[plugin_id],
                  len(manifests[plugin_id].nodes),
                  len(manifests[plugin_id].content_types))


def load(conn) -> dict[str, str]:
    """Bring the deployment's plugins up. Returns {plugin_id: state}.

    Never raises. Every outcome is a state with a reason beside it, because the
    alternative — a start that dies because somebody else's service is
    restarting — makes the tool as available as its least available plugin."""
    inventory = addresses()
    known = cached(conn)
    states: dict[str, str] = {}
    manifests: dict[str, contract.Manifest] = {}

    for plugin_id in sorted(inventory):
        manifest = _manifest_of(conn, states, plugin_id, known.get(plugin_id))
        if manifest is not None:
            manifests[plugin_id] = manifest

    if not manifests:
        conn.commit()
        return states

    try:
        order = contract.resolve(manifests)
    except contract.ManifestError as exc:
        # The graph is refused as a WHOLE — enabling half of a dependency ring
        # is how you get a plugin calling one that is not there.
        for plugin_id in manifests:
            _remember(conn, plugin_id, state="refused", reason=str(exc))
            states[plugin_id] = "refused"
        _log.error("plugin dependency graph refused: %s", exc)
        conn.commit()
        return states

    _enable_in_order(states, conn, manifests, order)
    conn.commit()
    return states
