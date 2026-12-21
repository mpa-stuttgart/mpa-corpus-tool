"""The model ports of the corpus engine, wired to this tool's model access.

Both adapters are thin by design: everything about WHAT is sent (prompts,
context windows, input formatting) belongs to the engine and its node
parameters, everything about HOW it travels — the orchestrator proxy, the
native Ollama route versus the OpenAI-compatible one, the cold-start patience —
belongs here.
"""
from __future__ import annotations

import os
import urllib.error
from contextlib import contextmanager

from mpa_corpus.ports import EmbedRefused

from backend.services import llm, visual_embed

#: The answers that mean the service read the request and will not embed it,
#: as opposed to being away (5xx, no answer). Only these may be narrowed down
#: to a text (`mpa_corpus.embed.embed_each`); an outage never is.
REFUSALS = (400, 413, 422)

# Several chat endpoints (comma-separated) spread a batch over several GPUs —
# e.g. the main instance plus a temporary batch instance. Default: the main one.
OLLAMA_BASES = [b.strip() for b in os.environ.get(
    "MPA_OLLAMA_BASES", llm.OLLAMA_BASE).split(",") if b.strip()]


def step_class() -> str:
    """The class a pipeline step's call travels in: "demand" while somebody
    waits on it (`mpa_corpus.demand.serving`), "batch" otherwise."""
    from mpa_corpus import demand

    return "demand" if demand.serving() else "batch"


class OllamaChat:
    """`mpa_corpus.ports.Chat` over backend.services.llm."""

    def chat(self, prompt, images=None, model=None, num_ctx=16384,
             num_predict=2000, temperature=None, think=False, timeout=None,
             base=None, sampling=None, structured=False):
        # Awake BEFORE the call, not patiently DURING it — the same rule the
        # plugin model door follows, at the same door, for the same reason.
        #
        # Only the OpenAI-compatible route retries the orchestrator's 502/503
        # (`_post_json_geduldig`). The native Ollama route — which is what a
        # default model takes — posts once through the plain helper, so on a
        # deployment that scales to zero the first call of a slice used to time
        # out while the pod was still starting, the step reported an error
        # against its ITEM, and the next slice did the same thing again. That
        # reads as a model that cannot answer and is a deployment that is not
        # awake yet, which is the confusion `readiness` and `requires` exist to
        # end. A plugin has been covered since 2026-08-25; a built-in step is
        # covered here, because this is the one place every one of them passes.
        #
        # Idempotent within `llm.AWAKE_TTL_S`, so a slice of forty pages pays
        # for one wake, and a refusal is not remembered as awake.
        llm.ensure_awake(model)
        # `model` unset means "whatever llm.py defaults to" — passing None
        # through would override that default with nothing.
        extra = {"model": model} if model else {}
        # Every call through this port is a pipeline step's: batch, or a
        # demand's when somebody is waiting on it (`step_class`). Set HERE
        # rather than where a slice is dispatched, because a slice runs on the
        # scheduler's own threads and a class set further up would not reach
        # them.
        with llm.request_class(step_class()):
            return llm.ollama_chat(prompt, images=images, num_ctx=num_ctx,
                                   num_predict=num_predict,
                                   temperature=temperature, think=think,
                                   timeout=timeout, base=base,
                                   sampling=sampling, structured=structured,
                                   **extra)

    def warmup(self, model, num_ctx, retries=10, base=None):
        return llm.ollama_warmup(model, num_ctx, retries=retries, base=base)

    def service_of(self, model):
        return llm.compat_service(model)

    def loaded(self):
        return llm.loaded_models()

    def is_cold(self, model=None):
        return llm.model_cold(model)

    def wait_ready(self, service, timeout_s=None):
        llm.wait_service_ready(service, timeout_s)

    def bases(self):
        """The endpoints a batch may spread over. One entry is the normal case;
        several mean several GPUs (main instance plus a batch instance)."""
        return OLLAMA_BASES

    def post_json(self, url, payload, headers=None, timeout=None):
        return llm._post_json(url, payload, headers or {}, timeout=timeout)


