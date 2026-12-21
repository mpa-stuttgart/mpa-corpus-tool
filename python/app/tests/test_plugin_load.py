"""What the host does at startup with the deployment's plugins.

The contract itself is tested in the engine's suite
(python/corpus-pipeline/tests/test_plugins.py). What is tested HERE is the
host's judgement: what it caches, what it believes, what it refuses, and above
all that none of those outcomes is a start that fails. A tool that dies because
somebody else's service is restarting is exactly as available as its least
available plugin.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import plugins as contract
from mpa_corpus import nodes as node_types


MANIFEST = {
    "id": "sheets",
    "contract": "1.0",
    "version": "2026-08-21.1",
    "name": {"de": "Tabellen", "en-US": "Spreadsheets"},
    "presentation": {"content_types": [
        {"id": "sheet", "parent": "mpa/file", "name": {"de": "Tabellenblatt"}}]},
    "analysis": {"nodes": [
        {"kind": "summarise", "input_type": "sheet",
         "params": {"model": {"type": "model", "default": "qwen3:32b"}}}]},
}


class FakeTransport:
    """A plugin inventory in a dictionary. `down` makes an address stop
    answering, which is the state most of these tests are about."""

    def __init__(self, served: dict[str, dict]):
        self.served = dict(served)
        self.down: set[str] = set()
        self.calls: list[tuple[str, str]] = []

    def manifest(self, plugin_id: str) -> dict:
        if plugin_id in self.down or plugin_id not in self.served:
            raise OSError(f"connection refused: {plugin_id}")
        return self.served[plugin_id]

    def invoke(self, plugin_id, path, payload, timeout=None, on_progress=None):
        self.calls.append((plugin_id, path))
        return {}

    def available(self, plugin_id: str) -> bool:
        return plugin_id in self.served and plugin_id not in self.down


@pytest.fixture()
def host(db, monkeypatch):                                       # noqa: F811
    """The plugin host, pointed at a fake inventory."""
    from backend.services.corpus import plugins as host_plugins

    monkeypatch.setenv("MPA_PLUGINS", "sheets=http://sheets:8080")
    monkeypatch.setenv("MPA_PLUGIN_SECRETS", "sheets=s3cret")
    fake = FakeTransport({"sheets": MANIFEST})
    host_plugins.set_transport(fake)
    yield host_plugins, fake, db
    host_plugins.set_transport(None)
    contract.reset()


def _rows(conn):
    return {r["id"]: dict(r) for r in conn.execute("SELECT * FROM plugins")}


def test_a_reachable_plugin_is_enabled_and_cached(host):
    host_plugins, _, db = host
    conn = db.connect()
    states = host_plugins.load(conn)

    assert states == {"sheets": "enabled"}
    assert "sheets:summarise" in node_types.NODE_TYPES
    row = _rows(conn)["sheets"]
    assert row["state"] == "enabled" and row["reason"] is None
    assert row["version"] == "2026-08-21.1"
    assert row["digest"] == contract.digest(MANIFEST)
    # Cached verbatim, so the next start can run without the plugin answering.
    assert json.loads(row["manifest_json"]) == MANIFEST
    assert row["fetched_at"] and row["checked_at"]


def test_a_plugin_that_goes_down_runs_from_its_cached_manifest(host):
    """A plugin being down degrades the runs page, not the corpus: the pipeline
    it contributed to stays openable, fingerprintable and queryable."""
    host_plugins, fake, db = host
    conn = db.connect()
    host_plugins.load(conn)
    contract.reset()

    fake.down.add("sheets")
    states = host_plugins.load(conn)

    assert states == {"sheets": "unreachable"}
    # The contribution is still there — that is the whole point of the cache.
    assert "sheets:summarise" in node_types.NODE_TYPES
    row = _rows(conn)["sheets"]
    assert row["state"] == "unreachable"
    assert "cached" in row["reason"]


def test_a_plugin_that_was_never_reached_contributes_nothing_and_says_so(host):
    host_plugins, fake, db = host
    conn = db.connect()
    fake.down.add("sheets")

    states = host_plugins.load(conn)

    assert states == {"sheets": "unreachable"}
    assert "sheets:summarise" not in node_types.NODE_TYPES
    row = _rows(conn)["sheets"]
    assert row["state"] == "unreachable" and "connection refused" in row["reason"]
    assert row["fetched_at"] is None


def test_a_manifest_changed_under_an_unchanged_version_is_refused(host):
    """The version enters every step fingerprint. If the content moved under
    it, either the plugin was rebuilt without bumping its version or something
    that is not the plugin is answering — and both make the fingerprint a lie
    that would silently reuse the old code's results."""
    host_plugins, fake, db = host
    conn = db.connect()
    host_plugins.load(conn)
    contract.reset()

    changed = json.loads(json.dumps(MANIFEST))
    changed["analysis"]["nodes"][0]["params"]["model"]["default"] = "other-model"
    fake.served["sheets"] = changed                  # same version, new content

    states = host_plugins.load(conn)

    assert states == {"sheets": "refused"}
    assert "sheets:summarise" not in node_types.NODE_TYPES
    reason = _rows(conn)["sheets"]["reason"]
    assert "unchanged version" in reason
    assert "fingerprint" in reason
    # The cached manifest is NOT overwritten by one the host refused to believe.
    assert json.loads(_rows(conn)["sheets"]["manifest_json"]) == MANIFEST


