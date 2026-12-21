"""The analysis levels are a setting, not code.

A level IS an aspect: its id is the name steps are annotated with. What it
adds is what a person reads — a name and a description in both languages —
and where the picker offers it. An operator edits all of that at runtime
(`aspects.LEVELS_SETTING`). Until somebody does, the seed's apply
(`graph.SEED_LEVELS`) — and they keep applying through a release that changes
them, because nothing was copied.

What is refused is what would make the picker lie: one aspect listed twice, a
name no aspect could have, and the picker's own choices (`none`, `custom`,
`*`) as levels. "Everything" is never a level; every picker offers it itself.
"""
from __future__ import annotations

import pytest

from mpa_corpus import aspects
from mpa_corpus import graph as pipelines


def _level(level_id, name="Ein Name"):
    return {"id": level_id, "name_de": name, "name_en": ""}


def test_nobody_configured_anything_so_the_seed_applies(db):
    conn = db.connect()
    try:
        levels = aspects.configured_levels(conn, pipelines.SEED_LEVELS)
        assert [lv["id"] for lv in levels] == ["minimal", "minimal-plus", "standard", "full"]
        assert levels[3]["name_de"] == "Vollständig"
        assert "aspects" not in levels[0]
        assert not aspects.levels_customized(conn)
    finally:
        conn.close()


def test_an_operators_levels_replace_the_seed_in_their_order(db):
    conn = db.connect()
    try:
        aspects.store_levels(conn, [
            _level("full", "Alles, was teuer ist"),
            {"id": "minimal", "name_de": "Leicht", "name_en": "Light",
             "hint_de": "Nur Text.", "hint_en": "Text only."},
        ])
        levels = aspects.configured_levels(conn, pipelines.SEED_LEVELS)
        assert [lv["id"] for lv in levels] == ["full", "minimal"]
        assert levels[1]["hint_de"] == "Nur Text."
        assert aspects.levels_customized(conn)

        offered = aspects.levels(levels, {"minimal", "full"})
        assert [lv["id"] for lv in offered] == ["full", "minimal"]
        assert offered[1]["name_en"] == "Light"
    finally:
        conn.close()


def test_forgetting_them_brings_the_seed_back(db):
    conn = db.connect()
    try:
        aspects.store_levels(conn, [_level("minimal")])
        aspects.store_levels(conn, None)
        levels = aspects.configured_levels(conn, pipelines.SEED_LEVELS)
        assert [lv["id"] for lv in levels] == ["minimal", "minimal-plus", "standard", "full"]
        assert not aspects.levels_customized(conn)
    finally:
        conn.close()


def test_a_level_the_graph_cannot_serve_is_kept_but_not_offered(db):
    conn = db.connect()
    try:
        aspects.store_levels(conn, [_level("docx/tables")])
        levels = aspects.configured_levels(conn, pipelines.SEED_LEVELS)
        assert [lv["id"] for lv in levels] == ["docx/tables"]
        assert aspects.levels(levels, {"minimal"}) == []
    finally:
        conn.close()


def test_a_level_needs_no_name_of_its_own():
    [level] = aspects.clean_levels([{"id": "semantic-search"}])
    assert level == {"id": "semantic-search", "name_de": "", "name_en": "",
                     "hint_de": "", "hint_en": ""}


def test_what_it_was_said_to_stand_for_is_not_kept():
    [level] = aspects.clean_levels([{**_level("minimal"), "aspects": ["full"]}])
    assert "aspects" not in level


@pytest.mark.parametrize("bad", [
    [_level("a"), _level("a")],             # one aspect twice
    [_level("")],                           # no aspect at all
    [_level("custom")],                     # the picker's own
    [_level("none")],
    [_level("*")],                          # everything is not a level
    [_level("mit leerzeichen")],
    "not a list",
])
def test_what_would_make_the_picker_lie_is_refused(bad):
    with pytest.raises(ValueError):
        aspects.clean_levels(bad)
