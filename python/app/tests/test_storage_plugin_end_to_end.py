"""A second storage provider, in its own process, proving the axis.

Stage 4's claim is that "whether and where a file is stored is a plugin
decision". This is that claim over a socket: two providers registered, a policy
that lives in a manifest rather than in code, and a file that lands in one or
the other purely because of what the manifest says.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from mpa_corpus import content, plugins as contract, storage, tree

REPO = Path(__file__).resolve().parents[3]
EXAMPLE = REPO / "python" / "plugin-sdk" / "examples" / "smallfiles"
SECRET = "storage-test-secret"
MAX_BYTES = 1024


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
        except urllib.error.HTTPError:
            return True          # answering at all is what we are waiting for
        except (urllib.error.URLError, OSError):
            time.sleep(0.1)
    return False


@pytest.fixture()
def vault(db, monkeypatch):                                      # noqa: F811
    """The smallfiles plugin, running as its own service."""
    from backend.services import corpus
    from backend.services.corpus import plugins as host_plugins

    store_dir = Path(tempfile.mkdtemp(prefix="smallfiles-"))
    port = _free_port()
    env = dict(os.environ, MPA_PLUGIN_SECRET=SECRET, STORE_DIR=str(store_dir),
               MAX_BYTES=str(MAX_BYTES), PYTHONPATH=str(EXAMPLE))
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "plugin:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(EXAMPLE), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    address = f"http://127.0.0.1:{port}"
    try:
        if not _wait(f"{address}/", time.time() + 30):
            proc.kill()
            out = proc.stdout.read().decode("utf-8", "replace") if proc.stdout else ""
            pytest.skip(f"the storage plugin did not come up:\n{out}")
        monkeypatch.setenv("MPA_PLUGINS", f"smallfiles={address}")
        monkeypatch.setenv("MPA_PLUGIN_SECRETS", f"smallfiles={SECRET}")
        host_plugins.set_transport(None)
        corpus.configure()
        conn = db.connect()
        assert host_plugins.load(conn) == {"smallfiles": "enabled"}
        yield conn, store_dir, proc
        conn.close()
    finally:
        proc.kill()
        proc.wait(timeout=10)
        contract.reset()
        content.reset()
        host_plugins.set_transport(None)


def test_the_manifest_alone_decides_where_a_file_lands(vault):
    """No round trip and no code path: the policy is four lines of manifest,
    and the host routes by reading them."""
    _, _, _ = vault
    assert sorted(storage.registered()) == ["builtin", "smallfiles"]

    # Small: the plugin outranks the platform's own store by saying so.
    assert storage.place("application/pdf", 500, "klein.pdf").id == "smallfiles"
    # Large: no rule of the plugin matches, and the platform keeps it.
    assert storage.place("application/pdf", 5000, "gross.pdf").id == "builtin"


def test_the_bytes_really_go_to_the_plugins_own_directory(vault):
    conn, store_dir, _ = vault
    body = b"%PDF-1.4 " + b"x" * 200

    provider = storage.place("application/pdf", len(body), "klein.pdf")
    provider.put("p1/klein.pdf", body)

    # On the plugin's disk, in another process, reached over HTTP.
    assert (store_dir / "p1" / "klein.pdf").read_bytes() == body
    # And readable back the same way.
    assert provider.read("p1/klein.pdf") == body
    assert provider.exists("p1/klein.pdf")


def test_head_reports_size_and_a_content_derived_revision(vault):
    """Content-derived, not mtime-derived: a file copied back into place
    unchanged must not read as a new revision and re-derive the corpus."""
    _, _, _ = vault
    provider = storage.get("smallfiles")
    provider.put("p1/a.pdf", b"unchanged")
    first = provider.head("p1/a.pdf")
    assert first["size"] == len(b"unchanged")
    assert first["revision"]

    provider.put("p1/a.pdf", b"unchanged")          # written again, same bytes
    assert provider.head("p1/a.pdf")["revision"] == first["revision"]

    provider.put("p1/a.pdf", b"different")
    assert provider.head("p1/a.pdf")["revision"] != first["revision"]


def test_an_upload_through_the_api_lands_where_the_policy_says(vault, db,  # noqa: F811
                                                               monkeypatch,
                                                               as_root):
    """The whole way through: a real upload, routed by a manifest, stored in
    another process, and recorded in the row so it can be read back."""
    import asyncio

    conn, store_dir, _ = vault
    api = as_root

    class _Body:
        def __init__(self, data): self._data = data
        headers = {"content-type": "application/pdf"}
        async def body(self): return self._data

    project = api.api_create_project(api.ProjectIn(name="Vorhaben A"), None)
    small = asyncio.run(api.api_upload_file(
        project["id"], "klein.pdf", _Body(b"%PDF-1.4 small")))
    big = asyncio.run(api.api_upload_file(
        project["id"], "gross.pdf", _Body(b"%PDF-1.4 " + b"y" * 2000)))

    assert small["storage_plugin"] == "smallfiles"
    assert big["storage_plugin"] == "builtin"
    assert (store_dir / f"p{project['id']}" / "klein.pdf").exists()
    assert not (store_dir / f"p{project['id']}" / "gross.pdf").exists()

    # And the host serves both back from whoever holds them — one path to a
    # byte, whichever provider it came from.
    row = conn.execute("SELECT storage_plugin, storage_ref FROM files"
                       " WHERE name = 'klein.pdf'").fetchone()
    assert storage.read(row) == b"%PDF-1.4 small"


def test_a_storage_plugin_that_dies_takes_only_its_own_files_with_it(vault):
    """The platform's own files stay readable — which is the difference
    between a plugin being down and the corpus being down."""
    _, _, proc = vault
    storage.get("smallfiles").put("p1/klein.pdf", b"small")
    storage.get("builtin").put("p1/gross.pdf", b"large")

    proc.kill()
    proc.wait(timeout=10)

    assert storage.get("builtin").read("p1/gross.pdf") == b"large"
    with pytest.raises(Exception):
        storage.get("smallfiles").read("p1/klein.pdf")
    # And `exists` answers False rather than raising, so a caller checking
    # first gets an answer instead of an exception.
    assert storage.get("smallfiles").exists("p1/klein.pdf") is False


# --- reconciliation, over the same socket ------------------------------------

def _file_in(conn, ref: str, name: str) -> int:
    project_id = tree.create_project(conn, "Vorhaben R")
    file_id = tree.add_file(conn, project_id, name, "text/plain", "smallfiles",
                            ref, filename=name)
    conn.commit()
    return file_id


def _row(conn, file_id: int):
    return conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()


def test_a_file_changed_on_the_plugins_own_disk_is_noticed(vault):
    """The case the loop exists for: nobody told the platform anything. The
    bytes moved in another process's directory, and the only way to find out is
    to ask."""
    from mpa_corpus import reconcile

    conn, store_dir, _ = vault
    storage.get("smallfiles").put("p1/messwerte.txt", b"Zugversuch Probe A")
    file_id = _file_in(conn, "p1/messwerte.txt", "messwerte.txt")

    assert reconcile.check(conn, _row(conn, file_id)) == reconcile.RECORDED
    assert reconcile.check(conn, _row(conn, file_id)) == reconcile.UNCHANGED

    # Written by the plugin's own owner, not through the host at all.
    (store_dir / "p1" / "messwerte.txt").write_bytes(b"Zugversuch Probe B")

    assert reconcile.check(conn, _row(conn, file_id)) == reconcile.CHANGED
    assert _row(conn, file_id)["content_version"] == 2


def test_a_plugin_that_is_down_does_not_make_its_files_missing(vault):
    """Rule 2, over a real socket. `head` used to swallow a transport failure
    into None, which reads exactly like "the file is not there" — and would
    have marked a restarting plugin's entire share as gone, in one sweep."""
    from mpa_corpus import reconcile

    conn, _store_dir, proc = vault
    storage.get("smallfiles").put("p1/messwerte.txt", b"Zugversuch Probe A")
    file_id = _file_in(conn, "p1/messwerte.txt", "messwerte.txt")
    reconcile.check(conn, _row(conn, file_id))

    proc.kill()
    proc.wait(timeout=10)

    assert reconcile.check(conn, _row(conn, file_id)) == reconcile.UNREACHABLE
    row = _row(conn, file_id)
    assert row["state"] == "ready"
    assert row["content_version"] == 1
    # It was still ASKED, so it rotates to the back of the queue and one
    # unreachable file cannot block the sweep behind it.
    assert row["content_checked_at"]


def test_a_file_the_plugin_really_lost_is_marked_missing(vault):
    """The other side of rule 2: the plugin answers, and answers that it does
    not have it. That is a fact worth recording — and still not a delete."""
    from mpa_corpus import reconcile

    conn, store_dir, _ = vault
    storage.get("smallfiles").put("p1/messwerte.txt", b"Zugversuch Probe A")
    file_id = _file_in(conn, "p1/messwerte.txt", "messwerte.txt")
    reconcile.check(conn, _row(conn, file_id))

    (store_dir / "p1" / "messwerte.txt").unlink()

    assert reconcile.check(conn, _row(conn, file_id)) == reconcile.MISSING
    assert _row(conn, file_id)["state"] == "missing"
    assert conn.execute("SELECT COUNT(*) FROM files WHERE id = ?",
                        (file_id,)).fetchone()[0] == 1
