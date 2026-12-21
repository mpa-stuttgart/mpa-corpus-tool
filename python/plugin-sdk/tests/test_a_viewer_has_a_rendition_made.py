"""A viewer has a rendition made that no run has made yet (2026-10-24).

A Word 97–2003 file the browser cannot draw waited for the analysis to convert
it, and the reader said so in a sentence nobody could act on. A plugin now
declares what it makes of a whole file on request (`Plugin.rendition`), the
host asks it at `POST /rendition` when a viewer wants the form, and the answer
says which of three things happened: made (200), this file will not be made
into it (422), not made here (404) — or the helper is away (503).

What is made is not recorded, and is not made twice: it stays in the process
(`Step.derived`), where the run that reaches the file finds it.
"""
from __future__ import annotations

import pytest
from test_a_derived_form_is_made_once import ITEM, FakeHost

from mpa_plugin_sdk import Media, Plugin
from mpa_plugin_sdk import plugin as sdk
from mpa_plugin_sdk.helpers import HelperRefused, HelperUnavailable
from mpa_plugin_sdk.plugin import Step

DOC = "application/msword"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _plugin(handler) -> Plugin:
    plugin = Plugin(id="office", version="1")
    plugin.file_type(media_type=DOC, extensions=[".doc"])
    plugin.rendition(kind="docx", media_type=DOCX, of=[DOC])(handler)
    return plugin


def _served(handler, host="http://host.invalid"):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from mpa_plugin_sdk import asgi_app

    return TestClient(asgi_app(_plugin(handler), host=host, secret=""),
                      raise_server_exceptions=False)


def _ask(client, kind="docx"):
    return client.post("/rendition", json={"kind": kind, "item": ITEM})


def test_the_manifest_says_what_is_made_of_which_files():
    plugin = _plugin(lambda step, item: b"")
    assert plugin.manifest()["presentation"]["renditions"] == [
        {"kind": "docx", "media_type": DOCX, "of": [DOC]}]
    # And says nothing where nothing is made: an always-present key would
    # move every other plugin's manifest under its unchanged version.
    assert "renditions" not in Plugin(id="x", version="1").manifest()["presentation"]


def test_a_made_form_is_answered_as_its_bytes():
    answer = _ask(_served(lambda step, item: Media(data=b"PK-docx")))
    assert answer.status_code == 200
    assert answer.content == b"PK-docx"
    assert answer.headers["content-type"] == DOCX


@pytest.mark.parametrize(("failure", "status"), [
    (HelperRefused("LibreOffice could not read the document"), 422),
    (LookupError("no converter here"), 404),
    (HelperUnavailable("helper 'convert' is not reachable"), 503),
])
def test_a_failure_says_which_it_is(failure, status):
    def fail(step, item):
        raise failure

    answer = _ask(_served(fail))
    assert answer.status_code == status
    assert str(failure) in answer.json()["detail"]


def test_a_kind_nobody_makes_is_not_here():
    assert _ask(_served(lambda step, item: b""), kind="pdf").status_code == 404


def test_what_a_viewer_had_made_the_run_does_not_make_again():
    sdk._derived_clear()
    fake = FakeHost()
    try:
        made: list[bytes] = []

        def convert(data: bytes) -> bytes:
            made.append(data)
            return b"converted"

        plugin = _plugin(lambda step, item: Media(
            data=step.derived(item, "docx", convert).data))
        got = plugin.make_rendition({"kind": "docx", "item": ITEM}, host=fake.url)
        assert got.data == b"converted" and got.media_type == DOCX
        # Not recorded: a rendition is the step's that says it makes it.
        assert fake.puts == []
        # The dividing step of the same generation finds it in the process.
        step = Step(kind="sections", step_key="k", params={}, input_type="mpa/file",
                    output_type="office/section", host=fake.url, renditions=("docx",))
        later = step.derived(ITEM, "docx", convert)
        assert later.data == b"converted" and not later.made
        assert made == [b"the original bytes"]
        assert fake.puts == ["docx"]
    finally:
        fake.server.shutdown()
        sdk._derived_clear()
