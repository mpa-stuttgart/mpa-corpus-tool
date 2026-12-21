"""MLflow tracing for the backend (optional, no-op without configuration).

Every agent turn, every search and every unit of analysis work lands as a trace
on the central MLflow server (NS mlflow, in-cluster http://mlflow.mlflow.svc:5000):
one root span per unit of work, one child
span per pipeline phase (retrieval, reranking, LLM call, tool, subagent, ingest,
OCR, metadata, figure description). Active ONLY when MLFLOW_TRACKING_URI is set —
without the variable (or without the mlflow-tracing package installed) every
helper here is a no-op and the backend runs unchanged (local `uv run dev`,
tests, older images, a rollback without rebuild).

Design rules:
- Tracing must NEVER fail a request or an analysis run: every mlflow call is
  wrapped, errors are logged and swallowed.
- Manual spans, NOT autolog: the LLM paths in backend.services.llm speak the
  native Ollama /api/chat over urllib (the num_ctx/keep_alive lesson from
  2026-07-10) — there is no SDK to hook into. The ONE exception is the LangGraph
  agent engine, which goes through langchain-ollama's ChatOllama. Note that
  mlflow.langchain.autolog() does NOT work for it: autolog patches the
  `langchain` umbrella package, which this project deliberately does not install
  (only langchain-core / langchain-ollama / langgraph). The equivalent without
  monkey-patching is langchain_callbacks() below — MLflow's own callback handler,
  handed to LangGraph in the RunnableConfig. It contributes the per-call LLM and
  token detail underneath our manual node spans.
- The active-span context is a contextvar (mlflow keeps its own runtime context,
  separate from the plain OpenTelemetry one) and does NOT survive a thread hop.
  The backend hops threads in two places:
    * SSE. The routes hand FastAPI a SYNC generator; Starlette drives it through
      iterate_in_threadpool, i.e. one anyio.to_thread.run_sync per next() — each
      resumption may land on a different worker thread with a fresh copy of the
      context (verified against starlette 1.3.1 / anyio 4.14.2). A span opened
      before a `yield` therefore loses its parent afterwards. `traced_events`
      solves this: the root span lives in a plain local variable (thread
      independent) and is re-attached to the context around every next() call, so
      everything the generator body runs — manual spans AND langchain autolog —
      nests correctly.
    * Executor fan-out. Subagents (services.agentgraph.subagents) and the VLM
      batch (services.vlm) submit work to a ThreadPoolExecutor. A @trace or a
      plain start_span() in the worker would open its own orphan root trace.
      Capture the parent in the CALLER with current_span() and adopt it in the
      worker with child(..., parent) — that also makes the span current inside
      the worker thread, so nested spans attach to it.

Span inputs/outputs are truncated per value (MPA_TRACE_CHARS, default 2000
characters) — report text is what flows through here, and a trace is for
diagnosis, not an archive. The MLflow server runs in-cluster, so this stays
within the local-only GDPR line (decision 2026-07-10); there is no cloud export.
"""
from __future__ import annotations

import logging
import os

# Mandatory workaround BEFORE the mlflow import: mlflow 3.14 has an import-lock
# deadlock between the telemetry thread and the MainThread (py-spy verified in
# another service, 2026-07-27). setdefault: deployment env wins.
os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
os.environ.setdefault("DO_NOT_TRACK", "true")
# Neither process start nor a request may hang on a stalled tracking server;
# trace export runs asynchronously in the background, never in the request path.
os.environ.setdefault("MLFLOW_HTTP_REQUEST_TIMEOUT", "10")
os.environ.setdefault("MLFLOW_HTTP_REQUEST_MAX_RETRIES", "2")
os.environ.setdefault("MLFLOW_ENABLE_ASYNC_TRACE_LOGGING", "true")

_log = logging.getLogger("backend.tracing")

TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "")
EXPERIMENT = os.getenv("MLFLOW_EXPERIMENT", "mpa-corpus")
# Per-value cap for span inputs/outputs (characters). Report pages and tool
# results run into tens of kilobytes; the trace should stay readable.
MAX_VALUE_CHARS = int(os.getenv("MPA_TRACE_CHARS", "2000"))

