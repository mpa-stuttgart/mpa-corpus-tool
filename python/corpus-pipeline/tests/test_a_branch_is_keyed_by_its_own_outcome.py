"""A step below a file router is keyed by the outcome it hangs off, not by the
router's whole table (`mpa_corpus.file_routes`, 2026-10-28).

Until then a step folded in the router's key, which held every rule: teaching
a router `.ppt` re-keyed the PDF branch, and every step in it computed again
for nothing. For a branch to be keyed by its own values alone, which files it
receives must depend on them alone — so the rules are an exclusive table over
one fact of a file, with no order.
"""
from __future__ import annotations

from mpa_corpus import file_routes
from mpa_corpus import graph as pipelines

PDF = "application/pdf"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
PPT = "application/vnd.ms-powerpoint"


def _graph(rules):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "kind", "kind": "route.file", "params": {"rules": rules}},
        {"node_id": "pdf_names", "kind": "attr.regex", "params": {}},
        {"node_id": "deck_names", "kind": "attr.regex", "params": {}},
        {"node_id": "rest_names", "kind": "attr.regex", "params": {}},
        {"node_id": "pdf_more", "kind": "attr.lookup", "params": {}},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "kind", "to_port": "in"},
        {"from_node": "kind", "from_port": "pdf", "to_node": "pdf_names", "to_port": "in"},
        {"from_node": "kind", "from_port": "deck", "to_node": "deck_names", "to_port": "in"},
        {"from_node": "kind", "from_port": "other", "to_node": "rest_names", "to_port": "in"},
        {"from_node": "pdf_names", "from_port": "out", "to_node": "pdf_more", "to_port": "in"},
    ]
    return nodes, edges


def _rule(outcome, value, field="content_type"):
    return {"id": outcome, "field": field, "op": "==", "value": value}


BEFORE = [_rule("pdf", PDF), _rule("deck", PPTX)]


def test_a_new_value_rekeys_its_branch_and_other_and_nothing_else():
    before = pipelines.compute_keys(*_graph(BEFORE))
    after = pipelines.compute_keys(*_graph(BEFORE + [_rule("deck", PPT)]))
    moved = {n for n in after if after[n] != before[n]}
    # The router routes every file again; the deck branch receives .ppt now,
    # and `other` no longer does.
    assert moved == {"kind", "deck_names", "rest_names"}


def test_the_order_of_the_rules_is_no_change():
    forward = pipelines.compute_keys(*_graph(BEFORE))
    backward = pipelines.compute_keys(*_graph(list(reversed(BEFORE))))
    assert forward == backward


def test_a_graph_without_a_router_keys_as_it_always_did():
    nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "name", "kind": "attr.regex", "params": {}},
             {"node_id": "register", "kind": "attr.lookup", "params": {}}]
    edges = [{"from_node": "source", "from_port": "out", "to_node": "name", "to_port": "in"},
             {"from_node": "name", "from_port": "out", "to_node": "register", "to_port": "in"}]
    keys = pipelines.compute_keys(nodes, edges)
    source = pipelines.step_key("source.documents", {}, [])
    name = pipelines.step_key("attr.regex", {}, [source])
    assert keys == {"source": source, "name": name,
                    "register": pipelines.step_key("attr.lookup", {}, [name])}


def test_a_file_matches_one_value_whatever_its_case():
    routes = file_routes.table({"rules": [_rule("deck", "Application/VND.ms-PowerPoint"),
                                          _rule("pdf", PDF)]})
    assert routes.outcome_of({"content_type": PPT}) == "deck"
    assert routes.outcome_of({"content_type": "image/png"}) == "other"
    by_name = file_routes.table({"rules": [_rule("deck", "PPT", field="extension")]})
    assert by_name.outcome_of({"extension": ".ppt"}) == "deck"


def _problems(rules):
    nodes, edges = _graph(rules)
    return [p for p in pipelines.validate(nodes, edges) if p.startswith("kind:")]


def test_the_seeds_table_is_accepted():
    assert _problems(BEFORE) == []


def test_one_value_goes_to_one_outcome():
    assert any("not to pdf and deck" in p
               for p in _problems(BEFORE + [_rule("deck", PDF)]))


def test_a_router_routes_on_one_fact_by_equality():
    assert any("ONE fact" in p for p in _problems(
        BEFORE + [_rule("deck", ".ppt", field="extension")]))
    assert any("not on 'size'" in p for p in _problems(
        BEFORE + [{"id": "deck", "field": "size", "op": ">", "value": 10}]))
    assert any("equality only" in p for p in _problems(
        [{"id": "pdf", "field": "content_type", "op": "!=", "value": PDF},
         _rule("deck", PPTX)]))


def test_no_rule_sends_a_file_to_other():
    assert any("'other' is what no rule names" in p
               for p in _problems(BEFORE + [_rule("other", PPT)]))
