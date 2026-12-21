"""The plugin, as the service it is deployed as.

    uv run uvicorn mpa_pdf_plugin.service:app --port 8091

This module is one line, and that is the point: how a plugin is SERVED is not
part of what a plugin IS. The host reaches this one exactly as it reaches a
third party's — `MPA_PLUGINS="pdf=http://pdf-plugin:8091"`, a secret in a
header, and no knowledge on either side of who wrote the other.

`MPA_HOST` and `MPA_PLUGIN_SECRET` are the plugin's half of that: bytes never
travel in a request, so the plugin fetches content back through the host with
its own credential, and the host decides what that URL is allowed to mean.
Without `MPA_HOST` a handler that needs bytes says so instead of guessing at a
URL.
"""
from __future__ import annotations

import os

from mpa_plugin_sdk import asgi_app

from mpa_pdf_plugin import plugin

app = asgi_app(plugin,
               host=os.environ.get("MPA_HOST", ""),
               secret=os.environ.get("MPA_PLUGIN_SECRET", ""))