# Span types (mlflow.entities.SpanType values) — as literals so this module
# imports without mlflow present.
AGENT = "AGENT"
CHAIN = "CHAIN"
LLM = "LLM"
RETRIEVER = "RETRIEVER"
RERANKER = "RERANKER"
TOOL = "TOOL"
PARSER = "PARSER"
UNKNOWN = "UNKNOWN"

_mlflow = None
ENABLED = False

if TRACKING_URI:
    try:
        import mlflow

        mlflow.set_tracking_uri(TRACKING_URI)
        mlflow.set_experiment(EXPERIMENT)
        _mlflow = mlflow
        ENABLED = True
        print(f"MLflow tracing active: {TRACKING_URI} (experiment '{EXPERIMENT}')",
              flush=True)
    except Exception as _exc:   # noqa: BLE001
        print(f"MLflow tracing disabled (init failed): {_exc}", flush=True)
        _mlflow, ENABLED = None, False
else:
    print("MLflow tracing inactive (MLFLOW_TRACKING_URI not set)", flush=True)


# --- no-op span --------------------------------------------------------------

class _NoopSpan:
    """Stand-in handed out when tracing is off, so call sites need no branch."""

    def set_inputs(self, *_a, **_k): pass
    def set_outputs(self, *_a, **_k): pass
    def set_attributes(self, *_a, **_k): pass
    def set_attribute(self, *_a, **_k): pass
    def set_status(self, *_a, **_k): pass
    def end(self, *_a, **_k): pass


_NOOP_SPAN = _NoopSpan()


# --- values ------------------------------------------------------------------

def _shrink(value, limit: int | None = None):
    """Cap every string in a nested structure. A trace is for diagnosis — a
    30 kB tool result would only bloat it (the full text stays in the answer's
    derivation trace, which the UI shows)."""
    cap = MAX_VALUE_CHARS if limit is None else limit
    if isinstance(value, str):
        if len(value) <= cap:
            return value
        return value[:cap] + f"… (+{len(value) - cap} chars)"
    if isinstance(value, dict):
        return {k: _shrink(v, cap) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_shrink(v, cap) for v in value]
    return value


def _safe_set(span_obj, setter: str, values) -> None:
    if values is None or span_obj is None:
        return
    try:
        getattr(span_obj, setter)(_shrink(values))
    except Exception:   # noqa: BLE001 — tracing never breaks the caller
        pass


def set_inputs(span_obj, values: dict) -> None:
    _safe_set(span_obj, "set_inputs", values)


def set_outputs(span_obj, values: dict) -> None:
    _safe_set(span_obj, "set_outputs", values)


def set_attribute(span_obj, key: str, value) -> None:
    if value is None or span_obj is None:
        return
    try:
        span_obj.set_attribute(key, _shrink(value))
    except Exception:   # noqa: BLE001
        pass


def set_token_usage(span_obj, prompt_tokens, completion_tokens) -> None:
    """Token counts in MLflow's standard field — the UI sums over it per trace.
    Ollama reports prompt_eval_count / eval_count (either may be missing)."""
    usage = {}
    if isinstance(prompt_tokens, int):
        usage["input_tokens"] = prompt_tokens
    if isinstance(completion_tokens, int):
        usage["output_tokens"] = completion_tokens
    if len(usage) == 2:
        usage["total_tokens"] = prompt_tokens + completion_tokens
    if usage:
        set_attribute(span_obj, "mlflow.chat.tokenUsage", usage)


def set_tags(tags: dict) -> None:
    """Tags on the RUNNING trace — they show in the trace list and make runs
    filterable (mode, model, language). Only effective while a span of that
    trace is attached to the current context."""
    if not ENABLED or not tags:
        return
    try:
        _mlflow.update_current_trace(
            tags={k: str(v) for k, v in tags.items() if v is not None})
    except Exception as exc:   # noqa: BLE001
        _log.debug("MLflow tags not set: %s", exc)


# --- context handling across threads -----------------------------------------

def current_span():
    """The span currently attached to THIS thread's context, or None. Capture it
    in the caller before handing work to an executor — see the module docstring."""
    if not ENABLED:
        return None
    try:
        return _mlflow.get_current_active_span()
    except Exception:   # noqa: BLE001
        return None


