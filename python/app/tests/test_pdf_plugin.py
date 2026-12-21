"""PDF, the platform's own hardest file type, behind the public contract.

This is the stage that gets skipped and must not be: if PDF-as-a-plugin does
not come out clean, the contract is wrong, and finding that out here costs a
refactor instead of an apology to three external plugin authors.

So the test is not "does it extract text" — that is `python/pdf-plugin/tests`.
It is: does a package that imports NOTHING of this host's, reached over a
socket like anybody else's, produce a corpus this host can read, cite and
search?

Over a socket for every test in this file, and that is the whole point. The
plugin runs as its own uvicorn process, this tool runs on a real port beside
it, and the bytes of every report travel the way they will in the deployment:
the run payload carries an address, the plugin comes back through
`/api/content/...` with its own credential, and the host decides what that URL
may mean. A shortcut for our own plugin would have made this file test a path
no third party can take.
"""
from __future__ import annotations

from tests.support_groups import in_first_group

import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import io

import pytest
from reportlab.pdfgen import canvas

import mpa_pdf_plugin

from mpa_corpus import content, nodes as node_types, plugins as contract
from mpa_corpus import projection, runner, runtime, tree

SECRET = "pdf-plugin-test-secret"


def make_pdf(pages: list[str]) -> bytes:
    """A4 pages, each with one line of 11 pt Helvetica 720 pt from the top."""
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842))
    for text in pages:
        if text:
            cv.setFont("Helvetica", 11)
            cv.drawString(72, 842 - 720, text)
        cv.showPage()
    cv.save()
    return out.getvalue()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture(scope="module")
def host_service():
    """This tool, on a real port, in THIS process.

    In-process on purpose: the `db` fixture redirects the database and the blob
    store by patching module globals, and a subprocess would have neither —
    while a plugin in another process cannot be handed a TestClient. So the app
    is served on a socket from the same interpreter the tests run in, and picks
    up each test's redirect when the request arrives."""
    import uvicorn

    from backend.api import app

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port,
                            log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        pytest.skip("the host did not come up")
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


@pytest.fixture(scope="module")
def pdf_service(host_service):
    """The plugin, as the deployment runs it: `mpa_pdf_plugin.service` behind
    uvicorn, with the host's address and a shared secret and nothing else."""
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "mpa_pdf_plugin.service:app",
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
            pytest.skip(f"the pdf plugin did not come up:\n{out}")
        yield address
    finally:
        proc.kill()
        proc.wait(timeout=10)


@pytest.fixture()
def pdf_host(db, pdf_service, monkeypatch):                      # noqa: F811
    """This tool with the PDF plugin in its inventory — one address and one
    secret, exactly what a third party's entry looks like."""
    from backend.services import corpus
    from backend.services.corpus import plugins as host_plugins

    monkeypatch.setenv("MPA_PLUGINS", f"pdf={pdf_service}")
    monkeypatch.setenv("MPA_PLUGIN_SECRETS", f"pdf={SECRET}")
    host_plugins.set_transport(None)
    corpus.configure()
    conn = db.connect()
    try:
        assert host_plugins.load(conn) == {"pdf": "enabled"}
        yield conn
    finally:
        contract.reset()
        content.reset()
        host_plugins.set_transport(None)
        conn.close()


def _report(conn, pages: list[str], name: str = "bericht.pdf") -> int:
    runtime.get_blobs().put(f"p1/{name}", make_pdf(pages))
    project_id = tree.create_project(conn, "Vorhaben A")
    in_first_group(conn, project_id)
    file_id = tree.add_file(conn, project_id, name, "application/pdf",
                            tree.BUILTIN_STORAGE, f"p1/{name}", filename=name)
    conn.commit()
    return file_id


def _run(conn, kind: str, item_ids, params=None, key="deadbeef"):
    node = {"node_id": "n", "kind": kind, "params": params or {},
            "step_key": key}
    return runner.run(conn, {"nodes": [node], "edges": []}, node, item_ids)


def test_it_contributes_what_the_platform_needed_built_in(pdf_host):
    """A content type, two node kinds and a file-type icon — arriving through
    the same registry a third party's do, and indistinguishable in it."""
    assert content.contributed(content.PAGE) == "application/pdf"
    assert content.get(content.PAGE).parent == content.FILE
    assert content.get(content.PAGE).locator == {"page_no": "int"}
    assert "pdf:extract" in node_types.NODE_TYPES
    assert "pdf:route" in node_types.NODE_TYPES
    # And the detection, since 2026-08-24 — the last thing about this format
    # the engine did that a plugin could not.
    assert "pdf:gate" in node_types.NODE_TYPES
    assert "pdf:figures" in node_types.NODE_TYPES

    # The plugin's version moves with every change to its manifest — a
    # version left standing over changed content is the one thing the host
    # refuses outright — and since 2026-11-03 it keys none of its steps: each
    # node names the version of its own code, and the divider still runs under
    # the one its code last changed in (2026-12-16: read through PDFium, not
    # PyMuPDF). Asserted rather than read, for that reason.
    assert node_types.NODE_TYPES["pdf:extract"].plugin == "pdf@2026-12-21.1"
    assert node_types.NODE_TYPES["pdf:extract"].version == "2026-12-16.1"


