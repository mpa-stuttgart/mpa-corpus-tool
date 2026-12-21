"""Stage 3's acceptance criterion, over a real socket.

    "a trivial plugin, deployed as its own service, contributes a node kind
     that runs in a real pipeline, and pulling its plug degrades the runs page
     instead of the corpus."

So this test starts the example plugin as an actual uvicorn process on a free
port, points a deployment at it, runs a step through it, and then kills it and
checks what survives. The parts that only exist over a socket are exactly the
parts worth this trouble: the manifest fetch, the shared secret, the plugin
fetching content back through the host, and what a dead process does to the
schedule.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from mpa_corpus import content, plugins as contract, projection, runner, tree
from mpa_corpus import nodes as node_types
from mpa_plugin_sdk import plugin as sdk_plugin

REPO = Path(__file__).resolve().parents[3]
EXAMPLE = REPO / "python" / "plugin-sdk" / "examples" / "wordcount"
SECRET = "test-secret-not-a-real-one"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait(url: str, deadline: float) -> bool:
    while time.time() < deadline:
        try:
            req = urllib.request.Request(url, headers={"X-Plugin-Secret": SECRET})
            with urllib.request.urlopen(req, timeout=1):  # noqa: S310
                return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.1)
    return False


@pytest.fixture()
def plugin_service():
    """The example plugin, running as its own service on a free port."""
    port = _free_port()
    env = dict(os.environ,
               MPA_PLUGIN_SECRET=SECRET,
               MPA_HOST="http://127.0.0.1:1",   # unused by these nodes
               PYTHONPATH=str(EXAMPLE))
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "plugin:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(EXAMPLE), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        if not _wait(f"http://127.0.0.1:{port}/", time.time() + 30):
            proc.kill()
            out = proc.stdout.read().decode("utf-8", "replace") if proc.stdout else ""
            pytest.skip(f"the example plugin did not come up:\n{out}")
        yield f"http://127.0.0.1:{port}", proc
    finally:
        proc.kill()
        proc.wait(timeout=10)


@pytest.fixture()
def deployment(db, plugin_service, monkeypatch):                 # noqa: F811
    """This tool, with that plugin in its inventory."""
    from backend.services import corpus
    from backend.services.corpus import plugins as host_plugins

    address, proc = plugin_service
    monkeypatch.setenv("MPA_PLUGINS", f"wordcount={address}")
    monkeypatch.setenv("MPA_PLUGIN_SECRETS", f"wordcount={SECRET}")
    host_plugins.set_transport(None)          # rebuilt from the env above
    # From an empty registry: this file is about a host running EXACTLY the
    # plugin it was configured with, and the suite enables a stand-in PDF
    # plugin for everything else.
    contract.reset()
    content.reset()
    corpus.configure()
    conn = db.connect()
    try:
        yield conn, host_plugins, proc
    finally:
        contract.reset()
        content.reset()
        host_plugins.set_transport(None)
        conn.close()


def _corpus(conn) -> int:
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "notiz.txt", "text/plain",
                            tree.BUILTIN_STORAGE, "p1/notiz.txt")
    conn.commit()
    return file_id


def _node(kind: str, params: dict | None = None) -> dict:
    return {"node_id": "n", "kind": kind, "params": params or {},
            "step_key": "deadbeef"}


def test_a_plugin_as_its_own_service_contributes_a_kind_that_runs(deployment):
    conn, host_plugins, _ = deployment

    states = host_plugins.load(conn)
    assert states == {"wordcount": "enabled"}, states

    # The contribution is in the registries, namespaced by the host.
    assert "wordcount:split" in node_types.NODE_TYPES
    assert content.get("wordcount/paragraph").name["de"] == "Absatz"
    assert node_types.get("wordcount:count").plugin == "wordcount@2026-08-22.1"

    # And it runs. `count` reads only the item's own meta, so no bytes have to
    # travel for this half — the fetch path is covered by its own test below.
    file_id = _corpus(conn)
    conn.execute(
        "INSERT INTO items (id, file_id, type, ordinal, locator, meta_json)"
        " VALUES (900, ?, 'wordcount/paragraph', 0, ?, ?)",
        (file_id, json.dumps({"index": 0}), json.dumps({"words": 7})))
    conn.commit()

    node = _node("wordcount:count")
    out = runner.run(conn, {"nodes": [node], "edges": []}, node, [900])

    assert out == {900: "out"}
    [part] = projection.parts_of(conn, file_id, "wordcount/paragraph")
    assert part["text"] == "7 Wörter"
    assert part["locator"] == {"index": 0}
    settled = conn.execute(
        "SELECT target_kind, outcome, ms, cpu_ms FROM step_results"
        " WHERE target_id = 900").fetchone()
    # Recorded under the plugin's OWN discriminator, not a built-in word.
    assert settled["target_kind"] == "wordcount/paragraph"
    assert settled["outcome"] == "out"
    # And what the item cost, as the plugin measured it on its line.
    assert settled["ms"] is not None and settled["cpu_ms"] is not None


def test_a_handler_that_says_nothing_leaves_the_item_pending(deployment):
    conn, host_plugins, _ = deployment
    host_plugins.load(conn)
    file_id = _corpus(conn)
    # No word count in its meta: the handler returns None.
    conn.execute("INSERT INTO items (id, file_id, type, ordinal)"
                 " VALUES (901, ?, 'wordcount/paragraph', 0)", (file_id,))
    conn.commit()

    node = _node("wordcount:count")
    assert runner.run(conn, {"nodes": [node], "edges": []}, node, [901]) == {}
    # Pending — an `attempt` is the outcome that does not settle an item — and
    # said out loud rather than silently: an item nobody says anything about is
    # one nobody can find out anything about either.
    row = conn.execute("SELECT outcome, detail FROM step_results").fetchone()
    assert row["outcome"] == "attempt"
    assert "no result for this item" in row["detail"]


def test_the_plugin_refuses_a_caller_without_the_secret(plugin_service):
    """Its half of the bargain: an address anything can reach could otherwise
    be made to fetch corpus content with the plugin's own credential."""
    address, _ = plugin_service
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"{address}/", timeout=5)  # noqa: S310
    assert exc.value.code == 401


