"""What the engine needs from its host — and nothing more.

The pipeline computes; it does not own a database, a file store, a model
endpoint or a tracing backend. Those arrive as objects satisfying the protocols
below and are handed over once, at startup, through `runtime.configure()`.

All of them are `typing.Protocol`s, structurally checked: a host implementation
does not import or inherit anything from here, it simply has the methods. The
research tool's `BlobStore`, its `services.llm` and its `backend.tracing`
already do.

The database is a port like the others, with one difference: the package SHIPS
its adapter (`store.sql`). The derivation of open work is a query, not a
formula — "what is still to do for this step" is one statement over files,
pages, items and step_results with the branch, scope and unit filters folded
in, and that is exactly what makes the scheduler cheap. Splitting it into
row-wise protocol calls would trade the property away for a purity nobody
benefits from. A host with a schema of its own therefore implements `Store`
against its own tables; a host without one takes the schema the package brings.
"""
from __future__ import annotations

from pathlib import Path
from typing import (Any, Callable, Iterable, Iterator, Protocol,
                    runtime_checkable)

from mpa_corpus.sampling import Sampling


@runtime_checkable
class Store(Protocol):
    """The database the corpus and the graph live in."""

    #: "sqlite" or "postgres" — the two dialects the shipped SQL speaks.
    dialect: str

    def connect(self) -> Any:
        """A DB-API connection with `?` placeholders and dict-like rows.

        Handed out per unit of work and closed by the caller. The engine never
        holds one across a step."""

    def ensure_schema(self) -> None:
        """Create what is missing. Idempotent, and safe to call at every start."""


@runtime_checkable
class Blobs(Protocol):
    """The original PDFs and every rendered byte beside them."""

    def read(self, key: str) -> bytes: ...
    def put(self, key: str, data: bytes) -> None: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def iter_keys(self, prefix: str = "") -> Iterable[str]: ...
    def stream(self, key: str, chunk: int = 1 << 20) -> Iterator[bytes]: ...


class ChatResult(Protocol):
    """What one model call returns. `text` is the answer with any reasoning
    chain already stripped; `ok` says whether it arrived at all."""

    ok: bool
    text: str
    error: str | None


@runtime_checkable
class Chat(Protocol):
    """A chat/vision model endpoint.

    `num_ctx` is part of the contract, not a hint: a page image plus prompt plus
    output fits in 16k, and a model loaded without the limit takes the
    deployment default instead — which is the difference between a 4 GB and a
    70 GB KV cache."""

    def chat(self, prompt: str, images: list[str] | None = None,
             model: str | None = None, num_ctx: int = 16384,
             num_predict: int = 2000, temperature: float | None = None,
             think: bool = False, timeout: int | None = None,
             base: str | None = None, sampling: Sampling | None = None,
             structured: bool = False) -> ChatResult:
        """One call. `images` are base64 PNGs without the data: prefix.

        `sampling` is HOW the answer is decoded (`mpa_corpus.sampling`) — the
        step's parameters, resolved. It travels as one object rather than as
        six keywords because it is one decision, and because a host has to send
        all of it or none of it: a `top_p` without its temperature decodes
        differently from either.

        `temperature` survives as a shorthand for the one value most callers
        ever set, and overrides the sampler's when given. It used to default to
        **0.0** — greedy decoding, which the model family running here
        documents as the way to produce endless repetitions, and which no retry
        can escape because `argmax` of an unchanged input is unchanged. It
        defaults to nothing now, and nothing means the preset.

        `structured` says the answer is a form (JSON, an id, a list of ids)
        rather than language. A host may decode it more conservatively and
        should treat a truncated one as a failure: half an object is not a
        partial answer.
        """

    def warmup(self, model: str, num_ctx: int, retries: int = 10,
               base: str | None = None) -> bool:
        """Load the model before a batch, so the first item is not the one that
        pays the cold start. False when it did not come up."""

    def service_of(self, model: str | None) -> str | None:
        """The OpenAI-compatible service behind a model tag, if it is not
        served natively."""

    def loaded(self) -> set[str]:
        """Model tags resident in GPU memory — the scheduler's model affinity
        rides on this. An empty set is a valid answer and costs ordering, never
        correctness."""

    def is_cold(self, model: str | None = None) -> bool: ...

    def wait_ready(self, service: str, timeout_s: float | None = None) -> None:
        """Wake a scale-to-zero service AND wait until it reports ready — for
        the executors whose traffic does not go through the patient chat
        helper (the layout parser calls the recognizer itself and only relays
        a failure). Raises when the service is refused (no VRAM) or the wait
        budget is spent; a transport hiccup is retried, not raised."""

    def bases(self) -> list[str]:
        """The endpoints a batch may be spread over. One entry is the normal
        case; several mean several GPUs."""

    def post_json(self, url: str, payload: dict, headers: dict | None = None,
                  timeout: int | None = None) -> dict:
        """Plain JSON POST for the services that are not chat endpoints (the
        embedding API, the layout parser)."""


class EmbedRefused(ValueError):
    """The embedding service answered, and refused the request (a 4xx): not
    away, not busy, but unwilling to embed what it was sent.

    Raised by an `Embed` transport so the engine can tell this from an outage.
    Whether the texts are at fault or the request is, the transport cannot
    know; the engine finds out (`mpa_corpus.embed.embed_each`)."""