def test_a_report_becomes_pages_this_host_can_read(pdf_host):
    conn = pdf_host
    file_id = _report(conn, ["Zugversuch an Probe A",
                             "Kerbschlagarbeit 42 J",
                             "Anhang zur Wärmebehandlung"])

    assert _run(conn, "pdf:extract", [file_id]) == {file_id: "out"}

    parts = projection.parts_of(conn, file_id, content.PAGE)
    assert [p["locator"]["page_no"] for p in parts] == [1, 2, 3]
    assert "Probe A" in parts[0]["text"]
    # And the whole-file text, in reading order — what a model is given when it
    # is asked about the report rather than about a page.
    whole = projection.file_text(conn, file_id)
    assert whole.index("Probe A") < whole.index("Kerbschlagarbeit")


def test_its_pages_are_searchable_through_the_generic_index(pdf_host):
    """The projection is not a copy for the plugin's benefit: it is the index.
    A plugin's items are BM25-searchable next to everything else without the
    host knowing what a PDF is."""
    conn = pdf_host
    file_id = _report(conn, ["Reibrührschweißen an EN AW-6082",
                             "Zugfestigkeit 310 MPa"])
    _run(conn, "pdf:extract", [file_id])

    hits = [r[0] for r in conn.execute(
        "SELECT text FROM item_text WHERE id IN"
        " (SELECT rowid FROM items_fts WHERE items_fts MATCH ?)",
        ("Zugfestigkeit",))]

    assert len(hits) == 1 and "310 MPa" in hits[0]


def test_a_scan_leaves_through_the_port_that_says_so(pdf_host):
    """The judgement the whole OCR branch hangs off, made by a plugin."""
    conn = pdf_host
    scan = _report(conn, ["", "", ""], name="scan.pdf")

    assert _run(conn, "pdf:route", [scan]) == {scan: "scan"}

    settled = conn.execute(
        "SELECT outcome, detail FROM step_results WHERE target_id = ?",
        (scan,)).fetchone()
    assert settled["outcome"] == "scan"
    assert '"pages": 3' in settled["detail"]


def test_a_report_with_text_leaves_through_the_other_one(pdf_host):
    conn = pdf_host
    file_id = _report(conn, ["Zugversuch " * 40, "Kerbschlag " * 40])
    assert _run(conn, "pdf:route", [file_id]) == {file_id: "text"}


def test_the_bytes_never_travel_in_the_request(pdf_host, monkeypatch):
    """The rule that makes one door possible. The plugin is told an ADDRESS and
    comes back for the bytes with its own credential, so every read of the
    confidential corpus passes the same resolver and shows up at the same audit
    point — including the reads our own plugin makes."""
    from mpa_corpus.executors import remote

    conn = pdf_host
    file_id = _report(conn, ["Zugversuch an Probe A"])
    seen: list[dict] = []
    original = remote.build_request

    def spy(conn_, ctx, item_ids):
        request = original(conn_, ctx, item_ids)
        seen.append(request)
        return request

    monkeypatch.setattr(remote, "build_request", spy)
    _run(conn, "pdf:extract", [file_id])

    [request] = seen
    [item] = request["items"]
    assert item["content_url"] == f"/api/content/{file_id}?version=1"
    # Which of its kinds the claimant was handed: the media type the file is
    # recorded under, never its bytes.
    assert item["media_type"] == "application/pdf"
    assert "bytes" not in item and "data" not in item
    assert b"%PDF" not in repr(request).encode()


