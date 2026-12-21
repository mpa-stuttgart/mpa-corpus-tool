"""A plugin, complete, in one file — the smallest thing that is still real.

It splits a file's text into paragraphs and counts the words in each. Trivial
on purpose: what it demonstrates is the CONTRACT, not the work. It contributes
a content type (`wordcount/paragraph`), two node kinds, and it fetches its
bytes back through the host rather than being handed them.

Run it as its own service:

    MPA_HOST=http://localhost:8040 MPA_PLUGIN_SECRET=s3cret \\
        uv run uvicorn plugin:app --port 8090

and point the deployment at it:

    MPA_PLUGINS="wordcount=http://localhost:8090"
    MPA_PLUGIN_SECRETS="wordcount=s3cret"
"""
from __future__ import annotations

from pathlib import Path

from mpa_plugin_sdk import Made, Plugin, Result, asgi_app

HERE = Path(__file__).resolve().parent

plugin = Plugin(
    id="wordcount",
    # Bump this whenever what a node DOES changes. It enters the fingerprint of
    # every step built on these kinds, and the host refuses a manifest whose
    # content moved under an unchanged version — which turns forgetting into a
    # startup error instead of a silently wrong corpus.
    version="2026-08-22.1",
    name={"de": "Wortzähler", "en-US": "Word count"},
)

# A bare id: the host prefixes the namespace, so this becomes
# `wordcount/paragraph`. A plugin that could choose its own could claim
# `mpa/page` and write into the pages of every report.
plugin.content_type(
    id="paragraph",
    parent="mpa/file",                 # somebody else's type, written in full
    name={"de": "Absatz", "en-US": "Paragraph"},
    locator={"index": "int"},          # the address a viewer would navigate to
)


@plugin.node(kind="split", input_type="mpa/file", output_type="paragraph",
             group="ingest",
             params={"min_chars": {"type": "int", "default": 1,
                                   "affects_output": True}})
def split(step, item):
    """One file in, its paragraphs out."""
    text = step.fetch(item).decode("utf-8", errors="replace")
    minimum = int(step.params.get("min_chars") or 1)
    made = [
        Made(text=part.strip(), locator={"index": index},
             meta={"words": len(part.split())})
        for index, part in enumerate(text.split("\n\n"))
        if len(part.strip()) >= minimum
    ]
    return Result(outcome="out", items=made)


@plugin.node(kind="count", input_type="paragraph",
             params={"model": {"type": "model", "default": "",
                               "affects_output": False}})
def count(step, item):
    """One paragraph in, a sentence about it out.

    Reads nothing from the host: everything it needs is already in the item's
    own meta, which the split step wrote."""
    words = int((item.get("meta") or {}).get("words") or 0)
    if not words:
        return None            # nothing to say — the host leaves it pending
    return Result(text=f"{words} Wörter", locator=item.get("locator") or {},
                  detail={"words": words})


# --- what it contributes to the interface ------------------------------------
#
# The module is plain ESM with no build step (see ui.js): it imports "vue" and
# the host's page resolves that through its import map to the application's own
# Vue. A real plugin builds with vite and marks the shared libraries external;
# the output is the same thing — bare imports the browser resolves.

plugin.ui(module=HERE / "ui.js", styles=HERE / "ui.css")

plugin.file_type(
    # `media_type` and not `content_type`: what the file IS on the wire. The
    # second name means a kind of PART (`plugin.content_type` above), and the
    # collision was live in one sentence. The example kept the old spelling
    # after the rename, so it stopped importing — and every test in
    # `test_plugin_end_to_end.py` skipped rather than failed, because a plugin
    # that does not come up is normally a deployment this suite cannot make.
    media_type="text/plain",
    extensions=[".txt", ".md"],
    name={"de": "Textdatei", "en-US": "Text file"},
    # Sanitised by the host against an allowlist before it reaches a page — it
    # is inlined so it can take `currentColor`, and inlining is exactly why it
    # cannot be trusted. Shapes, a viewBox, and currentColor.
    icon='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"'
         ' fill="none" stroke="currentColor" stroke-width="2"'
         ' stroke-linecap="round" stroke-linejoin="round">'
         '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1'
         ' 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/>'
         '<path d="M14 2v5a1 1 0 0 0 1 1h5"/>'
         '<path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/></svg>',
)


app = asgi_app(plugin)
