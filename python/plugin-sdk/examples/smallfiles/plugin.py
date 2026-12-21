"""A storage plugin: keeps what is small, refers to the rest.

The second provider that proves the axis. It takes any file under a
configurable size into its own directory, and declines everything else — so a
deployment that runs this plugin ALONGSIDE the platform's built-in store gets
exactly the arrangement the plan is about: small files in the platform, large
ones somewhere they were already, and `.exe` nowhere at all.

The whole policy is four lines of manifest. The host reads it and routes new
files without a round trip, which is what lets a placement be explained from a
compose file rather than reconstructed from logs.

    MAX_BYTES=52428800 STORE_DIR=/var/lib/smallfiles \\
        MPA_PLUGIN_SECRET=… uv run uvicorn plugin:app --port 8091

    MPA_PLUGINS="…,smallfiles=http://smallfiles:8091"
    MPA_PLUGIN_SECRETS="…,smallfiles=…"
"""
from __future__ import annotations

import os

from mpa_plugin_sdk import DirectoryStore, Plugin, asgi_app

MAX_BYTES = int(os.environ.get("MAX_BYTES", str(50 * 1024 * 1024)))
STORE_DIR = os.environ.get("STORE_DIR", "/tmp/smallfiles")

plugin = Plugin(
    id="smallfiles",
    version="2026-08-21.1",
    name={"de": "Kleine Dateien", "en-US": "Small files"},
)

plugin.storage(
    store=DirectoryStore(STORE_DIR),
    accepts=[
        # Anything, as long as it is small. Priority 5 puts it above the
        # platform's own store (which sits at 0 and takes everything), so this
        # plugin wins for the files it wants and the platform keeps the rest.
        {"max_size": MAX_BYTES, "priority": 5},
        # …except an executable, which never lives in the platform. Expressed
        # as its own absence: no rule matches it, so nothing here accepts it.
    ],
)

app = asgi_app(plugin)