def test_a_new_version_with_new_content_is_accepted(host):
    """The same change, honestly declared, is exactly what should happen."""
    host_plugins, fake, db = host
    conn = db.connect()
    host_plugins.load(conn)
    contract.reset()

    changed = json.loads(json.dumps(MANIFEST))
    changed["version"] = "2026-08-22.1"
    changed["analysis"]["nodes"][0]["params"]["model"]["default"] = "other-model"
    fake.served["sheets"] = changed

    assert host_plugins.load(conn) == {"sheets": "enabled"}
    assert _rows(conn)["sheets"]["version"] == "2026-08-22.1"
    assert node_types.get("sheets:summarise").plugin == "sheets@2026-08-22.1"


def test_a_manifest_the_host_will_not_parse_is_refused_with_its_reason(host):
    host_plugins, fake, db = host
    conn = db.connect()
    fake.served["sheets"] = dict(MANIFEST, contract="2.0")

    assert host_plugins.load(conn) == {"sheets": "refused"}
    assert "contract" in _rows(conn)["sheets"]["reason"]


def test_a_plugin_answering_under_another_name_is_refused(host):
    """The deployment decides what a plugin is called."""
    host_plugins, fake, db = host
    conn = db.connect()
    fake.served["sheets"] = dict(MANIFEST, id="pdf")

    assert host_plugins.load(conn) == {"sheets": "refused"}
    assert "registered" in _rows(conn)["sheets"]["reason"]


def test_a_broken_dependency_graph_refuses_the_whole_set(host, monkeypatch):
    """Enabling half of a dependency ring is how a plugin ends up calling one
    that is not there."""
    host_plugins, fake, db = host
    conn = db.connect()
    monkeypatch.setenv("MPA_PLUGINS", "a=http://a:1,b=http://b:1")
    fake.served = {
        "a": {"id": "a", "contract": "1.0", "version": "1",
              "requires": [{"id": "b"}]},
        "b": {"id": "b", "contract": "1.0", "version": "1",
              "requires": [{"id": "a"}]},
    }

    states = host_plugins.load(conn)

    assert states == {"a": "refused", "b": "refused"}
    for row in _rows(conn).values():
        assert "cycle" in row["reason"]


def test_the_inventory_is_two_variables_and_a_malformed_entry_loses_one(host,
                                                                       monkeypatch):
    host_plugins, _, _ = host
    monkeypatch.setenv("MPA_PLUGINS",
                       "pdf=http://pdf:8080, nonsense ,docx=http://docx:8080")
    assert host_plugins.addresses() == {"pdf": "http://pdf:8080",
                                        "docx": "http://docx:8080"}


def test_the_secret_travels_on_every_call_and_never_in_the_inventory(host):
    """The browser never holds one; the inventory stays reviewable without it."""
    host_plugins, _, _ = host
    transport = host_plugins.HttpTransport()
    assert transport.addresses == {"sheets": "http://sheets:8080"}
    headers = transport._headers("sheets")
    assert headers["X-Plugin-Secret"] == "s3cret"
    assert transport._url("sheets", "/run") == "http://sheets:8080/run"
    # An address the deployment never gave is not composed from anything.
    with pytest.raises(LookupError):
        transport._url("nope", "/run")


def test_no_plugins_configured_is_a_quiet_no_op(host, monkeypatch):
    host_plugins, _, db = host
    monkeypatch.delenv("MPA_PLUGINS", raising=False)
    conn = db.connect()
    assert host_plugins.load(conn) == {}
