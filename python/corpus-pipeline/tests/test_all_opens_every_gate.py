"""`*` is what "analyse this completely" means, and it is not a level.

A person does not annotate a report with six names. They pick levels — each
one aspect, worded — and "everything" beside them, a wildcard rather than
today's list of names, so a step drawn later with a new aspect is included
without anybody re-annotating a thing.

Two edges worth pinning: `*` opens every gate that CAN be opened, and a gate
nothing can open (`[]`) stays shut; and a level whose aspect no step serves is
not offered, because it would read as analysis that never happens.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import aspects
from mpa_corpus import graph as pipelines
from mpa_corpus.testing import seed_document


@pytest.fixture
def project(db):
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=1, name="Haupt.pdf")
    yield conn
    conn.close()


def _wanting(conn, gate) -> list[int]:
    clause, params = aspects.wanted_sql(gate, "f")
    return [int(r[0]) for r in conn.execute(
        f"SELECT id FROM files f WHERE 1 = 1{clause}", params)]


def test_all_opens_a_gate_it_does_not_name(project):
    conn = project
    conn.execute("UPDATE projects SET aspects = ? WHERE id = 1",
                 (json.dumps([aspects.ALL]),))
    aspects.resolve_project(conn, 1)
    assert _wanting(conn, frozenset({"figures"})) == [1]
    assert _wanting(conn, frozenset({"a-step-drawn-tomorrow"})) == [1]


def test_without_all_the_gate_asks_for_its_names(project):
    conn = project
    conn.execute("UPDATE projects SET aspects = ? WHERE id = 1",
                 (json.dumps(["text"]),))
    aspects.resolve_project(conn, 1)
    assert _wanting(conn, frozenset({"figures"})) == []
    assert _wanting(conn, frozenset({"text"})) == [1]


def test_a_gate_nothing_can_open_stays_shut():
    assert aspects.wants(frozenset({"figures"}), {aspects.ALL})
    assert not aspects.wants(frozenset(), {aspects.ALL})
    assert aspects.wants(aspects.ALWAYS, set())


def test_a_level_is_offered_only_when_the_graph_serves_it():
    defined = ({"id": "text"}, {"id": "figures"})
    offered = aspects.levels(defined, {"text"})
    assert [lv["id"] for lv in offered] == ["text"]


def test_the_seed_levels_are_the_tiers_and_everything_is_none_of_them():
    assert [lv["id"] for lv in pipelines.SEED_LEVELS] == list(pipelines.TIERS)
    assert aspects.ALL not in {lv["id"] for lv in pipelines.SEED_LEVELS}


def test_every_seed_level_says_what_it_is_in_both_languages():
    for level in pipelines.SEED_LEVELS:
        for key in aspects.LABEL_KEYS:
            assert level[key].strip(), (level["id"], key)


def test_a_higher_tier_runs_everything_a_lower_one_does(db):
    """The order is not in the engine; it is in the annotations. Every gate
    that a lower tier opens has to be opened by every tier above it, or a
    report set to `full` would silently miss what `minimal` computes."""
    conn = db.connect()
    try:
        pipelines.ensure_seeded(conn)
        pipeline = pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])
        above = {pipelines.TIER_MINIMAL: {pipelines.TIER_MINIMAL_PLUS,
                                          pipelines.TIER_STANDARD, pipelines.TIER_FULL},
                 pipelines.TIER_MINIMAL_PLUS: {pipelines.TIER_STANDARD, pipelines.TIER_FULL},
                 pipelines.TIER_STANDARD: {pipelines.TIER_FULL}}
        checked = 0
        for node in pipeline["nodes"]:
            for channel in ("text", "vector"):
                for gate in aspects.gates_for(pipeline, node, channel):
                    for tier, higher in above.items():
                        if tier in gate:
                            assert higher <= set(gate), (node["node_id"], gate)
                            checked += 1
        assert checked, "the seed annotates nothing with a tier"
    finally:
        conn.close()


def test_tiers_read_as_a_scale_and_the_rest_alphabetically():
    assert pipelines.aspect_order(["full", "zeta", "minimal", "alpha", "standard",
                                   "minimal-plus"]) \
        == ["minimal", "minimal-plus", "standard", "full", "alpha", "zeta"]
