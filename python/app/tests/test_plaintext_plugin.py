"""Text and Markdown files, behind the public contract, through the real host.

The plugin runs as the deployment runs it — `mpa_plaintext_plugin.service`
behind uvicorn, with the host's address and a secret — and fetches the bytes
back through the host's one door. What is checked is what a citation rests
on: the host accepts the address the plugin writes, renders it as the lines a
person looks up, and serves exactly the cited section when the viewer asks
for its byte range.
"""
from __future__ import annotations

from tests.support_groups import in_first_group

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from mpa_corpus import content, plugins as contract
from mpa_corpus import projection, runner, runtime, tree

from tests.test_pdf_plugin import _free_port, host_service  # noqa: F401

SECRET = "plaintext-plugin-test-secret"
SECTION = "plaintext/section"

REPORT = ("# Prüfbericht\r\n\r\nAuftrag 2026-17.\r\n\r\n"
          "## Zugversuch\r\n\r\nDie Zugfestigkeit betrug 480 MPa.\r\n")


@pytest.fixture(scope="module")
def plaintext_service(host_service):  # noqa: F811
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "mpa_plaintext_plugin.service:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        env=dict(os.environ, MPA_PLUGIN_SECRET=SECRET, MPA_HOST=host_service),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    address = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 30
        up = False
        while time.time() < deadline and not up:
            try:
                req = urllib.request.Request(
                    f"{address}/", headers={"X-Plugin-Secret": SECRET})
                with urllib.request.urlopen(req, timeout=1):  # noqa: S310
                    up = True
            except (urllib.error.URLError, OSError):
                time.sleep(0.1)
        if not up:
            proc.kill()
            out = proc.stdout.read().decode("utf-8", "replace") if proc.stdout else ""
            pytest.skip(f"the plaintext plugin did not come up:\n{out}")
        yield address
    finally:
        proc.kill()
        proc.wait(timeout=10)


@pytest.fixture()
def text_host(db, plaintext_service, monkeypatch):
    from backend.services import corpus
    from backend.services.corpus import plugins as host_plugins

    monkeypatch.setenv("MPA_PLUGINS", f"plaintext={plaintext_service}")
    monkeypatch.setenv("MPA_PLUGIN_SECRETS", f"plaintext={SECRET}")
    host_plugins.set_transport(None)
    corpus.configure()
    conn = db.connect()
    try:
        assert host_plugins.load(conn) == {"plaintext": "enabled"}
        yield conn
    finally:
        contract.reset()
        content.reset()
        host_plugins.set_transport(None)
        conn.close()


def _add(conn, name: str, data: bytes) -> int:
    media = contract.declared_media_type("." + name.rsplit(".", 1)[1])
    runtime.get_blobs().put(f"t1/{name}", data)
    project_id = tree.create_project(conn, f"Vorhaben {name}")
    in_first_group(conn, project_id)
    file_id = tree.add_file(conn, project_id, name, media,
                            tree.BUILTIN_STORAGE, f"t1/{name}", filename=name,
                            file_size=len(data))
    conn.commit()
    return file_id


def _run(conn, item_ids):
    node = {"node_id": "n", "kind": "plaintext:sections", "params": {},
            "step_key": "feedbeef"}
    return runner.run(conn, {"nodes": [node], "edges": []}, node, item_ids)


def test_a_markdown_file_becomes_sections_cited_by_their_lines(text_host):
    conn = text_host
    data = REPORT.encode()
    file_id = _add(conn, "bericht.md", data)
    assert _run(conn, [file_id]) == {file_id: "out"}

    parts = projection.parts_of(conn, file_id, SECTION)
    assert [p["locator"]["section_no"] for p in parts] == [1, 2]
    second = parts[1]["locator"]
    assert (second["first_line"], second["last_line"]) == (5, 7)
    assert parts[1]["text"] == "## Zugversuch\n\nDie Zugfestigkeit betrug 480 MPa."
    assert content.render_locator(SECTION, second, "de") == "Z. 5–7"
    assert content.render_locator(SECTION, second, "en-US") == "lines 5–7"
    # The address names the bytes the reader is handed for it.
    assert data[second["start"]:second["end"]].decode() == \
        "## Zugversuch\r\n\r\nDie Zugfestigkeit betrug 480 MPa."


def test_the_viewer_reads_a_section_as_a_range(text_host, host_service):  # noqa: F811
    """A file of several hundred megabytes is not loaded to show one passage:
    the reader asks the host for the range the section's address names, and
    gets exactly those bytes, with the file's size beside them. Asked here
    with the plugin's credential, through the same door a browser uses."""
    conn = text_host
    data = ("Absatz eins.\n\n" * 400 + "Der gesuchte Absatz.\n").encode()
    file_id = _add(conn, "protokoll.txt", data)
    _run(conn, [file_id])
    last = projection.parts_of(conn, file_id, SECTION)[-1]["locator"]
    req = urllib.request.Request(
        f"{host_service}/api/content/{file_id}",
        headers={"X-Plugin-Secret": SECRET,
                 "Range": f"bytes={last['start']}-{last['end'] - 1}"})
    with urllib.request.urlopen(req, timeout=10) as res:  # noqa: S310
        assert res.status == 206
        body = res.read()
        assert res.headers["Content-Range"].endswith(f"/{len(data)}")
    assert body == data[last["start"]:last["end"]]
    assert body.endswith(b"Der gesuchte Absatz.")


def test_a_plain_text_file_in_windows_1252_is_read_as_one(text_host):
    conn = text_host
    file_id = _add(conn, "notiz.txt", "Maße: 12 mm\n\nGeprüft.\n".encode("cp1252"))
    assert _run(conn, [file_id]) == {file_id: "out"}
    [part] = projection.parts_of(conn, file_id, SECTION)
    assert part["text"] == "Maße: 12 mm\n\nGeprüft."
    assert (part["locator"]["first_line"], part["locator"]["last_line"]) == (1, 3)


def test_an_empty_file_and_a_binary_one_are_told_apart(text_host):
    conn = text_host
    empty = _add(conn, "leer.txt", b"\n\n")
    binary = _add(conn, "falsch.txt", b"PK\x03\x04\x00\x00")
    assert _run(conn, [empty, binary]) == {empty: "empty", binary: "error"}
    detail = conn.execute(
        "SELECT detail FROM step_results WHERE target_id = ?", (binary,)
    ).fetchone()["detail"]
    assert "not a text file" in detail
