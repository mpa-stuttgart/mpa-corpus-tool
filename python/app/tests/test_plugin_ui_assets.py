"""The two ends of the UI-asset allow-list, held against each other.

A plugin's browser module may ship files beside itself — a worker, a WASM
decoder, a font. Both ends decide which kinds those may be: the plugin refuses
to serve one (`mpa_plugin_sdk.ui_assets`), and the host refuses to pass one on
(`mpa_corpus.plugins.UI_ASSET_MEDIA`). Two lists, because a host must not
import the plugin SDK and a plugin must not import the engine.

Two lists that must agree, then, which is what this file is — the same
arrangement `SHARED_EXTERNALS` has with the host's import map, and for the same
reason: a drift here does not fail anywhere, it just means one end serves
something the other will not, and the symptom is a viewer that comes up blank
on one deployment.
"""
from __future__ import annotations

from mpa_corpus import plugins as contract
from mpa_plugin_sdk import ui_assets


def test_the_host_and_the_sdk_serve_exactly_the_same_kinds():
    assert contract.UI_ASSET_MEDIA == ui_assets.MEDIA_TYPES


def test_neither_end_serves_a_kind_that_would_be_a_second_application():
    """An `index.html` under the host's origin is not an asset, it is a page —
    and `.env` beside a font is the accident this list exists for."""
    for suffix in (".html", ".htm", ".env", ".py", ".pem", ".key"):
        assert suffix not in contract.UI_ASSET_MEDIA
        assert ui_assets.media_type(f"x{suffix}") is None


def test_the_kinds_a_viewer_that_decodes_something_actually_needs():
    """The reason the door was opened: a decoder off the main thread is a
    second file, and the WASM it loads is a third."""
    assert contract.ui_asset_media("worker.js").startswith("text/javascript")
    assert contract.ui_asset_media("openjpeg.wasm") == "application/wasm"
    assert contract.ui_asset_media("Adobe-Japan1-UCS2.bcmap") is not None


def test_a_name_without_a_suffix_is_not_a_kind():
    assert contract.ui_asset_media("LICENSE") is None
    assert contract.ui_asset_media("") is None
    assert ui_assets.media_type("LICENSE") is None
