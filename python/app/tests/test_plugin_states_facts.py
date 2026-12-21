"""The two ends of "a plugin says what it knows about a file", held together.

A plugin writes its manifest with `mpa_plugin_sdk` and the host reads it with
`mpa_corpus.plugins`, and the two may not import each other. So the agreement
has to be checked somewhere that can see both, or it drifts the way a contract
with a reader and no writer already had: the host has read `analysis.fields`
since stage 8, the SDK never emitted the key, and nothing was red.

What this asserts is the whole round trip of one fact — declared in a manifest
the SDK produced, accepted by the host, namespaced by the host, and readable
back out of the field registry under the name the host gave it.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, fields, nodes as node_types, plugins as contract
from mpa_plugin_sdk import Plugin, Result


def build() -> Plugin:
    plugin = Plugin(id="docx", version="2026-08-24.1", name={"de": "Word"})
    plugin.content_type(id="section", parent="mpa/file",
                        locator={"index": "int"}, label={"de": "Abschnitt {index}"})
    plugin.file_type(media_type="application/vnd.openxmlformats-officedocument"
                     ".wordprocessingml.document",
                     extensions=(".docx",), subdivides="section")
    plugin.field("author", name={"de": "Verfasser", "en-US": "Author"},
                 facet=True)
    plugin.field("revision", type="int")

    @plugin.node(kind="properties", input_type="mpa/file", attributes=True)
    def properties(step, item):
        return Result(attributes={"author": "M. Muster", "revision": 4})

    return plugin


@pytest.fixture()
def enabled():
    contract.enable(contract.parse(build().manifest()))
    try:
        yield
    finally:
        contract.reset()
        content.reset()


def test_a_manifest_the_sdk_wrote_is_one_the_host_accepts(enabled):
    """The half that had no writer. Everything below is downstream of this
    call not raising."""
    assert "docx" in contract.enabled()


def test_the_host_prefixes_the_namespace_the_plugin_left_off(enabled):
    """`author` in the manifest, `docx/author` in the registry — the same move
    a kind and a content type make, and the one that stops a plugin from
    claiming `doc_type`, which is a column the search ladder filters on."""
    assert "docx/author" in fields.FIELDS
    assert "author" not in fields.FIELDS
    assert fields.FIELDS["docx/author"].name["de"] == "Verfasser"
    assert fields.FIELDS["docx/author"].facet is True
    assert fields.FIELDS["docx/revision"].type == "int"
    # And it carries who contributed it, the same marker a node kind gets.
    assert fields.FIELDS["docx/author"].plugin == "docx@2026-08-24.1"


def test_a_plugin_field_may_not_take_a_column_on_files(enabled):
    """The columns are the host's. A plugin writing into one would be writing
    into the search ladder on two dialects."""
    assert fields.FIELDS["docx/author"].column == ""


def test_the_node_is_a_writer_the_projection_can_find(enabled):
    """`work.attribute_steps` reads `writes_attributes` off the node TYPE to
    decide whose word beats whose, before the step has ever run. Without the
    flag surviving the manifest, a plugin's statement would be rows nothing
    reads and nothing invalidates."""
    nt = node_types.get("docx:properties")
    assert nt.writes_attributes is True
    assert any(w.what == node_types.W_ATTRIBUTES for w in nt.writes)


def test_the_plugin_and_the_host_agree_on_what_a_field_type_is():
    """Two lists again, and a drift would be silent in the worst direction: the
    SDK would let an author declare a type the host then refuses at enable
    time, on somebody else's deployment."""
    plugin = Plugin(id="x", version="1")
    for kind in fields.FIELD_TYPES:
        plugin.field(f"f_{kind}", type=kind)
    assert len(plugin.manifest()["analysis"]["fields"]) == len(fields.FIELD_TYPES)
