"""Model access, as the engine sees it.

A facade over the `Chat` port with the signatures the executors have always
called: an executor asks `ollama_chat(prompt, images=..., model=..., num_ctx=...)`
and does not learn whether that went to a native Ollama, to an
OpenAI-compatible vLLM service or to a stub in a test.

Deliberately not re-exported wholesale from the host module: these few
functions are the entire model surface the pipeline has, and keeping the list
short is what makes the port small enough to implement. Every name an executor
imports from here has to exist here — `tests/test_imports_resolve.py` checks
that for the whole package, because the one that did not (`wait_service_ready`,
2026-08-20 to 2026-08-27) stopped the analysis without a visible error: the
scheduler hit the ImportError once a second and never got past the paddle
step.
"""
from __future__ import annotations

import re

from mpa_corpus import runtime
from mpa_corpus.sampling import Sampling

# The vLLM reasoning models emit their chain as <think>… inside the content.
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)


def ollama_chat(prompt: str, images: list[str] | None = None,
                model: str | None = None, num_ctx: int = 16384,
                num_predict: int = 2000, temperature: float | None = None,
                think: bool = False, timeout: int | None = None,
                base: str | None = None, sampling: Sampling | None = None,
                structured: bool = False):
    """One model call. Returns the host's result object (`ok`, `text`, `error`).

    `sampling` is the step's decoding parameters (`mpa_corpus.sampling`), built
    by an executor out of its own `ctx.params`: the sampler is a node parameter
    like `num_ctx` and `max_tokens`, and therefore part of the step
    fingerprint. Passing none leaves the choice to the host, which means a
    preset and never `argmax`.
    """
    return runtime.chat().chat(prompt, images=images, model=model,
                               num_ctx=num_ctx, num_predict=num_predict,
                               temperature=temperature, think=think,
                               timeout=timeout, base=base, sampling=sampling,
                               structured=structured)


def ollama_warmup(model: str, num_ctx: int, retries: int = 10,
                  base: str | None = None) -> bool:
    """Load the model before a batch — the first page should not be the one
    that pays the cold start."""
    return runtime.chat().warmup(model, num_ctx, retries=retries, base=base)


def strip_think(text: str) -> str:
    """Drop an inline reasoning block. Text work, not a model call, and
    therefore done here rather than behind the port: storing a chain would
    pollute the figure statements, and the crosscheck's verdict regex must not
    match a word inside the deliberation."""
    return _THINK_RE.sub("", text)


def compat_service(model: str | None) -> str | None:
    return runtime.chat().service_of(model)


def loaded_models() -> set[str]:
    return runtime.chat().loaded()


def model_cold(model: str | None = None) -> bool:
    return runtime.chat().is_cold(model)


def wait_service_ready(service: str, timeout_s: float | None = None) -> None:
    """Wake a scale-to-zero service and wait for it — `ports.Chat.wait_ready`.
    The layout executor needs this before its first request: the parser talks
    to the recognizer itself and only relays a failure, so the wake has to
    have happened before."""
    runtime.chat().wait_ready(service, timeout_s)


def bases() -> list[str]:
    """The endpoints a batch may be spread over."""
    return runtime.chat().bases()


def post_json(url: str, payload: dict, headers: dict | None = None,
              timeout: int | None = None) -> dict:
    """For the services that are not chat endpoints: the embedding API and the
    layout parser."""
    return runtime.chat().post_json(url, payload, headers or {}, timeout)
