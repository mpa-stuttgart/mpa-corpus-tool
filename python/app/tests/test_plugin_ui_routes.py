"""Serving somebody else's browser module from this host's origin.

The module travels through the host on purpose: one origin, so a third party's
code is exactly as (un)privileged as a first-party one; one credential, which
never reaches the browser; one cache, so a restarting plugin does not take its
viewer with it. Each of those is a test here.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mpa_corpus import plugins as contract

MODULE = b'export function register(host) { return { viewers: [] }; }\n'
STYLES = b'.sheets-viewer { color: var(--foreground); }\n'
WORKER = b'self.onmessage = () => {};\n'
WASM = b'\x00asm\x01\x00\x00\x00'


class _NotThere(OSError):
    """What `urllib` raises for a 404: an OSError carrying the status."""
    code = 404

ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        '<rect x="3" y="3" width="18" height="18" stroke="currentColor"/>'
        '<script>steal()</script></svg>')

MANIFEST = {
    "id": "sheets",
    "contract": "1.0",
    "version": "2026-08-21.1",
    "name": {"de": "Tabellen", "en-US": "Spreadsheets"},
    "presentation": {
        "content_types": [{"id": "sheet", "parent": "mpa/file",
                           "locator": {"sheet": "str"},
                           "label": {"de": "Blatt {sheet}"}}],
        "file_types": [{"content_type": "application/vnd.ms-excel",
                        "extensions": [".xls", ".xlsx"], "icon": ICON}],
        "ui": {"module": "/dist/ui.js", "styles": "/dist/ui.css",
               "assets": True, "ui_sdk": "3"},
    },
}


class FakeTransport:
    def __init__(self):
        self.down = False
        self.fetched: list[tuple[str, str]] = []
        self.files = {"/dist/ui.js": MODULE, "/dist/ui.css": STYLES,
                      "/ui/worker.js": WORKER, "/ui/decode.wasm": WASM}

    def manifest(self, plugin_id):
        if self.down:
            raise OSError("connection refused")
        return MANIFEST

    def available(self, plugin_id):
        return not self.down

    def invoke(self, plugin_id, path, payload, timeout=None, on_progress=None):
        return {}

    def get_bytes(self, plugin_id, path, chunk=1 << 20):
        if self.down:
            raise OSError("connection refused")
        self.fetched.append((plugin_id, path))
        if path not in self.files:
            raise _NotThere(path)
        yield self.files[path]


@pytest.fixture()
def client(db, monkeypatch, sign_in):                                     # noqa: F811
    from backend.api import app
    from backend.api.routes import plugins as route
    from backend.services.corpus import plugins as host_plugins

    monkeypatch.setenv("MPA_PLUGINS", "sheets=http://sheets:8080")
    monkeypatch.setenv("MPA_PLUGIN_SECRETS", "sheets=s3cret")
    # From an empty registry: this file is about the inventory a host with
    # EXACTLY the configured plugins reports, and the suite enables a stand-in
    # PDF plugin for everything else.
    contract.reset()
    fake = FakeTransport()
    host_plugins.set_transport(fake)
    route.drop_cache()
    conn = db.connect()
    assert host_plugins.load(conn) == {"sheets": "enabled"}
    conn.close()
    with TestClient(app) as c:
        sign_in(c)
        yield c, fake
    route.drop_cache()
    host_plugins.set_transport(None)
    contract.reset()


def test_the_inventory_names_the_module_on_this_host_not_on_the_plugin(client):
    """Nothing in the frontend has to know that a plugin has an address."""
    c, _ = client
    body = c.get("/api/plugins").json()

    assert body["ui_sdk"] == contract.UI_SDK
    [entry] = body["plugins"]
    assert entry["id"] == "sheets"
    assert entry["ui"]["module"] == "/api/plugins/sheets/ui.js"
    assert entry["ui"]["styles"] == "/api/plugins/sheets/ui.css"
    assert entry["ui"]["ui_sdk"] == "3"
    # Namespaced by the host, and carrying the template a citation into one of
    # these reads under — a plugin whose module never loads still has citations
    # that say where they point.
    assert entry["content_types"] == [{"id": "sheets/sheet",
                                       "label": {"de": "Blatt {sheet}"}}]


def test_the_icon_in_the_inventory_is_already_safe_to_inline(client):
    """Sanitised once, when the manifest was believed — not on the way out,
    where one route would eventually forget."""
    c, _ = client
    [entry] = c.get("/api/plugins").json()["plugins"]

    [file_type] = entry["file_types"]
    assert file_type["extensions"] == [".xls", ".xlsx"]
    assert "<rect" in file_type["icon"]
    assert "script" not in file_type["icon"] and "steal" not in file_type["icon"]


def test_the_module_is_served_as_javascript_from_this_origin(client):
    c, fake = client
    res = c.get("/api/plugins/sheets/ui.js")

    assert res.status_code == 200
    assert res.content == MODULE
    # Fixed by the route, not taken from the plugin's response: a module served
    # as text/html would not execute, and letting the plugin choose is letting
    # it decide how the host's page treats its bytes.
    assert res.headers["content-type"].startswith("text/javascript")
    assert fake.fetched == [("sheets", "/dist/ui.js")]


def test_the_stylesheet_comes_through_the_same_door(client):
    c, _ = client
    res = c.get("/api/plugins/sheets/ui.css")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/css")
    assert res.content == STYLES


def test_a_second_request_is_answered_from_the_host_and_not_the_plugin(client):
    c, fake = client
    c.get("/api/plugins/sheets/ui.js")
    c.get("/api/plugins/sheets/ui.js")

    assert fake.fetched == [("sheets", "/dist/ui.js")]


def test_a_plugin_that_is_down_still_has_a_viewer(client):
    """The point of caching it here. A plugin restarting must not blank the
    part of the interface that reads what it already produced."""
    c, fake = client
    first = c.get("/api/plugins/sheets/ui.js")
    fake.down = True

    again = c.get("/api/plugins/sheets/ui.js")

    assert again.status_code == 200 and again.content == first.content


def test_a_plugin_that_was_never_fetched_and_is_down_says_so(client):
    """503 rather than 404: the module exists and this host cannot reach it.
    The loader can then name the plugin whose interface is missing, which is
    the difference between a degraded page and a confusing one."""
    c, fake = client
    fake.down = True

    res = c.get("/api/plugins/sheets/ui.js")

    assert res.status_code == 503
    assert "sheets" in res.json()["detail"]


def test_the_etag_is_the_manifest_digest_so_a_rebuild_invalidates(client):
    c, _ = client
    res = c.get("/api/plugins/sheets/ui.js")
    tag = res.headers["etag"]

    assert tag.strip('"') == contract.digest(MANIFEST)
    again = c.get("/api/plugins/sheets/ui.js", headers={"If-None-Match": tag})
    assert again.status_code == 304


def test_a_plugin_with_no_interface_is_not_one_to_load(client):
    c, _ = client
    assert c.get("/api/plugins/nosuch/ui.js").status_code == 404
    assert c.get("/api/plugins/sheets/ui.css").status_code == 200


# --- what the module brings with it -------------------------------------------

def test_an_asset_is_served_next_to_the_module(client):
    """`…/ui.js` and `…/ui/worker.js`, so a bundle that addresses its own
    worker relative to `import.meta.url` resolves without being told where it
    is mounted or under which id this deployment registered it."""
    c, fake = client

    res = c.get("/api/plugins/sheets/ui/worker.js")

    assert res.status_code == 200, res.text
    assert res.content == WORKER
    assert res.headers["content-type"].startswith("text/javascript")
    assert fake.fetched == [("sheets", "/ui/worker.js")]


def test_the_kind_of_an_asset_is_the_hosts_decision(client):
    """Fixed by the route like the module's, and for the same reason: these
    bytes are served from the host's origin, and letting a plugin name their
    type is letting it decide how the host's page treats them."""
    c, _ = client

    res = c.get("/api/plugins/sheets/ui/decode.wasm")

    assert res.status_code == 200
    assert res.headers["content-type"] == "application/wasm"
    assert res.content == WASM


