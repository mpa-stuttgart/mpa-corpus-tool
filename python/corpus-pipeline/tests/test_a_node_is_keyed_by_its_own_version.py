"""A step's results are keyed by the version of its own code, not its plugin's.

With the plugin's version in every key, a plugin could not move for one step's
sake without every other step of it — and everything below them — being
computed again: adding a Tesseract reader to the PDF plugin would have re-read
the whole corpus. A node names its version now; the plugin's still moves with
every change to the manifest, because that is what the digest check holds it
to, but it keys only the nodes that name none.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph, plugins


def manifest(version: str, *, own: str | None = None,
             other: str | None = None) -> dict:
    def node(kind: str, v: str | None) -> dict:
        entry = {"kind": kind, "group": "ingest", "input_type": "mpa/page",
                 "outputs": ["out", "error"]}
        if v is not None:
            entry["version"] = v
        return entry
    return {"id": "scans", "contract": "1.0", "version": version,
            "analysis": {"nodes": [node("read", own), node("other", other)]}}


@pytest.fixture(autouse=True)
def _clean():
    yield
    plugins.reset()
    content.reset()


def key(kind: str) -> str:
    return graph.step_key(f"scans:{kind}", {}, [])


def enable(raw: dict) -> None:
    plugins.disable("scans")
    plugins.enable(plugins.parse(raw))


def test_a_node_that_names_its_version_keeps_its_key_when_the_plugin_moves():
    enable(manifest("2026-11-01.1", own="1"))
    before = key("read")
    enable(manifest("2026-11-02.1", own="1"))
    assert key("read") == before


def test_a_node_that_names_none_moves_with_its_plugin_as_it_always_did():
    enable(manifest("2026-11-01.1", own="1"))
    before = key("other")
    enable(manifest("2026-11-02.1", own="1"))
    assert key("other") != before


def test_its_own_version_moving_moves_its_key_and_no_other():
    enable(manifest("2026-11-01.1", own="1", other="1"))
    read, other = key("read"), key("other")
    enable(manifest("2026-11-02.1", own="2", other="1"))
    assert key("read") != read
    assert key("other") == other


def test_pinning_the_plugin_version_keeps_every_existing_key():
    """How a plugin starts naming versions without recomputing anything: each
    node names the version it last ran under, and the key is the same string."""
    enable(manifest("2026-11-01.1"))
    before = (key("read"), key("other"))
    enable(manifest("2026-11-03.1", own="2026-11-01.1", other="2026-11-01.1"))
    assert (key("read"), key("other")) == before


def test_the_palette_still_groups_the_node_under_its_plugin():
    """The origin of a kind stays the plugin's: grouping and naming in the
    editor read it, and a node with a version of its own is not a plugin of
    its own."""
    from mpa_corpus import nodes as node_types
    enable(manifest("2026-11-03.1", own="2026-11-01.1"))
    assert node_types.get("scans:read").plugin == "scans@2026-11-03.1"


@pytest.mark.parametrize("bad", ["", "  ", "a@b"])
def test_a_version_that_cannot_join_a_key_is_refused(bad):
    with pytest.raises(plugins.ManifestError, match="not a version"):
        enable(manifest("1", own=bad))
