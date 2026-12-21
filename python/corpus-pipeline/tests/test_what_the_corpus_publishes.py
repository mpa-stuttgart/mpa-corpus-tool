"""`ANY_ITEM` means what the corpus PUBLISHES (2026-08-25) — inventory item 23.

Item 23 was written as "a step cannot say what it AGGREGATES", with
`text.compose` as the example: one text per PAGE out of that page's BLOCKS, a
step reading one level below the item it writes about. Measuring the graph
before changing anything showed the diagnosis was wrong. `*part` means "hangs
directly off the file" (`content.is_part`), which a block does not, so the walk
went past the block producer to the divider and `text.compose` typed as
`mpa/page` all along.

The three problems `validate` really reported came from one word elsewhere.
`ANY_ITEM` asked `content.is_item` — "is this something inside a file" — which
a layout block answers, because it is one. And `upstream_item_types` prefers a
MAKER over a node that merely works on a type. So a block producer between the
divider and the projection typed the PROJECTION as `pdf/block`:

  * `store.item` would publish the text of paragraphs nothing can retrieve,
  * the pages would never be published at all, and
  * the figure branch's own projection went ambiguous, because two item types
    now reached it.

The question those two steps have is not "is this an item" but "is this
something the corpus publishes". One word doing two jobs, the same split as
`visual` / `described`, one level up.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, nodes as node_types, work


@pytest.fixture(autouse=True)
def _clean():
    yield
    for kind in ("x.blocks", "x.divide"):
        node_types.NODE_TYPES.pop(kind, None)
    content.reset()


def _block_branch():
    """A file divided into sheets, and a producer of unindexable blocks under
    them — the shape the PDF plugin brings and any layout plugin will.

    Types and kinds of a stand-in plugin rather than the PDF plugin's: this
    suite is the ENGINE's, and it may not learn what a page is from a package
    it must not import."""
    content.register(content.ContentType(
        id="x/sheet", parent=content.FILE,
        name={"en-US": "Sheet"}, name_plural={"en-US": "Sheets"}))
    content.register(content.ContentType(
        id="x/block", parent="x/sheet", indexable=False, citable=False))
    divide = node_types.NodeType(
        kind="x.divide", group="ingest", input_type=content.FILE,
        output_type="x/sheet", completion=node_types.C_GENERIC)
    blocks = node_types.NodeType(
        kind="x.blocks", group="ingest", input_type="x/sheet",
        output_type="x/block", completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[divide.kind] = divide
    node_types.NODE_TYPES[blocks.kind] = blocks


def _n(node_id: str, kind: str) -> dict:
    return {"node_id": node_id, "kind": kind, "params": {}}


def _e(a: str, b: str, into: str = "in") -> dict:
    return {"from_node": a, "from_port": "out", "to_node": b, "to_port": into}


def _graph():
    nodes = [_n("src", "source.documents"), _n("divide", "x.divide"),
             _n("blocks", "x.blocks"), _n("project", "store.item")]
    edges = [_e("src", "divide"), _e("divide", "blocks"),
             _e("blocks", "project", into="text")]
    return {"nodes": nodes, "edges": edges}


def test_a_block_is_an_item_and_is_not_what_the_corpus_publishes():
    _block_branch()
    assert content.is_item("x/block")
    assert not content.is_indexed_item("x/block")
    # The page is both, and that is the difference the two words carry.
    assert content.is_item("x/sheet")
    assert content.is_indexed_item("x/sheet")


def test_the_projection_types_past_a_block_producer():
    """The regression this exists for: the maker nearest the projection makes
    blocks, and the projection is still about pages."""
    _block_branch()
    pipe = _graph()
    node = next(n for n in pipe["nodes"] if n["node_id"] == "project")
    assert work.item_type(pipe, node) == "x/sheet"


def test_the_embedding_types_past_it_too():
    """The vector half of the projection, which is the same node since the two
    were merged — so it cannot type differently from the text half, and that
    is one failure mode fewer rather than a test with nothing to say."""
    _block_branch()
    pipe = _graph()
    node = next(n for n in pipe["nodes"] if n["node_id"] == "project")
    assert work.item_type(pipe, node) == "x/sheet"


def test_a_graph_with_a_block_branch_validates():
    _block_branch()
    pipe = _graph()
    assert pipelines.validate(pipe["nodes"], pipe["edges"]) == []


def test_the_part_facet_was_never_the_problem():
    """`text.compose` declares `*part`, which is "hangs directly off the file".
    A block hangs off a page, so it never answered — the walk went past it to
    the divider, before this change and after it."""
    _block_branch()
    pipe = _graph()
    pipe["nodes"].append(_n("compose", "text.compose"))
    pipe["edges"].append(_e("blocks", "compose"))
    node = next(n for n in pipe["nodes"] if n["node_id"] == "compose")
    assert work.item_type(pipe, node) == "x/sheet"
