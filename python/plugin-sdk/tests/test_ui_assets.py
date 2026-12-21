"""What a browser module may bring with it, and what it may not.

One file was enough while a plugin's surface was a list. It stopped being
enough the moment a viewer had to DECODE a format: a decoder that runs off the
main thread is a second file, and the WASM it loads is a third.

These bytes end up on the HOST's origin, which is what the two rules here are
about — an allow-list of kinds, and a path that cannot leave the directory.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mpa_plugin_sdk import Plugin, asgi_app, ui_assets

WORKER = b"self.onmessage = () => {};\n"
WASM = b"\x00asm\x01\x00\x00\x00"


@pytest.fixture()
def built(tmp_path):
    """A plugin's build output: a module, a stylesheet, and what they need."""
    out = tmp_path / "ui"
    (out / "sub").mkdir(parents=True)
    (out / "worker.js").write_bytes(WORKER)
    (out / "sub" / "decode.wasm").write_bytes(WASM)
    (out / "index.html").write_text("<h1>not yours</h1>")
    module = tmp_path / "module.js"
    module.write_text("export function register() { return {}; }")
    # A file OUTSIDE the asset directory, which is what a traversal would be
    # trying to reach.
    (tmp_path / "secret.txt").write_text("MPA_PLUGIN_SECRET=hunter2")
    return module, out


def test_a_file_in_the_directory_resolves(built):
    _module, out = built
    assert ui_assets.resolve(out, "worker.js").read_bytes() == WORKER
    assert ui_assets.resolve(out, "sub/decode.wasm").read_bytes() == WASM


def test_a_kind_that_is_not_served_is_refused_before_it_is_read(built):
    """Not because the module is untrusted — it already runs in the host's
    page — but because the mistake this catches is an accident: a build that
    swept its whole source tree into the output."""
    _module, out = built

    with pytest.raises(ui_assets.AssetError) as raised:
        ui_assets.resolve(out, "index.html")

    assert raised.value.code == "kind"


def test_a_path_that_leaves_the_directory_is_not_a_path(built):
    """Checked after resolution and not by looking for `..` in the text: a
    symlink and a Windows separator are the same request, and only the
    resolved answer tells them apart."""
    _module, out = built

    with pytest.raises(ui_assets.AssetError) as raised:
        ui_assets.resolve(out, "../secret.txt")

    assert raised.value.code == "escapes"


def test_a_sibling_directory_with_the_same_prefix_is_not_inside(tmp_path):
    """`/srv/ui-secrets` starts with `/srv/ui` as text and is a different
    directory — which is why this compares paths and not strings."""
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui-secrets").mkdir()
    (tmp_path / "ui-secrets" / "keys.json").write_text("{}")

    with pytest.raises(ui_assets.AssetError) as raised:
        ui_assets.resolve(tmp_path / "ui", "../ui-secrets/keys.json")

    assert raised.value.code == "escapes"


def test_a_directory_declared_that_does_not_exist_is_refused_at_declaration(tmp_path):
    """At start-up, not at the viewer's first decode: a manifest that promises
    files the host cannot fetch is a plugin that comes up and then fails
    halfway through drawing something."""
    module = tmp_path / "module.js"
    module.write_text("export function register() { return {}; }")
    plugin = Plugin(id="sheets", version="1")

    with pytest.raises(ValueError, match="not a directory"):
        plugin.ui(module, assets=tmp_path / "nowhere")


# --- through the plugin's own server ------------------------------------------

@pytest.fixture()
def served(built):
    module, out = built
    plugin = Plugin(id="sheets", version="1")
    plugin.ui(module, assets=out)
    return plugin, TestClient(asgi_app(plugin, host="", secret=""))


def test_the_manifest_says_there_are_assets_without_naming_them(served):
    """A flag and not a path: the host asks for a file by name under `/ui/`,
    and the name comes from the module at runtime."""
    plugin, _client = served

    ui = plugin.manifest()["presentation"]["ui"]

    assert ui["assets"] is True
    assert ui["module"] == "/ui.js"


def test_the_plugin_serves_one(served):
    _plugin, client = served

    res = client.get("/ui/worker.js")

    assert res.status_code == 200
    assert res.content == WORKER


def test_the_plugin_refuses_a_traversal_and_an_unserved_kind(served):
    _plugin, client = served

    assert client.get("/ui/index.html").status_code == 403
    assert client.get("/ui/nothing.js").status_code == 404


def test_a_plugin_without_assets_has_no_such_door(built):
    """The route is not registered at all. A plugin that declared nothing
    cannot start serving files from the host's origin by answering a path it
    was never asked about."""
    module, _out = built
    plugin = Plugin(id="sheets", version="1")
    plugin.ui(module)
    client = TestClient(asgi_app(plugin, host="", secret=""))

    assert client.get("/ui/worker.js").status_code == 404
    assert client.get("/ui.js").status_code == 200