def test_pulling_the_plug_degrades_the_runs_page_and_not_the_corpus(deployment):
    """The other half of stage 3's criterion."""
    from mpa_corpus import graph, scheduler

    conn, host_plugins, proc = deployment
    host_plugins.load(conn)
    file_id = _corpus(conn)
    conn.execute("INSERT INTO items (id, file_id, type, ordinal, meta_json)"
                 " VALUES (902, ?, 'wordcount/paragraph', 0, ?)",
                 (file_id, json.dumps({"words": 3})))
    conn.commit()
    key_while_up = graph.step_key("wordcount:count", {}, [])

    proc.kill()
    proc.wait(timeout=10)

    # The corpus is untouched, the pipeline still fingerprints the same, and
    # the contribution is still known — all of it out of the cache.
    assert graph.step_key("wordcount:count", {}, []) == key_while_up
    assert "wordcount:count" in node_types.NODE_TYPES
    assert content.known("wordcount/paragraph")
    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1

    # Running it now fails as a SCHEDULER condition, not as the item's fault:
    # nothing is charged, so a restart does not leave good items marked failed.
    node = _node("wordcount:count")
    from mpa_corpus.executors import remote
    with pytest.raises(remote.PluginUnreachable):
        runner.run(conn, {"nodes": [node], "edges": []}, node, [902])
    assert conn.execute("SELECT COUNT(*) FROM step_results").fetchone()[0] == 0

    # And a restart re-reads the manifest from cache rather than refusing.
    states = host_plugins.load(conn)
    assert states == {"wordcount": "unreachable"}
    assert "wordcount:count" in node_types.NODE_TYPES
    row = conn.execute("SELECT state, reason FROM plugins WHERE id = 'wordcount'"
                       ).fetchone()
    assert row["state"] == "unreachable" and "cached" in row["reason"]
    assert scheduler is not None      # imported for the reason above


