"""Visual embeddings — page renderings and figure crops as vectors.

Client for a multimodal embedding model (target: Qwen3-VL-Embedding-8B) served
OpenAI-compatibly behind the GPU orchestrator, wired exactly like the other
vLLM services (paddleocr-vl, phi4-reasoning-vision): the model name must appear
in MPA_OPENAI_COMPAT_MODELS ("qwen3-vl-embedding-8b=<service-slug>"), the base
URL derives from the slug, wake and cold-start patience come from llm.py. Same
GDPR line as everything else — the images never leave the house.

Wire format: vLLM's chat-style embedding endpoint (`POST {base}/v1/embeddings`
with a `messages` conversation carrying image_url/text content parts — the
format of vLLM's multimodal pooling runner). One request per item; the model
embeds text and images into ONE space, so a text query can rank page images.

Vectors come back L2-normalized float32, matching backend.data.embeddings, so
the dense-retrieval code treats both vector families identically.
"""
from __future__ import annotations

import base64

import numpy as np
from mpa_corpus.spelling import spell

from backend.services.llm import _post_json_geduldig, compat_base, compat_service

#: Default model name of the visual embedding nodes — the name the vLLM service
#: serves (--served-model-name), not an Ollama tag.
VISUAL_EMBED_MODEL = "qwen3-vl-embedding-8b"


def _embed_one(model: str, content: list[dict], timeout: int | None) -> np.ndarray:
    slug = compat_service(model)
    if slug is None:
        raise RuntimeError(
            f"visual embedding model {model!r} is not configured — add it to "
            "MPA_OPENAI_COMPAT_MODELS (name=service-slug)")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "encoding_format": "float",
    }
    data = _post_json_geduldig(f"{compat_base(model)}/embeddings", payload, {},
                               service=slug)
    from backend.data.usage import record
    record.spent(model, (data.get("usage") or {}).get("prompt_tokens"), 0)
    vec = np.asarray(data["data"][0]["embedding"], dtype=np.float32)
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm else vec


def embed_images(pngs: list[bytes], model: str | None = None,
                 timeout: int | None = None) -> list[np.ndarray]:
    """One L2-normalized vector per PNG. Sequential requests — the chat-style
    embedding endpoint takes one conversation at a time."""
    model = model or VISUAL_EMBED_MODEL
    out = []
    for png in pngs:
        url = "data:image/png;base64," + base64.b64encode(png).decode()
        out.append(_embed_one(
            model, [{"type": "image_url", "image_url": {"url": url}}], timeout))
    return out


def embed_query(question: str, model: str | None = None,
                timeout: int | None = None) -> np.ndarray:
    """The text side of the shared space — what ranks the stored image vectors
    at query time."""
    model = model or VISUAL_EMBED_MODEL
    return _embed_one(model, [{"type": "text", "text": spell(question)}],
                      timeout)