def _context_api():
    """mlflow's (set_span_in_context, detach_span_from_context) pair, or None.

    Deliberately NOT the plain OpenTelemetry context: mlflow starts its spans
    with `context=get_current_context()` against its OWN runtime context
    (mlflow.tracing.provider), so an opentelemetry.context.attach() has no effect
    on where an mlflow span attaches — measured against 3.14.0, where the child
    silently ended up in its own trace. As of 3.14.0 the pair lives in
    mlflow.tracing.provider; the top-level mlflow.tracing path is checked first
    in case a later version promotes it.
    """
    for module in (getattr(_mlflow, "tracing", None),
                   getattr(getattr(_mlflow, "tracing", None), "provider", None)):
        setter = getattr(module, "set_span_in_context", None)
        getter = getattr(module, "detach_span_from_context", None)
        if setter is not None and getter is not None:
            return setter, getter
    return None


_CONTEXT_API = None
if ENABLED:
    try:
        import mlflow.tracing.provider  # noqa: F401 — populate the submodule
    except Exception:   # noqa: BLE001
        pass
    _CONTEXT_API = _context_api()
    if _CONTEXT_API is None:
        print("MLflow tracing: no context helper found — spans from worker "
              "threads/generator continuations become their own traces "
              "instead of children (check the mlflow version)", flush=True)


def _attach(span_obj):
    """Make `span_obj` the current span of the calling thread; returns a token
    for _detach (None when nothing was attached). Without the context helper we
    lose nesting (orphan traces), never correctness."""
    if span_obj is None or not ENABLED or _CONTEXT_API is None:
        return None
    try:
        return _CONTEXT_API[0](span_obj)
    except Exception:   # noqa: BLE001
        return None


def _detach(token) -> None:
    if token is None or _CONTEXT_API is None:
        return
    try:
        _CONTEXT_API[1](token)
    except Exception:   # noqa: BLE001
        pass


def _end(span_obj, failed: bool = False) -> None:
    if span_obj is None:
        return
    try:
        if failed:
            try:
                span_obj.set_status("ERROR")
            except Exception:   # noqa: BLE001
                pass
        span_obj.end()
    except Exception as exc:   # noqa: BLE001
        _log.debug("MLflow span end failed: %s", exc)


# --- span context managers ---------------------------------------------------

class span:
    """A phase span under the CURRENT context — the simple case: a linear call
    stack inside one thread (the analysis worker loops, the CLIs, everything a
    request handler does before it starts yielding). Hands out a no-op span when
    tracing is off, so call sites need no branch.

    NOT for code that crosses a thread (executor work, generator resumptions) —
    use child() with an explicit parent there."""

    def __init__(self, name: str, span_type: str = UNKNOWN):
        self._name, self._type, self._cm = name, span_type, None

    def __enter__(self):
        if not ENABLED:
            return _NOOP_SPAN
        try:
            self._cm = _mlflow.start_span(name=self._name, span_type=self._type)
            return self._cm.__enter__()
        except Exception as exc:   # noqa: BLE001
            _log.warning("MLflow span(%s) start failed: %s", self._name, exc)
            self._cm = None
            return _NOOP_SPAN

    def __exit__(self, exc_type, exc, tb):
        if self._cm is not None:
            try:
                self._cm.__exit__(exc_type, exc, tb)
            except Exception as e:   # noqa: BLE001
                _log.warning("MLflow span(%s) end failed: %s", self._name, e)
        return False


class child:
    """A span with an EXPLICIT parent, for work that runs in another thread than
    the one that opened the parent (executor tasks). Created without touching the
    context stack (start_span_no_context) and then attached to the WORKER's
    context, so spans opened inside the block — including langchain autolog —
    nest below it instead of starting orphan traces.

    parent=None (tracing on, but no parent captured) makes this a root span, i.e.
    its own trace: correct for a piece of work that genuinely has no caller.

    attach=False skips the context attachment — for a block that spans `yield`s
    and opens no child spans of its own. Nothing inside needs to find the span,
    and the block may well be left on a different thread than it was entered on,
    where detaching a foreign token is pointless."""

    def __init__(self, name: str, span_type: str = UNKNOWN, parent=None,
                 attach: bool = True):
        self._name, self._type, self._parent = name, span_type, parent
        self._attach = attach
        self._span = None
        self._token = None

    def __enter__(self):
        if not ENABLED:
            return _NOOP_SPAN
        try:
            self._span = _mlflow.start_span_no_context(
                name=self._name, span_type=self._type, parent_span=self._parent)
            if self._attach:
                self._token = _attach(self._span)
            return self._span
        except Exception as exc:   # noqa: BLE001
            _log.warning("MLflow child(%s) start failed: %s", self._name, exc)
            self._span = None
            return _NOOP_SPAN

    def __exit__(self, exc_type, exc, tb):
        _detach(self._token)
        _end(self._span, failed=exc is not None)
        return False


