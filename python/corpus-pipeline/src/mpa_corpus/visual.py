"""Visual embeddings — page renderings and figure crops as vectors.

The model behind this embeds text and images into ONE space, which is what lets
a typed question rank page images. Making the request is the host's business
(the endpoint, its wake-up patience, the wire format of its embedding API), so
this module is only the name of the default model and the way to the `Embed`
port.

Vectors come back L2-normalized float32, like the text vectors, so the dense
retrieval treats both families identically.
"""
from __future__ import annotations

from mpa_corpus import runtime

#: Default model of the visual embedding nodes — the name the serving side
#: knows it under, not an Ollama tag.
VISUAL_EMBED_MODEL = "qwen3-vl-embedding-8b"


def embed_images(pngs: list[bytes], model: str | None = None,
                 timeout: int | None = None):
    """One L2-normalized vector per PNG."""
    return runtime.embedder().embed_images(
        pngs, model=model or VISUAL_EMBED_MODEL, timeout=timeout)
