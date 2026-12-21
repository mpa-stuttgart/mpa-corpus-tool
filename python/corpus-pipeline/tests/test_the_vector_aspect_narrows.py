"""The vector aspect narrows the text one; it is not a gate of its own.

`store.item` writes two channels under ONE step key — the published text through
`_projection_sql`, the vector through `_vector_pending_sql` — and the vector half
is a parameter rather than a second node on purpose ("A step publishes an item
— text and vector"). So its aspects are keyed by channel, with the
vocabulary that already names those three things (`exclusions.CHANNELS`).

The relationship between the two channels is the part that makes it behave the
way a person means:

    text published:  the node's base gate matches the file
    vector computed: the base gate matches AND the vector channel's does

Three reasons. Embedding without publishing does not exist ("publish first,
then embed"), so an independent gate would let somebody
select a combination that yields no corpus; as a narrowing it cannot be said at
all. It is the shape the node already has — `_embeddable_clause` narrows the
vector half with `min_chars` and leaves the publish alone. And because the vector
is a subset, everything upstream inherits exactly one gate instead of having to
answer whether it should run for an embedding whose text is not published.
"""
from __future__ import annotations

import pytest

from mpa_corpus import aspects, content, exclusions, graph as pipelines, work
from mpa_corpus.testing import seed_document


PUBLISH = "publish"


def _pipeline(conn, node_aspects):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
        {"node_id": PUBLISH, "kind": "store.item",
         "params": {"embed": True, "model": "embed-test", "min_chars": 0},
         "aspects": node_aspects},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": PUBLISH,
         "to_port": "text"},
    ]
    created = pipelines.create(conn, "Publish", nodes, edges)
    return pipelines.get_pipeline(conn, created["id"])


def _node(pipeline):
    return next(n for n in pipeline["nodes"] if n["node_id"] == PUBLISH)


def _grant(conn, *names):
    conn.execute("UPDATE files SET aspects = ? WHERE id = 1",
                 ('["' + '","'.join(names) + '"]' if names else None,))
    aspects.resolve_file(conn, 1)
    conn.commit()


@pytest.fixture
def report(db):
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=2, name="A.pdf")
    yield conn
    conn.close()


def _composed(conn, pipeline, text="Ein Text, lang genug für einen Vektor."):
    """Make the upstream merge have run: a reading per page, and the outcome row
    that makes the page ARRIVE at the projection. Without both there is nothing
    to publish and nothing to embed, and every assertion below would pass by
    finding an empty corpus."""
    from mpa_corpus import statements
    divide = next(n for n in pipeline["nodes"] if n["node_id"] == "divide")
    compose = next(n for n in pipeline["nodes"] if n["node_id"] == "compose")
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind, target_id,"
        " outcome, created_at) VALUES (?,?,1,'out','2026-09-13T00:00:00Z')",
        (divide["step_key"], content.target_kind(content.FILE)))
    for page in (101, 102):
        statements.put_reading(conn, content.PAGE, page,
                               compose["step_key"], text)
        conn.execute(
            "INSERT OR REPLACE INTO step_results (step_key, target_kind,"
            " target_id, outcome, created_at)"
            " VALUES (?,?,?,'out','2026-09-13T00:00:00Z')",
            (compose["step_key"], content.target_kind(content.PAGE), page))
    conn.commit()


def _vector_pending(conn, pipeline):
    built = work._vector_pending_sql(pipeline, _node(pipeline), content.PAGE)
    if built is None:
        return None
    sql, params = built
    return {r[0] for r in conn.execute(sql, params)}


def test_an_undeclared_vector_channel_follows_the_text(report):
    """Today's behaviour, and it must stay: a graph embeds what it publishes.
    Nobody has to say so, and nothing written before aspects existed changes."""
    conn = report
    pipeline = _pipeline(conn, ["text"])
    node = _node(pipeline)
    assert aspects.channel_gate(node, exclusions.VECTOR) == frozenset({"text"})
    _composed(conn, pipeline)

    _grant(conn)
    assert _vector_pending(conn, pipeline) == set()
    _grant(conn, "text")
    assert _vector_pending(conn, pipeline) == {101, 102}


def test_a_declared_vector_channel_narrows_it(report):
    """Publishing yes, embedding only where asked — a project that wants nothing
    but keyword search pays no embedder."""
    conn = report
    pipeline = _pipeline(conn, {"text": ["text"],
                               "vector": ["semantic-search"]})
    _composed(conn, pipeline)
    _grant(conn, "text")
    # The text half is owed...
    assert work.pending_count(conn, pipeline, _node(pipeline)) > 0
    # ...and the vector half is not.
    assert _vector_pending(conn, pipeline) == set()

    _grant(conn, "text", "semantic-search")
    assert _vector_pending(conn, pipeline) == {101, 102}


def test_the_vector_aspect_alone_embeds_nothing(report):
    """The combination that must not be expressible. Granting only the vector
    aspect publishes no text, so there is nothing to embed — and the narrowing is
    what makes that automatic rather than a rule somebody has to remember."""
    conn = report
    pipeline = _pipeline(conn, {"text": ["text"],
                               "vector": ["semantic-search"]})
    _composed(conn, pipeline)
    _grant(conn, "semantic-search")
    assert work.pending_count(conn, pipeline, _node(pipeline)) == 0
    assert _vector_pending(conn, pipeline) == set()


def test_the_node_s_own_gate_is_the_union_so_upstream_inherits_once(report):
    """Upstream feeds both channels, so it inherits ONE answer. Without the
    union an ancestor would have to decide whether to run for an embedding whose
    text is not published — a question with no sensible answer."""
    conn = report
    pipeline = _pipeline(conn, {"text": ["text"],
                                "vector": ["semantic-search"]})
    gates = aspects.gates(pipeline["nodes"], pipeline["edges"])
    assert gates[PUBLISH] == frozenset({"text", "semantic-search"})
    assert gates["compose"] == frozenset({"text", "semantic-search"})


def test_a_channel_gate_never_widens_the_base(report):
    """Belt and braces on the narrowing: a vector channel naming something the
    base does not have must not let work through that the base holds back."""
    conn = report
    pipeline = _pipeline(conn, {"text": ["text"], "vector": ["andere"]})
    _composed(conn, pipeline)
    _grant(conn, "andere")
    # The base gate is closed for this file, so neither half is owed.
    assert work.pending_count(conn, pipeline, _node(pipeline)) == 0
    assert _vector_pending(conn, pipeline) == set()


def test_switching_the_vector_half_off_still_wins(report):
    """`embed: False` is the older, coarser switch and stays decisive — a node
    that embeds nothing has no vector pending set at all, whatever its aspects
    say."""
    conn = report
    nodes_off = {"text": ["text"], "vector": ["semantic-search"]}
    pipeline = _pipeline(conn, nodes_off)
    _composed(conn, pipeline)
    node = _node(pipeline)
    node["params"]["embed"] = False
    _grant(conn, "text", "semantic-search")
    assert _vector_pending(conn, pipeline) is None