def trace(name: str, span_type: str = UNKNOWN):
    """@mlflow.trace with a no-op fallback. Only for functions that run in the
    caller's thread — a decorated function handed to an executor would produce an
    orphan root trace per call (see the module docstring)."""
    def deco(fn):
        if not ENABLED:
            return fn
        try:
            return _mlflow.trace(fn, name=name, span_type=span_type)
        except Exception as exc:   # noqa: BLE001
            _log.warning("MLflow trace(%s) decoration failed: %s", name, exc)
            return fn
    return deco


# --- generator wrapper (the SSE path) ----------------------------------------

def traced_events(name: str, span_type: str, events, inputs: dict | None = None,
                  outputs_fn=None, tags: dict | None = None):
    """Wrap an event generator (the *_events contract: phase events, terminated
    by one {"type": "result", ...}) in a root span.

    This is the piece that makes tracing work across the SSE path: the root span
    is held in a local variable — not in the context — and re-attached around
    every next() call, because Starlette resumes a sync generator on a fresh
    worker thread each time (see module docstring). Everything the generator body
    runs during that next() therefore sees the correct parent.

    outputs_fn(result_event) -> dict may fail without touching the response.
    The sub-generator is closed deterministically, so a client disconnect still
    runs its cleanup (DB connections in the tool paths)."""
    if not ENABLED:
        yield from events
        return

    root = None
    try:
        root = _mlflow.start_span_no_context(name=name, span_type=span_type)
    except Exception as exc:   # noqa: BLE001
        _log.warning("MLflow traced_events(%s) start failed: %s", name, exc)
    if root is not None:
        token = _attach(root)
        try:
            set_inputs(root, inputs)
            set_tags(tags or {})
        finally:
            _detach(token)

    it = iter(events)
    result_ev = None
    failed = False
    try:
        while True:
            token = _attach(root)
            try:
                ev = next(it)
            except StopIteration:
                break
            finally:
                _detach(token)
            if isinstance(ev, dict) and ev.get("type") == "result":
                result_ev = ev
            yield ev
    except BaseException:
        failed = True
        raise
    finally:
        close = getattr(it, "close", None)
        if close is not None:
            try:
                close()
            except Exception:   # noqa: BLE001
                pass
        if root is not None:
            if outputs_fn is not None and result_ev is not None:
                try:
                    set_outputs(root, outputs_fn(result_ev))
                except Exception:   # noqa: BLE001
                    pass
            _end(root, failed=failed)


# --- LangChain / LangGraph ---------------------------------------------------

def langchain_callbacks() -> list:
    """MLflow callback handlers for a LangGraph/LangChain run — what
    mlflow.langchain.autolog() would install, minus the monkey-patching (and
    minus its dependency on the `langchain` umbrella package, which this project
    does not install; the handler needs only langchain-core).

    Hand these to graph.stream/llm.invoke in the RunnableConfig: LangGraph
    propagates callbacks down into every nested runnable, so each ChatOllama call
    becomes a child span of whatever span is active when the run starts.
    A fresh handler per run — it carries per-run state.

    Config propagation happens through contextvars, so it does NOT reach a
    ThreadPoolExecutor worker: pass the callbacks explicitly there (subagents).
    """
    if not ENABLED:
        return []
    try:
        from mlflow.langchain.langchain_tracer import MlflowLangchainTracer
        return [MlflowLangchainTracer()]
    except Exception as exc:   # noqa: BLE001
        _log.warning("MLflow LangChain tracer unavailable (%s) — agent spans "
                     "stay at node level", exc)
        return []


# --- batch processes ---------------------------------------------------------

def flush() -> None:
    """Drain the export queue — MANDATORY before a short-lived process exits
    (the CLIs in backend.services.*, backend.data.search.__main__). The
    long-running server does not need it: its background exporter keeps running.
    """
    if not ENABLED:
        return
    try:
        _mlflow.flush_trace_async_logging()
    except Exception as exc:   # noqa: BLE001
        _log.warning("MLflow flush failed: %s", exc)
