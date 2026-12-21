"""The one global: which host the engine is running in.

Everything outside the engine — database, blobs, models, tracing, settings —
is handed over here once at startup and reached through the small accessors
below. That is deliberately a module-level singleton and not a context object
threaded through every call: the executors are already parameterised by node,
step and item, and adding a sixth argument to carry the host through 1.700
lines of executor code would obscure exactly the part that matters.

    from mpa_corpus import runtime
    runtime.configure(runtime.Runtime(store=..., blobs=..., chat=..., embed=...))

Nothing is configured by default. A call into the engine without a runtime
fails loudly and immediately (`RuntimeError`) rather than reaching for a
half-configured global later, in a worker thread, three steps into a run.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mpa_corpus import ports, storage
from mpa_corpus.config import DEFAULT as DEFAULT_CONFIG, EngineConfig


@dataclass(frozen=True)
class Runtime:
    """The host, assembled. Four ports are required; the rest have defaults
    that do nothing, so a small host (a test, a CLI, a foreign application that
    only wants the graph) is not forced to invent them."""

    store: ports.Store
    blobs: ports.Blobs
    chat: ports.Chat
    embed: ports.Embed
    settings: ports.Settings | None = None
    #: How the host reaches its plugins. None means the deployment has none —
    #: a plugin step then reports its plugin as unreachable, which is the same
    #: state as one that is down, and for the same reason: neither is the
    #: corpus being broken.
    plugin_transport: ports.PluginTransport | None = None
    tracer: Any = None
    config: EngineConfig = DEFAULT_CONFIG
    sources_dir: Path | None = None
    #: Which projects each domain holds and analyses (`mpa_corpus.domains`):
    #: domain -> `domains.Scope`. None: one domain, holding everything.
    domain_scope: Any = None
    #: A domain's description for `{holdings}` in a pipeline prompt
    #: (`mpa_corpus.holdings`): domain -> the sentence, or "". None: no
    #: description anywhere.
    holdings: Any = None
    #: The search rings a domain's queries read (`mpa_corpus.vocabulary`):
    #: `(conn, domain) -> [{"kind", "members": [{"term", "role"}]}]`. A ring
    #: member that is a vocabulary value makes the ring's other members its
    #: spellings. None: a value has no other spelling.
    rings: Any = None
    #: Where a finished slice reports what it spent (`ports.Usage`,
    #: `mpa_corpus.usage`). None: nothing is accounted.
    usage: Any = None
    #: Who owns a project's files, as SQL over a `projects` alias: alias ->
    #: an expression, NULL for no owner. Two copies of a file share an answer
    #: only under the same owner (`mpa_corpus.copies`); the host's owner is
    #: the access group. None: no answer is shared between files.
    owner: Any = None


_runtime: Runtime | None = None


def configure(runtime: Runtime) -> None:
    """Install the host. Called once, at process start.

    Registers the built-in storage provider over the host's blob store, so a
    `files` row that says `storage_plugin = 'builtin'` can be read back without
    the host wiring anything further. A host that brings its own providers
    registers them afterwards (`mpa_corpus.storage.register`); replacing
    'builtin' is allowed and is how stage 4 will move it out to a plugin."""
    global _runtime
    _runtime = runtime
    storage.register(storage.BlobStorage(runtime.blobs))


@contextmanager
def using(runtime: Runtime):
    """Install a runtime for the duration of a block, then put the previous one
    back. For a test that wants one port replaced, and for a host that drives
    two corpora out of one process."""
    global _runtime
    previous = _runtime
    previous_providers = storage.registered()
    _runtime = runtime
    storage.register(storage.BlobStorage(runtime.blobs))
    try:
        yield runtime
    finally:
        _runtime = previous
        storage.reset()
        for provider in previous_providers.values():
            storage.register(provider)


def configured() -> bool:
    return _runtime is not None


def current() -> Runtime:
    if _runtime is None:
        raise RuntimeError(
            "mpa_corpus is not configured — call mpa_corpus.runtime.configure() "
            "with a Runtime before using the engine")
    return _runtime


# --- The accessors the engine actually uses ----------------------------------
# Thin on purpose: a call site says `connect()` or `get_blobs()` and reads like
# the host's own code, while the object behind it is the injected one.

def connect():
    """A connection to the corpus database. The caller closes it."""
    return current().store.connect()


def get_blobs() -> ports.Blobs:
    return current().blobs


def plugins() -> ports.PluginTransport | None:
    """The plugin transport, or None when the deployment configured none.

    None rather than a raising stub: "there are no plugins" is an ordinary
    state of this tool, not a misconfiguration, and the executor turns it into
    the same honest message a plugin that is down produces."""
    return current().plugin_transport if configured() else None


def chat() -> ports.Chat:
    return current().chat


def embedder() -> ports.Embed:
    return current().embed


def config() -> EngineConfig:
    """The deployment's facts. Defaults when nothing was configured, so a bare
    import (the node catalogue, a schema route) needs no runtime at all."""
    return current().config if configured() else DEFAULT_CONFIG


def sources_dir() -> Path:
    """Where the one-off reference exports (register, vocabulary)
    live. A host that has none gets a directory that simply holds nothing."""
    path = current().sources_dir
    return path if path is not None else Path("data/quellen")


# `joining_methods()` stood here until 2026-08-29. It was the host telling the
# engine which of an archive's process abbreviations count as joining methods
# rather than topics, so that `metadata.save_meta` could split one extracted
# list into two fields. Both halves of that are a DECLARATION now: `process`
# and `topic` are two declared fields, each naming the part of the vocabulary
# group it may answer from (`fields.vocabulary_groups`), and the engine no
# longer has an opinion about welding.
