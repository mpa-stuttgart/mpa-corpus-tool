"""Tracing that records nothing — the default, and the fallback for a tracer
that does not know one of the names.

Same surface as the host's tracing module, so a call site is written once and
works with and without a backend."""
from __future__ import annotations

UNKNOWN = "UNKNOWN"
CHAIN = "CHAIN"
LLM = "LLM"
TOOL = "TOOL"
RETRIEVER = "RETRIEVER"
AGENT = "AGENT"


class _Span:
    """Swallows everything a span is asked to record."""

    def set_inputs(self, *_a, **_kw) -> None: ...
    def set_outputs(self, *_a, **_kw) -> None: ...
    def set_attribute(self, *_a, **_kw) -> None: ...
    def set_attributes(self, *_a, **_kw) -> None: ...


_NOOP_SPAN = _Span()


class span:
    def __init__(self, *_a, **_kw) -> None: ...

    def __enter__(self) -> _Span:
        return _NOOP_SPAN

    def __exit__(self, *_exc) -> bool:
        return False


class child(span):
    pass


def current_span():
    return None


def set_inputs(*_a, **_kw) -> None: ...
def set_outputs(*_a, **_kw) -> None: ...
def set_attribute(*_a, **_kw) -> None: ...
def set_token_usage(*_a, **_kw) -> None: ...
def set_tags(*_a, **_kw) -> None: ...
def flush() -> None: ...