@contextmanager
def _refusals():
    """A refusal of the embedding service as the port's `EmbedRefused`, with
    the service's own sentence (`llm._post_json` puts it into the error)."""
    try:
        yield
    except urllib.error.HTTPError as exc:
        if exc.code in REFUSALS:
            raise EmbedRefused(str(exc)) from exc
        raise


def _count_embedding(model: str, prompt_tokens) -> None:
    """An embedding call's tokens (`backend.data.usage`): a slice's when a
    pipeline step embeds, a search's when a question is embedded."""
    from mpa_corpus.embed import current_role

    from backend.data.usage import record
    scope = record.searching() if current_role() == "query" else None
    record.spent(model, prompt_tokens, 0, scope=scope)


class Embedder:
    """`mpa_corpus.ports.Embed`: the OpenAI-compatible `/v1/embeddings` of a
    vLLM service when the model is one of the orchestrator's compat models
    (`MPA_OPENAI_COMPAT_MODELS`, e.g. qwen3-embedding:8b-fp16=rag-text-embed),
    the native Ollama /api/embed otherwise; the vLLM service for images.

    The texts arrive already formatted — the engine owns that rule
    (mpa_corpus.embed.format_for_model), because the query side has to use the
    same one."""

    def embed_texts(self, texts, model, num_ctx=None, timeout=None):
        slug = llm.compat_service(model)
        if slug:
            return self._embed_compat(texts, model, slug, num_ctx, timeout)
        payload = {
            "model": model,
            "input": texts,
            "options": {"num_ctx": int(num_ctx or 8192)},
            "keep_alive": llm.OLLAMA_KEEP_ALIVE,
            "truncate": True,
        }
        # Same as the chat port beside it: the embedding service is a service
        # too, and a batch of texts against a sleeping pod failed once per
        # batch rather than waiting once.
        llm.ensure_awake(model)
        with _refusals():
            data = llm._post_json(llm.ollama_url("/api/embed"), payload, {},
                                 timeout=timeout)
        _count_embedding(model, data.get("prompt_eval_count"))
        return data["embeddings"]

    @staticmethod
    def _embed_compat(texts, model, slug, num_ctx, timeout):
        """One `/v1/embeddings` call to the service that serves `model`.

        The service is shared (2026-10-13: this tool and a second RAG service embed with the
        same Qwen3-Embedding-8B behind rag-text-embed), so the call says what
        it is: a person's question travels in the caller's class and a
        pipeline's batch as `batch`, in the priority header the engine reads
        (`--scheduling-policy priority`) and through the batch lane that
        bounds this instance's background share. Vectors come back by `index`,
        not by arrival; a response with a gap is refused rather than paired
        with the wrong text."""
        from mpa_corpus.embed import current_role
        klass = llm.current_request_class() if current_role() == "query" else step_class()
        payload = {"model": model, "input": list(texts), "encoding_format": "float",
                   # vLLM cuts a too-long input itself instead of refusing the
                   # whole batch; the node's window is the bound, as on Ollama.
                   "truncate_prompt_tokens": int(num_ctx or 8192)}
        llm.ensure_awake(model)
        with llm.request_class(klass), llm.batch_lane(slug, klass), _refusals():
            data = llm._post_json_geduldig(f"{llm.compat_base(model)}/embeddings", payload,
                                           llm.priority_headers(model, klass),
                                           timeout=timeout, service=slug)
        _count_embedding(model, (data.get("usage") or {}).get("prompt_tokens"))
        entries = sorted(data.get("data") or [], key=lambda e: int(e["index"]))
        if [int(e["index"]) for e in entries] != list(range(len(texts))):
            raise ValueError("embedding response has missing or duplicate indices")
        return [e["embedding"] for e in entries]

    def embed_images(self, pngs, model=None, timeout=None):
        # A picture is only ever embedded by a pipeline step: batch or demand,
        # like the chat port's calls, and for the same reason (the slice runs
        # on the scheduler's threads, which see no class set further up).
        with llm.request_class(step_class()):
            return visual_embed.embed_images(pngs, model=model, timeout=timeout)
