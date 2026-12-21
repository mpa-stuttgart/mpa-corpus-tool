"""What the manifest tells the host — checked against the host's own reading.

The plugin package may not import the host; its TESTS may, because the
question here is whether the host accepts what the plugin says and draws the
branches it should from it.
"""
from __future__ import annotations

import pytest

from mpa_office_plugin import DOC, DOCM, DOCX, PPT, PPTX, XLS, XLSX, plugin


def test_each_kind_of_file_is_divided_into_its_own_part():
    """Three kinds of Word file, one part: a `.docm` is a `.docx` with macros
    nobody runs, a `.doc` is read as the `.docx` it converts to — and a
    `.ppt` and an `.xls` likewise as their `.pptx` and `.xlsx`."""
    found = {f["content_type"]: f["subdivides"]
             for f in plugin.manifest()["presentation"]["file_types"]}
    assert found == {DOCX: "section", DOCM: "section", DOC: "section",
                     PPTX: "slide", PPT: "slide", XLSX: "sheet", XLS: "sheet"}


def test_the_parts_are_passages_and_the_figures_have_a_picture():
    types = {t["id"]: t for t in plugin.manifest()["presentation"]["content_types"]}
    for part in ("section", "slide", "sheet"):
        assert types[part]["parent"] == "mpa/file"
        assert "visual" not in types[part]
    assert types["slide_figure"]["parent"] == "slide"
    assert types["section_figure"]["parent"] == "section"
    assert types["slide_figure"]["visual"] == "drawn"
    assert types["section_figure"]["visual"] == "drawn"


def test_the_label_templates_render_the_locators_the_nodes_write():
    types = {t["id"]: t for t in plugin.manifest()["presentation"]["content_types"]}
    assert types["slide"]["label"]["de"].format(slide_no=4) == "Folie 4"
    assert types["sheet"]["label"]["de"].format(
        sheet_no=2, sheet="Zugversuche") == "Blatt Zugversuche"
    assert types["section"]["label"]["de"].format(section_no=3) == "Abschn. 3"


def test_the_host_accepts_the_manifest_and_seeds_a_branch_per_part():
    """The host's own reading of this manifest: it is enabled, and the seed
    graph finds a divider for each kind of file and a figure step for the two
    that have pictures — without a line in the engine naming any of them."""
    contract = pytest.importorskip("mpa_corpus.plugins")
    from mpa_corpus import content, nodes
    from mpa_corpus import graph as pipelines

    manifest = plugin.manifest()
    try:
        contract.enable(contract.parse(manifest))
        produced = {part: contract.produces(part) for part in
                    ("office/section", "office/slide", "office/sheet")}
        assert produced == {"office/section": "office:sections",
                            "office/slide": "office:slides",
                            "office/sheet": "office:sheets"}
        assert pipelines._picture_maker("office/slide") == "office:slide_figures"
        assert pipelines._picture_maker("office/section") == \
            "office:section_figures"
        assert pipelines._picture_maker("office/sheet") == ""
        assert content.is_passage("office/slide")
        assert not content.is_passage("office/slide_figure")
        graph_nodes, edges = pipelines._seed_graph("vlm", "llm", "embed")
        kinds = {n["kind"] for n in graph_nodes}
        assert {"office:sections", "office:slides", "office:sheets",
                "office:slide_figures", "office:section_figures"} <= kinds
        assert pipelines.validate(graph_nodes, edges) == []
        assert nodes.get("office:slides").output_type == "office/slide"
    finally:
        contract.disable("office")