def test_its_step_key_moves_when_its_version_would(pdf_host):
    """A step's own version is an input to its output. Without that, an
    upgraded step reuses results the old code produced, under keys the new
    code would have computed differently — the exact failure the step-contract
    test exists to prevent, arriving from outside the repository. The
    plugin's version is not (2026-11-03): it moves for every node's sake, and
    a divider that did not change must not re-key the whole holdings."""
    from mpa_corpus import graph

    before = graph.step_key("pdf:extract", {"skip_empty": True}, [])
    manifest = contract.enabled()["pdf"]

    def enable_with(raw: dict) -> str:
        contract.disable("pdf")
        contract.enable(contract.parse(raw))
        return graph.step_key("pdf:extract", {"skip_empty": True}, [])

    raw = manifest.raw
    plugin_moved = {**raw, "version": "2099-01-01.1"}
    assert enable_with(plugin_moved) == before

    nodes = [{**n, "version": "2099-01-01.1"} if n["kind"] == "extract" else n
             for n in raw["analysis"]["nodes"]]
    node_moved = {**plugin_moved, "analysis": {**raw["analysis"], "nodes": nodes}}
    assert enable_with(node_moved) != before


# --- a rendering of one item --------------------------------------------------

@pytest.fixture()
def client(pdf_host):
    """A signed-in browser. Registering rather than stubbing the guard: the
    rendering route is behind the same door as the bytes it draws from, and a
    test that patched the door would not be testing that."""
    from fastapi.testclient import TestClient

    from backend.api import app

    with TestClient(app) as c:
        assert c.post("/api/auth/register",
                      json={"username": "admin",
                            "password": "hunter2hunter2"}).status_code == 200
        yield c


def test_a_page_is_drawn_by_the_plugin_and_served_by_the_host(pdf_host, client):
    """The piece the contract did not have before this stage: without it a
    plugin could contribute a viewer and have nothing to show in it."""
    conn = pdf_host
    file_id = _report(conn, ["Zugversuch an Probe A", "Kerbschlagarbeit 42 J"])
    _run(conn, "pdf:extract", [file_id])
    # A page of a report is an item like every other kind of part — the engine
    # keeps neither the table nor the act (`content.ContentType.contributed`),
    # and the producer is the plugin.
    item_id = conn.execute(
        "SELECT id FROM items WHERE file_id = ? AND type = ? ORDER BY ordinal",
        (file_id, content.PAGE)).fetchone()["id"]

    drawn = client.get(f"/api/items/{content.PAGE}/{item_id}/media")

    assert drawn.status_code == 200
    assert drawn.headers["content-type"] == "image/png"
    # Really a PNG, really drawn from the PDF the host holds.
    assert drawn.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(drawn.content) > 500


def test_the_inventory_says_what_can_be_drawn_before_anything_is_asked(client):
    """Declared or nothing: a viewer lays out the slot before the first byte
    arrives, instead of discovering a 404 where a picture should be."""
    [entry] = client.get("/api/plugins").json()["plugins"]

    # Two, since the detection moved here: a page, and what is ON one. Neither
    # is stored — both are drawn from the report on demand — which is why the
    # inventory is the only way to know beforehand that there is a picture at
    # all.
    assert sorted(entry["media"], key=lambda m: m["content_type"]) == [
        {"content_type": content.PAGE, "media_type": "image/png"},
        {"content_type": "pdf/figure", "media_type": "image/png"}]


def test_a_type_nobody_declared_is_refused_before_a_round_trip(client):
    assert client.get("/api/items/pdf/outline/1/media").status_code == 404
    # And a plugin cannot be named into rendering somebody else's type: the
    # plugin is chosen by the item's type, which the HOST namespaced.
    assert client.get("/api/items/mpa/page/1/media").status_code == 404


def test_a_page_of_replaced_bytes_is_not_drawn_from_whatever_is_there_now(
        pdf_host, client):
    """A picture of bytes that have since been replaced must fail rather than
    be drawn from whatever is there now — the same rule the citation path
    keeps.

    A page is a versioned item since 2026-08-24, so the refusal is the general
    one: the address carries the generation the item belongs to, the host
    resolves the file at that generation, and bytes it no longer holds are a
    404. It used to be an INVARIANT instead — a `pages` row was always of the
    file's current generation, because there was no way for it to be anything
    else and reconciliation dropped the parts the moment the file moved on.
    That invariant was also why a changed report stopped being searchable."""
    conn = pdf_host
    file_id = _report(conn, ["Zugversuch an Probe A"])
    _run(conn, "pdf:extract", [file_id])
    item_id = conn.execute(
        "SELECT id FROM items WHERE file_id = ? AND type = ?",
        (file_id, content.PAGE)).fetchone()["id"]
    assert client.get(
        f"/api/items/{content.PAGE}/{item_id}/media").status_code == 200

    conn.execute("UPDATE files SET content_version = 2 WHERE id = ?", (file_id,))
    conn.commit()

    # The item belongs to generation 1 and the file is on generation 2: the
    # bytes it was made from are not the bytes the corpus holds.
    assert client.get(
        f"/api/items/{content.PAGE}/{item_id}/media").status_code == 404


