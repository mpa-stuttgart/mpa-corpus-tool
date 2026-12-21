"""What a step needs INSTALLED, and who is in a position to answer.

`@plugin.readiness` gave a plugin a way to say "the binary half my nodes need
is missing here". Nothing could act on it. A node could not say what it needed,
so the scheduler handed the step every file in the holdings and watched it fail
one at a time — which reads like broken input rather than a broken deployment,
which is the exact failure the report was added to prevent.

`Plugin.node(requires=…)` is the other half. Both ends namespace through the
same function, the scheduler asks `capabilities.available` and knows about
neither, and the step is held back with the same word (`not_ready`) as a
built-in one used to be.

This is also what let `ocr.tesseract` leave the engine. It was the last
built-in kind that needed something installed, the probe for it was the host
knowing what Tesseract is, and its narrow completion table (`doc_ocr`) was the
last one a plugin could not apply for.
"""
from __future__ import annotations

import pytest

from mpa_corpus import capabilities, nodes as node_types, plugins, testing
from mpa_plugin_sdk import Capability, Plugin


@pytest.fixture(autouse=True)
def _clean():
    plugins.reset()
    capabilities.forget()
    yield
    plugins.reset()
    capabilities.forget()


def _plugin():
    p = Plugin(id="probe", version="1")
    p.node(kind="grind", input_type="mpa/file", requires="mill",
           renditions=("ground",))(lambda step, item: None)
    p.readiness(lambda: [Capability(id="mill", ok=False, detail="no mill")])
    return p


# --- the declaration ---------------------------------------------------------

def test_a_node_that_needs_nothing_writes_no_field():
    """Every optional field is emitted only when set: one that always appeared
    would move the digest of every already-deployed manifest, and the host
    refuses a manifest that moved under an unchanged version."""
    quiet = Plugin(id="probe", version="1")
    quiet.node(kind="grind", input_type="mpa/file")(lambda step, item: None)
    entry = quiet.manifest()["analysis"]["nodes"][0]
    assert "requires" not in entry
    plugins.enable(plugins.parse(quiet.manifest()))
    assert node_types.get("probe:grind").requires == ""


def test_the_host_namespaces_it_like_everything_else():
    """The plugin says `mill`; what is stored is `probe/mill` — the same
    prefixing a kind, a content type and a reported capability get, and the
    reason the two halves meet without either side spelling the other's."""
    manifest = plugins.parse(_plugin().manifest())
    plugins.enable(manifest)
    assert node_types.get("probe:grind").requires == "probe/mill"
    assert plugins.capability_id("probe", "mill") == "probe/mill"


# --- what the scheduler does with it -----------------------------------------

def test_nobody_asked_does_not_hold_work_back():
    """A requirement nobody knows how to check is not evidence of anything.
    Holding every file back because a plugin has not been polled yet would make
    a slow status route into a stopped pipeline."""
    plugins.enable(plugins.parse(_plugin().manifest()))
    assert capabilities.available("probe/mill") is True


def test_a_reported_absence_holds_the_step_and_only_that_step():
    plugins.enable(plugins.parse(_plugin().manifest()))
    plugins.set_readiness("probe", _plugin().ready())
    capabilities.forget()
    assert capabilities.available("probe/mill") is False
    # …and says nothing about anything else. A missing binary is not a broken
    # plugin: the nodes that do not need it keep running.
    assert capabilities.available("probe/other") is True


def test_a_verdict_does_not_outlive_the_service_that_gave_it():
    """`set_readiness(None)` is "could not be asked", which is a third state.
    Keeping the last answer would make a restart indistinguishable from a
    binary that has been removed, and only one of those should stop work."""
    plugins.enable(plugins.parse(_plugin().manifest()))
    plugins.set_readiness("probe", _plugin().ready())
    capabilities.forget()
    assert capabilities.available("probe/mill") is False
    plugins.set_readiness("probe", None)
    capabilities.forget()
    assert capabilities.available("probe/mill") is True


# --- the step that moved -----------------------------------------------------

def test_ocr_is_the_pdf_plugins_and_names_what_it_needs():
    testing.enable_pdf_plugin()
    assert "ocr.tesseract" not in node_types.NODE_TYPES
    nt = node_types.get("pdf:searchable")
    assert nt.input_type == "mpa/file"
    assert nt.requires == "pdf/tesseract"
    # WHICH whole-file form it makes, not merely that it makes one. The seed
    # graph needs the word to find the step at all.
    assert "searchable" in nt.renditions
    assert node_types.writes_rendition(nt)


def test_the_engine_needs_nothing_installed_any_more():
    """One built-in kind needed a binary and it was one format's. Now none do,
    and `capabilities` is purely the door a plugin's answers come in through."""
    assert not [k for k, nt in node_types.NODE_TYPES.items()
                if nt.requires and not nt.plugin]
