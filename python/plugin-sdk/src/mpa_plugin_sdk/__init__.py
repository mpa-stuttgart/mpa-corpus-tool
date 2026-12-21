"""Write a plugin for the corpus pipeline.

A plugin is a service that answers two things: what it contributes (`GET /`,
the manifest) and how to do a slice of work (`POST /run`). Everything else —
addresses, credentials, scheduling, retries, what a fingerprint is — belongs to
the host. This package is what keeps a plugin author from having to know any of
it.

    from mpa_plugin_sdk import Plugin, asgi_app

    plugin = Plugin(id="wordcount", version="2026-08-21.1",
                    name={"de": "Wortzähler", "en-US": "Word count"})

    plugin.content_type(id="chunk", parent="mpa/file",
                        locator={"index": "int"})

    @plugin.node(kind="split", input_type="mpa/file", output_type="chunk")
    def split(step, item):
        text = step.fetch_text(item)
        return [Made(text=part, locator={"index": i})
                for i, part in enumerate(text.split("\\n\\n"))]

    app = asgi_app(plugin)

**The version is not decoration.** It enters the fingerprint of every step
built on this plugin's kinds. Change what a node DOES — a prompt, a default, a
threshold, the code behind it — and bump the version, or the host will keep
reading the old results as if the new code had made them. The host refuses a
manifest whose content changed under an unchanged version, which turns that
mistake into a startup error instead of a silently wrong corpus.

**Several plugins, one service.** `asgi_app` takes any number of plugins and
mounts each under its own path, which is what lets a third party ship five
plugins in one deployment. Our own plugins each ship as their own service —
that is a deployment choice, not a limitation of this SDK.
"""
from __future__ import annotations

from mpa_plugin_sdk.cpu import charge_cpu
from mpa_plugin_sdk.plugin import (UI_SDK, Answer, Capability, Derived,
                                   HostUnreachable, Made, Media, Plugin,
                                   Rendition, Result, Step)
from mpa_plugin_sdk.server import asgi_app, dispatch
from mpa_plugin_sdk.store import DirectoryStore, Store
from mpa_plugin_sdk.tokens import charge_tokens

__all__ = ["Answer", "Capability", "Derived", "DirectoryStore", "HostUnreachable",
           "Made", "Media", "Plugin", "Rendition", "Result", "Step",
           "Store", "UI_SDK", "asgi_app", "charge_cpu", "charge_tokens",
           "dispatch"]

#: The contract version this SDK speaks. A host on a different MAJOR will
#: refuse the plugin, with a reason — that is what a major is for.
CONTRACT = "1.0"
