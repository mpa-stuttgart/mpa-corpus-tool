"""A viewer has a Word 97–2003 file converted that no run has read yet
(2026-10-24).

The office reader draws most `.doc` files itself (the browser library's legacy
reader). What that reader refuses, before the analysis has converted the file,
it asks the content door for with `?rendition=docx&make=1`: the host asks the
plugin that claims the file and says it makes that form of it
(`presentation.renditions`). Until then the reader said the file "has not been
converted yet" and offered nothing to do about it.

Nothing is recorded — a rendition is the step's that says it makes it — and a
plugin that cannot make it here leaves the door as it was: the file, with
`X-Content-Rendition: original`.
"""
from __future__ import annotations

from tests.support_groups import in_first_group

import pytest
from fastapi.testclient import TestClient

from mpa_corpus import plugins, renditions, runtime, tree

DOC = "application/msword"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
WORD97 = b"\xd0\xcf\x11\xe0 a Word 97 file"
CONVERTED = b"PK the conversion"

MANIFEST = {
    "id": "office", "contract": "1.0", "version": "1",
    "presentation": {
        "content_types": [{"id": "section", "parent": "mpa/file"}],
        "file_types": [{"content_type": DOC, "extensions": [".doc"],
                        "subdivides": "section"}],
        "renditions": [{"kind": "docx", "media_type": DOCX, "of": [DOC]}],
    },
    "analysis": {"nodes": [
        {"kind": "sections", "input_type": "mpa/file", "output_type": "section",
         "outputs": ["out", "error"], "renditions": ["docx"]}]},
}


class Plugin:
    """The office plugin's `/rendition`, as the host's transport reaches it."""

    def __init__(self, failure=None) -> None:
        self.failure = failure
        self.asked: list[tuple[str, str, dict]] = []

    def invoke_bytes(self, plugin_id, path, payload, timeout=None):
        self.asked.append((plugin_id, path, payload))
        if self.failure is not None:
            raise self.failure
        return DOCX, CONVERTED


@pytest.fixture()
def doc(db):                                                     # noqa: F811
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    in_first_group(conn, project_id)
    file_id = tree.add_file(conn, project_id, "bericht.doc", DOC,
                            tree.BUILTIN_STORAGE, "p1/bericht.doc",
                            filename="bericht.doc")
    conn.commit()
    runtime.get_blobs().put("p1/bericht.doc", WORD97)
    plugins.enable(plugins.parse(MANIFEST))
    yield conn, file_id
    plugins.reset()


@pytest.fixture()
def client(db):                                                  # noqa: F811
    from backend.api import app

    with TestClient(app) as c:
        res = c.post("/api/auth/register",
                     json={"username": "admin", "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        yield c


@pytest.fixture()
def plugin(monkeypatch):
    from backend.services.corpus import plugins as plugin_host

    fake = Plugin()
    monkeypatch.setattr(plugin_host, "_transport", fake)
    return fake


def _get(client, file_id, **query):
    params = "&".join(f"{k}={v}" for k, v in {"rendition": "docx", **query}.items())
    return client.get(f"/api/content/{file_id}?{params}")


def test_the_reader_has_it_made_and_is_told_it_is_the_conversion(client, doc, plugin):
    conn, file_id = doc
    res = _get(client, file_id, make=1)
    assert res.status_code == 200, res.text
    assert res.content == CONVERTED
    assert res.headers["X-Content-Rendition"] == "docx"
    assert res.headers["content-type"] == DOCX
    # The plugin that claims the file, asked by the address its steps get, so
    # what it makes is what its dividing step finds in its memory.
    [(who, path, payload)] = plugin.asked
    assert (who, path, payload["kind"]) == ("office", "/rendition", "docx")
    assert payload["item"]["content_url"] == f"/api/content/{file_id}?version=1"
    # Nothing recorded: that is the dividing step's, in its run.
    assert renditions.live(conn, file_id, "docx") is None


def test_without_make_nothing_is_asked(client, doc, plugin):
    _conn, file_id = doc
    res = _get(client, file_id)
    assert res.content == WORD97
    assert res.headers["X-Content-Rendition"] == "original"
    assert plugin.asked == []


def test_a_rendition_a_run_made_is_served_and_nothing_is_asked(client, doc, plugin):
    conn, file_id = doc
    runtime.get_blobs().put("_rendition/office/docx/1.1", b"PK from the run")
    renditions.put(conn, file_id=file_id, file_version=1, kind="docx",
                   step_key="aaaa", media_type=DOCX,
                   blob_ref="_rendition/office/docx/1.1", live=True)
    conn.commit()
    res = _get(client, file_id, make=1)
    assert res.content == b"PK from the run"
    assert plugin.asked == []


def test_a_file_the_converter_refuses_is_a_422(client, doc, monkeypatch):
    from backend.services.corpus import plugins as plugin_host

    monkeypatch.setattr(plugin_host, "_transport", Plugin(
        plugin_host.PluginRefused(422, "422 LibreOffice could not read it")))
    _conn, file_id = doc
    assert _get(client, file_id, make=1).status_code == 422


def test_not_made_here_is_the_file_and_says_so(client, doc, monkeypatch):
    """A deployment without a converter: the plugin says 404, and the reader
    gets what it would have got without asking."""
    from backend.services.corpus import plugins as plugin_host

    monkeypatch.setattr(plugin_host, "_transport", Plugin(
        plugin_host.PluginRefused(404, "404 no converter here")))
    _conn, file_id = doc
    res = _get(client, file_id, make=1)
    assert res.status_code == 200 and res.content == WORD97
    assert res.headers["X-Content-Rendition"] == "original"


def test_a_plugin_away_is_a_503(client, doc, monkeypatch):
    from backend.services.corpus import plugins as plugin_host

    monkeypatch.setattr(plugin_host, "_transport", Plugin(
        plugin_host.PluginRefused(503, "503 helper 'convert' is not reachable")))
    _conn, file_id = doc
    assert _get(client, file_id, make=1).status_code == 503


def test_only_a_claimed_file_type_may_be_made():
    """The host asks the claimant of a file and nobody else, so a manifest
    saying it makes a form of another plugin's files is a manifest that is
    wrong."""
    wrong = {**MANIFEST, "presentation": {
        **MANIFEST["presentation"],
        "renditions": [{"kind": "docx", "media_type": DOCX,
                        "of": ["application/pdf"]}]}}
    with pytest.raises(plugins.ManifestError, match="files it claims"):
        plugins.parse(wrong)


def test_a_doc_sent_without_its_type_is_still_found_by_its_name():
    plugins.enable(plugins.parse(MANIFEST))
    try:
        assert plugins.maker_of("docx", "application/octet-stream", ".doc")[0] == "office"
        assert plugins.maker_of("pdf", DOC, ".doc") is None
        assert plugins.maker_of("docx", "application/pdf", ".pdf") is None
    finally:
        plugins.reset()
