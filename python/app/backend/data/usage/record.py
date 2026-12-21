"""Model tokens and pipeline slices, gathered in memory and flushed.

`spent(model, prompt, completion)` is called beside every place a model
answer carries a count (`services.llm`, the LangChain callback of a research
turn, the embedder, the reranker). Who the call was for is the context's:

  * inside a pipeline slice (`mpa_corpus.usage.current`) the tokens go to the
    slice, and the slice splits them over the groups of its files when it ends;
  * otherwise the innermost `spending(purpose, group)` names purpose and group
    (the lead agent, a worker, the stand, the check, ...); inside a scope of
    purpose `comparison` every purpose nested in it is the comparison's, the
    nested one kept as its `detail` (comparison/worker, comparison/verify),
    and a thread a turn starts runs in the turn's scope (`carried`);
  * otherwise purpose `other`, in the group of whoever is asking
    (`access.current`), else no group.

A flusher thread adds the buckets to the database every `FLUSH_S` (and on
`flush()`), and once a day forgets what is older than
`MPA_USAGE_RETENTION_DAYS`. A failed write puts the buckets back.
"""
from __future__ import annotations

import contextvars
import logging
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

_log = logging.getLogger(__name__)

#: How often the buckets go to the database.
FLUSH_S = 60.0
#: How long hourly rows and intervals are kept (host env, default 400 days).
RETENTION_DAYS = max(1, int(os.environ.get("MPA_USAGE_RETENTION_DAYS", "400")))

# Purposes. A step of a pipeline names its node kind in `detail`.
PIPELINE, DEMAND = "pipeline", "demand"
RESEARCH, WORKER, EVAL = "research", "worker", "eval"
#: A column of the direct comparison: everything its turn spends.
COMPARISON = "comparison"
STAND, VERIFY, MEND, LEDGER = "stand", "verify", "mend", "ledger"
NARRATOR, PROGRESS = "narrator", "progress"
EVIDENCE, SEARCH, ATTACHMENT, OTHER = "evidence", "search", "attachment", "other"


@dataclass(frozen=True)
class Scope:
    purpose: str
    group: int
    #: What within the purpose (a comparison's worker, stand, check, ...).
    detail: str = ""


_scope: contextvars.ContextVar[Scope | None] = contextvars.ContextVar(
    "usage_scope", default=None)

_lock = threading.Lock()
#: (hour, group, purpose, detail, pipeline, model) -> [service, p, c, calls,
#: estimated p, estimated c]
_tokens: dict[tuple, list] = {}
#: (hour, group, pipeline, kind, demand) -> [slices, slice_ms, items, item_ms,
#: ms_items, cpu_ms, cpu_items]
_steps: dict[tuple, list[int]] = {}
#: [(pipeline, group, started, finished)]
_spans: list[tuple[int, int, float, float]] = []