@runtime_checkable
class Embed(Protocol):
    """The embedding models. Texts and images, because a corpus of reports is
    both."""

    def embed_texts(self, texts: list[str], model: str,
                    num_ctx: int | None = None,
                    timeout: int | None = None) -> list[Any]:
        """Vectors for a batch of ALREADY FORMATTED texts.

        The model-specific prefixes are applied in `mpa_corpus.embed` before
        the call, on purpose: a query embedded differently than the corpus was
        is a query against a different space, and that rule must exist exactly
        once.

        A service that refuses the batch raises `EmbedRefused`; anything else
        that goes wrong (unreachable, 5xx, timeout) raises what it raised."""

    def embed_images(self, pngs: list[bytes], model: str | None = None,
                     timeout: int | None = None) -> list[Any]:
        """One vector per PNG, from a model that embeds text and images into
        the same space."""


@runtime_checkable
class Settings(Protocol):
    """The handful of operating switches the scheduler reads at runtime (the
    pause toggles, the OCR language). Same signature as a settings table."""

    def get_setting(self, key: str, conn: Any = None) -> str: ...
    def get_settings(self, conn: Any = None) -> dict[str, str]: ...
    def set_setting(self, key: str, value: str, conn: Any = None) -> None: ...


class Tracer(Protocol):
    """Optional. Anything with the surface of `mpa_corpus.tracing`'s no-op —
    `span`, `child`, `current_span`, `set_inputs`, `set_outputs`, `flush` and
    the span-type constants. Left out, nothing is traced and no call site
    branches."""


@runtime_checkable
class Usage(Protocol):
    """Optional. Where the engine hands what a slice spent (`mpa_corpus.usage`):
    its interval, its items and their milliseconds per file, and the tokens
    of the model calls made for it. The host knows which group a file belongs
    to and keeps the accounting; the engine keeps none. Must not raise — and
    a raise is logged and dropped all the same."""

    def slice_done(self, record: dict) -> None: ...


@runtime_checkable
class PluginTransport(Protocol):
    """How the host reaches a plugin — and the only way the engine does.

    Addresses, credentials, timeouts and retries are the HOST's: the package
    holds no `MPA_*` and no URL, it holds the contract. The engine says "ask
    plugin `pdf` to do this" and the host decides what that means over the wire.

    That is also what keeps the confidential corpus behind one door. A plugin
    that needs bytes does not get them in the payload; it asks the host, and the
    host asks whoever stores them. One authentication model, one audit point,
    one place to cache.
    """

    def manifest(self, plugin_id: str) -> dict:
        """What the plugin says it contributes. Raises if it cannot be reached
        — a cached manifest is the host's answer to that, not the engine's."""

    def invoke(self, plugin_id: str, path: str, payload: dict,
               timeout: int | None = None,
               on_progress: Callable[[dict], None] | None = None) -> dict:
        """One call into a plugin. `path` is relative to whatever address the
        deployment gave it, so the engine never composes a URL.

        `timeout` is how long the plugin may say NOTHING, not how long the call
        may take. A slice reports itself while it works and every note resets
        it, which is what lets a step whose slice takes an hour be told apart
        from one that has hung — the length of the work is a fact about the
        corpus and the host cannot know it, but "has it said anything lately"
        is a question the host can always answer. `on_progress` is handed each
        note as it arrives; a transport that carries none simply never calls
        it."""

    def ready(self, plugin_id: str) -> dict:
        """What the plugin can do at THIS moment — `GET /ready`.

        Its own verb rather than an `invoke`, for the reason the answer is
        worth having: it must be asked with a short timeout and it must not be
        retried. A readiness check that hangs would hold up the loop that would
        otherwise have scheduled every step this plugin is not needed for.
        Raises when it cannot be asked, which is a THIRD state and not "not
        ready"."""

    def available(self, plugin_id: str) -> bool:
        """Whether a call would reach it at all. False is a legitimate state,
        not an error: a plugin being down must degrade the runs page and not
        the corpus."""

    def invoke_bytes(self, plugin_id: str, path: str, payload: dict,
                     timeout: int | None = None) -> tuple[str, bytes]:
        """A JSON address in, bytes out — a RENDERING of one item.

        Its own verb because neither of the others fits: a page raster in a
        JSON body would be base64, and what goes in is a locator and a content
        URL, which is a body and not a path. Returns the media type beside the
        bytes, because only the plugin knows whether it drew a PNG or a WEBP."""

    # -- bytes ----------------------------------------------------------------
    # A storage plugin holds files, and files are not JSON. These four are the
    # byte verbs, separate from `invoke` because a 1.5 GB report must never be
    # base64 in a payload — `get_bytes` streams and the caller decides how much
    # of it to hold.

    def put_bytes(self, plugin_id: str, path: str, data: bytes) -> None: ...

    def get_bytes(self, plugin_id: str, path: str,
                  chunk: int = 1 << 20) -> Iterator[bytes]: ...

    def head_bytes(self, plugin_id: str, path: str) -> dict | None:
        """Size and revision without the bytes — what lets the reconciliation
        loop notice a changed file without downloading the corpus to find
        out."""

    def delete_bytes(self, plugin_id: str, path: str) -> None: ...


class Corpus(Protocol):
    """The domain around the corpus that the engine reads but does not own:
    where the one-off reference exports live, and which of the extracted
    process names count as joining methods rather than topics."""

    sources_dir: Path
    joining_methods: frozenset[str]