def test_a_kind_the_host_does_not_serve_never_reaches_the_plugin(client):
    """An allow-list, and the refusal happens HERE — a build that swept its
    whole source tree into the output must not be able to publish an
    `index.html` at this host's address."""
    c, fake = client

    assert c.get("/api/plugins/sheets/ui/index.html").status_code == 404
    assert c.get("/api/plugins/sheets/ui/.env").status_code == 404
    assert fake.fetched == []


def test_an_asset_the_plugin_does_not_have_is_a_404_not_a_503(client):
    """Two different mornings: "this build is missing a file" and "this plugin
    is down"."""
    c, _ = client

    assert c.get("/api/plugins/sheets/ui/missing.js").status_code == 404


def test_an_asset_is_cached_against_the_manifest_digest_like_the_module(client):
    c, fake = client
    first = c.get("/api/plugins/sheets/ui/worker.js")
    c.get("/api/plugins/sheets/ui/worker.js")

    assert fake.fetched == [("sheets", "/ui/worker.js")]
    again = c.get("/api/plugins/sheets/ui/worker.js",
                  headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304


def test_a_plugin_that_declared_no_assets_serves_none(client, monkeypatch):
    """The flag is what the host believes. Without it the door is not open at
    all — a plugin cannot start serving files from the host's origin by
    answering a path it was never asked about."""
    from backend.api.routes import plugins as route
    from backend.services.corpus import plugins as host_plugins

    c, _ = client
    manifest = host_plugins.contract.enabled()["sheets"]
    monkeypatch.setitem(manifest.ui, "assets", False)
    route.drop_cache()

    assert c.get("/api/plugins/sheets/ui/worker.js").status_code == 404