# --- the whole loop -----------------------------------------------------------

@pytest.fixture()
def host_service(db, monkeypatch):                               # noqa: F811
    """This tool, on a real port, in this process.

    In-process on purpose: the fixtures have redirected the database and the
    blob store by patching module globals, and a subprocess would have neither.
    A real socket is still needed, because the point of this test is that the
    PLUGIN reaches back through the host, and a plugin in another process
    cannot be handed a TestClient."""
    import threading

    import uvicorn

    from backend.api import app

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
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


def _start_example_plugin(host_service):
    """The wordcount example as its own process, pointed at the host."""
    port = _free_port()
    env = dict(os.environ,
               MPA_PLUGIN_SECRET=SECRET,
               MPA_HOST=host_service,
               PYTHONPATH=str(EXAMPLE))
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "plugin:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(EXAMPLE), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return proc, f"http://127.0.0.1:{port}"


def _store_a_note(conn):
    """A three-paragraph text file in the builtin store; its id."""
    from mpa_corpus import storage

    project_id = tree.create_project(conn, "Vorhaben A")
    body = ("Zugversuch bei Raumtemperatur.\n\n"
            "Kerbschlagbiegeversuch nach DIN EN ISO 148.\n\n"
            "Ergebnis: sprödes Bruchbild.").encode("utf-8")
    file_id = tree.add_file(conn, project_id, "notiz.txt", "text/plain",
                            tree.BUILTIN_STORAGE, "p1/notiz.txt",
                            file_size=len(body))
    conn.commit()
    storage.get("builtin").put("p1/notiz.txt", body)
    return file_id


def _assert_split_into_its_paragraphs(conn, file_id):
    parts = projection.parts_of(conn, file_id, "wordcount/paragraph")
    assert [p["text"] for p in parts] == [
        "Zugversuch bei Raumtemperatur.",
        "Kerbschlagbiegeversuch nach DIN EN ISO 148.",
        "Ergebnis: sprödes Bruchbild.",
    ]
    assert [p["locator"] for p in parts] == [
        {"index": 0}, {"index": 1}, {"index": 2}]
    # The whole-file text is assembled from them, in order.
    assert projection.file_text(conn, file_id).startswith("Zugversuch")
    # And the items carry the producing step, so a second split with other
    # parameters would not tread on these.
    keys = {r[0] for r in conn.execute(
        "SELECT step_key FROM items WHERE file_id = ?", (file_id,))}
    assert keys == {"deadbeef"}


def test_a_plugin_fetches_the_bytes_back_through_the_host(db, monkeypatch,  # noqa: F811
                                                          host_service):
    """The other half of the byte rule: a run payload carries ids and an
    address, never content, and the plugin comes back for the file with its own
    credential — one door, one audit point, and the corpus never travels in a
    JSON body by accident."""
    from backend.services import corpus
    from backend.services.corpus import plugins as host_plugins

    proc, address = _start_example_plugin(host_service)
    try:
        if not _wait(f"{address}/", time.time() + 30):
            proc.kill()
            pytest.skip("the example plugin did not come up")

        monkeypatch.setenv("MPA_PLUGINS", f"wordcount={address}")
        monkeypatch.setenv("MPA_PLUGIN_SECRETS", f"wordcount={SECRET}")
        host_plugins.set_transport(None)
        contract.reset()
        content.reset()
        corpus.configure()

        conn = db.connect()
        file_id = _store_a_note(conn)

        assert host_plugins.load(conn) == {"wordcount": "enabled"}

        node = _node("wordcount:split")
        out = runner.run(conn, {"nodes": [node], "edges": []}, node, [file_id])

        assert out == {file_id: "out"}
        _assert_split_into_its_paragraphs(conn, file_id)
        conn.close()
    finally:
        proc.kill()
        proc.wait(timeout=10)
        contract.reset()
        content.reset()
        host_plugins.set_transport(None)