# --- the viewer's own dependencies --------------------------------------------

def test_a_viewer_can_find_the_pages_of_a_file(pdf_host, client):
    """The other thing the contract was missing. A viewer is handed a FILE and
    has to find what its plugin made of it; `parts_of` has always answered that
    server-side and there was no way to ask it over HTTP."""
    conn = pdf_host
    file_id = _report(conn, ["Zugversuch an Probe A", "Kerbschlagarbeit 42 J"])
    _run(conn, "pdf:extract", [file_id])

    body = client.get(f"/api/files/{file_id}/items",
                      params={"type": content.PAGE}).json()

    assert body["file_version"] == 1
    assert [i["locator"]["page_no"] for i in body["items"]] == [1, 2]
    # And whether a picture of each exists, so the viewer lays out the slot
    # rather than discovering a 404 where one should be.
    assert all(i["media"] is True for i in body["items"])
    # Text is off by default: a 200-page report's text is a megabyte, and a
    # viewer that renders pictures has no use for it.
    assert "text" not in body["items"][0]
    assert "Probe A" in client.get(
        f"/api/files/{file_id}/items",
        params={"type": content.PAGE, "text": True}).json()["items"][0]["text"]


def test_only_the_current_generation_is_a_part_of_the_file(pdf_host, client):
    """An item of an earlier generation is not a part of this file any more —
    it is what the retention sweep is about to drop, and a viewer that drew it
    would be drawing a report that no longer exists."""
    conn = pdf_host
    file_id = _report(conn, ["Zugversuch an Probe A"])
    _run(conn, "pdf:extract", [file_id])
    conn.execute("UPDATE files SET content_version = 2 WHERE id = ?", (file_id,))
    conn.commit()

    body = client.get(f"/api/files/{file_id}/items").json()

    assert body["file_version"] == 2 and body["items"] == []


@pytest.mark.skipif(not mpa_pdf_plugin.UI_MODULE.is_file(),
                    reason="the browser module is a build product of"
                           " js/pdf-plugin-ui and is not in the repository —"
                           " npm run build --workspace @mpa/pdf-plugin-ui")
def test_its_viewer_reaches_the_page_through_this_host(pdf_host, client):
    """The module the browser gets, through this host's origin.

    Skipped without a build, and that is the honest state rather than a
    hidden one: a plugin without a browser module is a plugin the host lists
    and offers no viewer for, which is a case the contract has always had."""
    from backend.api.routes import plugins as route

    route.drop_cache()
    module = client.get("/api/plugins/pdf/ui.js")

    assert module.status_code == 200
    # Shared through the page's import map — one Vue in the page.
    assert 'from "vue"' in module.text
    # It addresses what it brings RELATIVE to itself, so it works wherever it
    # is mounted and under whichever id this deployment registered it.
    assert '"./ui/pdf.worker.mjs"' in module.text
    assert '"./ui/pdfjs-wasm/"' in module.text
    assert "import.meta.url" in module.text
    assert client.get("/api/plugins/pdf/ui.css").status_code == 200
    route.drop_cache()


@pytest.mark.skipif(not mpa_pdf_plugin.UI_MODULE.is_file(),
                    reason="the worker and the decoder are build products of"
                           " js/pdf-plugin-ui, laid down NEXT TO the module"
                           " and not in the repository —"
                           " npm run build --workspace @mpa/pdf-plugin-ui")
def test_what_the_reader_brings_comes_through_the_same_origin(pdf_host, client):
    """A viewer that DECODES a format needs more than one file: pdf.js
    rasterises off the main thread, and it fetches a WASM decoder by name the
    moment it meets a JBIG2 scan — which is exactly the part of this corpus
    that most needs a reader.

    Both arrive at the browser the way the module does: from the host's origin,
    fetched by the host with the host's credential. The browser never learns
    that a plugin has an address."""
    from backend.api.routes import plugins as route

    route.drop_cache()

    worker = client.get("/api/plugins/pdf/ui/pdf.worker.mjs")
    assert worker.status_code == 200, worker.text
    assert worker.headers["content-type"].startswith("text/javascript")
    assert len(worker.content) > 100_000

    decoder = client.get("/api/plugins/pdf/ui/pdfjs-wasm/jbig2.wasm")
    assert decoder.status_code == 200
    # Decided by the host and not by the plugin's response: these bytes are
    # served from the host's origin, and letting a plugin name their type is
    # letting it decide how the host's page treats them.
    assert decoder.headers["content-type"] == "application/wasm"
    assert decoder.content[:4] == b"\x00asm"

    route.drop_cache()