def hour_of(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:00:00Z", time.gmtime(ts))


def _viewer_group() -> int:
    try:
        from backend.data import access
        viewer = access.current()
        group = viewer.group() if viewer is not None else None
    except Exception:                                           # noqa: BLE001
        group = None
    return int(group or 0)


@contextmanager
def spending(purpose: str, group: int | None = None,
             detail: str = "") -> Iterator[Scope]:
    """Count the model calls of the block as `purpose`, for `group` — the
    enclosing scope's group, else the asker's, when None. Inside a
    comparison's scope the block stays the comparison's, `purpose` becoming
    its detail. Not for a block a generator yields inside (a resumed
    generator runs in another context)."""
    outer = _scope.get()
    if group is None:
        group = outer.group if outer is not None else _viewer_group()
    if (outer is not None and outer.purpose == COMPARISON
            and purpose != COMPARISON):
        purpose, detail = COMPARISON, purpose
    scope = Scope(purpose, int(group or 0), detail)
    token = _scope.set(scope)
    try:
        yield scope
    finally:
        _scope.reset(token)


def carried(fn):
    """`fn`, run in the scope of the caller — for a thread or a pool the
    caller hands work to, which starts without the caller's context. Only
    the scope travels, not the rest of the context."""
    scope = _scope.get()

    def run(*args, **kwargs):
        token = _scope.set(scope)
        try:
            return fn(*args, **kwargs)
        finally:
            _scope.reset(token)
    return run


def current_scope() -> Scope | None:
    return _scope.get()


def searching() -> Scope:
    """Whom a search-time call (query embedding, reranking) is for: the
    evidence ranking of `/api/evidence` stays itself, anything else is a
    search in the enclosing scope's group, else the asker's."""
    outer = _scope.get()
    if outer is not None and outer.purpose == EVIDENCE:
        return outer
    if outer is not None and outer.purpose == COMPARISON:
        return Scope(COMPARISON, outer.group, SEARCH)
    return Scope(SEARCH, outer.group if outer is not None else _viewer_group())


def service_of(model: str) -> str:
    """The compat service that serves `model`, or empty."""
    try:
        from backend.services import llm
        return llm.compat_service(model) or ""
    except Exception:                                           # noqa: BLE001
        return ""


def spent(model: str | None, prompt, completion, *,
          scope: Scope | None = None) -> None:
    """One model call answered with these counts. Never raises."""
    try:
        _spent(str(model or ""), int(prompt or 0), int(completion or 0), scope)
    except Exception as exc:                                    # noqa: BLE001
        _log.debug("usage of a %s call not counted: %s", model, exc)


def _spent(model: str, prompt: int, completion: int,
           scope: Scope | None) -> None:
    from mpa_corpus import usage as engine_usage
    service = service_of(model)
    heard = _heard.get()
    if heard is not None:
        heard.calls.append((model, service, prompt, completion))
        if not heard.book:
            return
    running = engine_usage.current() if scope is None else None
    if running is not None:
        running.add(model, service, prompt, completion)
        return
    scope = scope or _scope.get() or Scope(OTHER, _viewer_group())
    add_tokens(hour_of(time.time()), scope.group, scope.purpose, scope.detail,
               0, model, service, prompt, completion, 1)


class Heard:
    """The calls a block made (`heard`), for an answer that says what they
    spent. `book` False leaves booking them to whoever hears the answer."""

    __slots__ = ("book", "calls")

    def __init__(self, book: bool) -> None:
        self.book = book
        self.calls: list[tuple[str, str, int, int]] = []

    def usage(self) -> list[dict]:
        """The calls per model and service, as the model door answers them."""
        by: dict[tuple[str, str], list[int]] = {}
        for model, service, prompt, completion in self.calls:
            got = by.setdefault((model, service), [0, 0, 0])
            got[0] += prompt
            got[1] += completion
            got[2] += 1
        return [{"model": m, "service": s, "prompt_tokens": v[0],
                 "completion_tokens": v[1], "calls": v[2]}
                for (m, s), v in by.items()]

    def book_now(self) -> None:
        """Book the calls after all — their answer will not reach anyone
        (the block failed). Never raises."""
        if self.book:
            return
        self.book = True
        token = _heard.set(None)
        try:
            for model, _service, prompt, completion in self.calls:
                spent(model, prompt, completion)
        finally:
            _heard.reset(token)


_heard: contextvars.ContextVar[Heard | None] = contextvars.ContextVar(
    "usage_heard", default=None)


@contextmanager
def heard(book: bool = True) -> Iterator[Heard]:
    """Note the model calls of the block (`Heard.usage`). With `book` False
    they are not booked here: the plugin model door, for a call whose tokens
    travel with the item it was made for (`X-Mpa-Accounted: item`), which the
    host books when it applies the item's result line."""
    found = Heard(book)
    token = _heard.set(found)
    try:
        yield found
    finally:
        _heard.reset(token)


def add_tokens(hour: str, group: int, purpose: str, detail: str,
               pipeline: int, model: str, service: str, prompt: int,
               completion: int, calls: int, estimated_prompt: int = 0,
               estimated_completion: int = 0) -> None:
    """Add to a bucket. `estimated_*` say how many of `prompt`/`completion`
    are estimates rather than a server's count (they are included in them)."""
    key = (hour, int(group), purpose, detail or "", int(pipeline or 0), model)
    with _lock:
        got = _tokens.setdefault(key, [service, 0, 0, 0, 0, 0])
        got[0] = service or got[0]
        for i, value in enumerate((prompt, completion, calls,
                                   estimated_prompt, estimated_completion)):
            got[i + 1] += int(value)


def add_step(hour: str, group: int, pipeline: int, kind: str, demand: bool,
             values: list[int]) -> None:
    key = (hour, int(group), int(pipeline), kind, int(bool(demand)))
    with _lock:
        got = _steps.setdefault(key, [0] * 7)
        for i, value in enumerate(values):
            got[i] += int(value)


def add_span(pipeline: int, group: int, started: float,
             finished: float) -> None:
    with _lock:
        _spans.append((int(pipeline), int(group), float(started),
                       float(finished)))


def take() -> tuple[dict, dict, list]:
    """Everything gathered so far, and an empty memory."""
    global _tokens, _steps, _spans
    with _lock:
        out = (_tokens, _steps, _spans)
        _tokens, _steps, _spans = {}, {}, []
    return out


def give_back(tokens: dict, steps: dict, spans: list) -> None:
    """Put a batch whose write failed back, added to what came since."""
    for key, (service, *counts) in tokens.items():
        add_tokens(*key, service, *counts)
    for (hour, group, pipeline, kind, demand), values in steps.items():
        add_step(hour, group, pipeline, kind, bool(demand), values)
    with _lock:
        _spans.extend(spans)


def forget() -> None:
    """Drop what is in memory (tests)."""
    take()