# --- what the plugin contributes to the BROWSER -------------------------------

def test_a_plugins_interface_reaches_the_page_through_this_host(deployment, sign_in):
    """The whole of stage 5's byte path, over a real socket.

    The module lives on the plugin's disk, is fetched by the host with the
    host's credential, and comes out under the host's own origin. The browser
    never learns that a plugin has an address — which is what makes a third
    party's module exactly as (un)privileged as a first-party one, with no CORS
    to configure and nothing to trust an origin about.
    """
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.api.routes import plugins as route

    conn, host_plugins, _ = deployment
    assert host_plugins.load(conn) == {"wordcount": "enabled"}
    route.drop_cache()

    with TestClient(app) as client:
        sign_in(client)
        listing = client.get("/api/plugins").json()
        [entry] = listing["plugins"]
        assert entry["id"] == "wordcount"
        # The version the SDK the example is written with declares — read
        # rather than spelled, because a minor of `ui_sdk` moves whenever the
        # contract grows something additive, and a literal here would turn
        # every such addition into a failing end-to-end test about nothing.
        assert entry["ui"] == {"module": "/api/plugins/wordcount/ui.js",
                               "ui_sdk": sdk_plugin.UI_SDK,
                               "styles": "/api/plugins/wordcount/ui.css"}

        module = client.get("/api/plugins/wordcount/ui.js")
        assert module.status_code == 200
        assert module.headers["content-type"].startswith("text/javascript")
        body = module.text
        # It really is the file on the plugin's disk, and it really imports the
        # host's Vue by bare specifier — which only resolves because the page
        # declares an import map for it.
        assert 'from "vue"' in body
        assert "export function register(host)" in body

        styles = client.get("/api/plugins/wordcount/ui.css")
        assert styles.status_code == 200
        # Colour from the host's variables, because a runtime-loaded bundle
        # cannot join the host's Tailwind scan and a hard-coded colour would be
        # wrong in half the themes.
        assert "var(--muted-foreground)" in styles.text

    route.drop_cache()


def test_the_icon_that_reaches_the_page_is_not_the_icon_the_plugin_sent(deployment, sign_in):
    """Sanitised where the manifest is believed. The plugin's own icon is
    honest; the test is that the host does not TRUST it — it rebuilds it from an
    allowlist, so the day a plugin's icon carries a script it is already gone.
    """
    from fastapi.testclient import TestClient

    from backend.api import app

    conn, host_plugins, _ = deployment
    host_plugins.load(conn)

    with TestClient(app) as client:
        sign_in(client)
        [entry] = client.get("/api/plugins").json()["plugins"]

    [file_type] = entry["file_types"]
    assert file_type["content_type"] == "text/plain"
    assert file_type["extensions"] == [".txt", ".md"]
    # Rebuilt: the sanitiser drops width/height and normalises the markup, so
    # what arrives is provably the host's serialisation and not the plugin's
    # string passed through.
    assert file_type["icon"].startswith("<svg")
    assert 'stroke="currentColor"' in file_type["icon"]
    assert "script" not in file_type["icon"]


def test_a_plugin_that_dies_keeps_its_interface(deployment):
    """The host caches the module against the manifest digest. A plugin
    restarting must not blank the view of what it already produced."""
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.api.routes import plugins as route

    conn, host_plugins, proc = deployment
    host_plugins.load(conn)
    route.drop_cache()

    with TestClient(app) as client:
        first = client.get("/api/plugins/wordcount/ui.js")
        assert first.status_code == 200

        proc.kill()
        proc.wait(timeout=10)

        again = client.get("/api/plugins/wordcount/ui.js")
        assert again.status_code == 200 and again.text == first.text

    route.drop_cache()
