"""Tracing, forwarded to whatever the host injected — or to nothing.

The engine traces a batch, a page, a step. Whether that ends up in MLflow, in
another backend or nowhere at all is the host's business, so every name here is
resolved on the injected tracer at call time (PEP 562 module `__getattr__`).
Without a tracer the no-op below answers, and the call sites need no branch:

    with tracing.span("vlm.batch", tracing.CHAIN) as batch:
        tracing.set_inputs(batch, {"pages": len(tasks)})
"""
from __future__ import annotations

from mpa_corpus import _tracing_noop, runtime


def _active():
    if runtime.configured():
        tracer = runtime.current().tracer
        if tracer is not None:
            return tracer
    return _tracing_noop


def __getattr__(name: str):
    try:
        return getattr(_active(), name)
    except AttributeError:
        # A tracer that does not know this name is not a reason to fail a run.
        return getattr(_tracing_noop, name)
