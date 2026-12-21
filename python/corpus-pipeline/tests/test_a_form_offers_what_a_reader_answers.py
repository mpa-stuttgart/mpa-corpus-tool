"""A cell the form draws must be a cell some reader understands.

`nodes.LIST_CELLS` says what a column of a list-shaped parameter HOLDS, and
that declaration is the only thing standing between an operator and a text box:
before it, "does this field belong in the filter bar" was answered by typing
the word `yes`, and a comparison was answered by typing `==` and hoping. A
dropdown is worth having only while its options are the ones the reader on the
other end acts on, so the two are held together here rather than kept in
agreement by hand.
"""
from __future__ import annotations

import pytest

from mpa_corpus import fields, nodes
from mpa_corpus.executors import attributes as attribute_ops
from mpa_corpus.runner import _rule_matches


def _cells(param_type: str) -> dict[str, nodes.Cell]:
    return nodes.LIST_CELLS[param_type]


def test_every_declared_cell_names_a_column_of_its_table():
    for param_type, cells in nodes.LIST_CELLS.items():
        columns = nodes.LIST_COLUMNS[param_type]
        for column in cells:
            assert column in columns, f"{param_type}.{column}"


def test_a_select_cell_offers_something_and_a_bool_offers_nothing():
    for param_type, cells in nodes.LIST_CELLS.items():
        for column, cell in cells.items():
            where = f"{param_type}.{column}"
            assert cell.type in ("string", "text", "bool", "select"), where
            if cell.type == "select":
                assert cell.options, where
            else:
                assert not cell.options, where


def test_the_field_cells_offer_exactly_what_a_declaration_accepts():
    # A seventh type in the dropdown would be one `from_rows` turns back into
    # `string` without saying so.
    assert _cells("fields")["type"].options == fields.FIELD_TYPES
    assert _cells("ask")["type"].options == fields.FIELD_TYPES
    assert _cells("fields")["display"].options == fields.DISPLAY_ROLES


@pytest.mark.parametrize("op", nodes.DERIVE_OPS)
def test_every_offered_derivation_is_one_the_executor_applies(op):
    assert op in attribute_ops.DERIVE_OPS


@pytest.mark.parametrize(("op", "value", "target", "expected"), [
    ("==", "a", "a", True), ("==", "a", "b", False),
    ("!=", "a", "b", True), ("!=", "a", "a", False),
    (">", 2, 1, True), (">", 1, 2, False),
    (">=", 1, 1, True), (">=", 0, 1, False),
    ("<", 1, 2, True), ("<", 2, 1, False),
    ("<=", 1, 1, True), ("<=", 2, 1, False),
])
def test_every_offered_comparison_is_one_the_runner_answers(
        op, value, target, expected):
    assert op in nodes.RULE_OPS
    rule = {"field": "x", "op": op, "value": target}
    assert _rule_matches(rule, {"x": value}) is expected


def test_the_offered_comparisons_are_all_of_them():
    # Anything the runner does not recognise falls back to equality, so an
    # operator offered an unlisted one would get a rule that quietly means
    # something else.
    assert _rule_matches({"field": "x", "op": "~=", "value": "b"},
                         {"x": "a"}) is False
    assert _rule_matches({"field": "x", "op": "~=", "value": "a"},
                         {"x": "a"}) is True


def test_a_boolean_cell_reads_the_same_written_either_way():
    # The form writes a real boolean; a graph saved before it says `"yes"`.
    def facet(value):
        rows = [{"id": "x", "type": "string", "facet": value}]
        return fields.from_rows(rows)[0].facet

    assert facet(True) is True
    assert facet("yes") is True
    assert facet(False) is False
    assert facet("") is False
    assert facet("no") is False


def test_every_parameter_folds_into_a_section_the_form_has_a_name_for():
    for spec in nodes.schema_json():
        for name, param in spec["params"].items():
            assert param["section"] in nodes.PARAM_SECTIONS, \
                f"{spec['kind']}.{name}"


def test_the_sampler_is_the_fold_and_the_two_budgets_are_not():
    params = {p["kind"]: p["params"] for p in nodes.schema_json()}["llm.extract"]
    folded = {n for n, p in params.items() if p["section"] == nodes.S_SAMPLER}
    assert folded == {"temperature", "top_p", "top_k", "min_p",
                      "repeat_penalty", "repeat_last_n", "presence_penalty"}
    # The two an operator reaches for when a prompt no longer fits or an answer
    # comes back cut off stay in the open.
    assert params["num_ctx"]["section"] == ""
    assert params["max_tokens"]["section"] == ""
