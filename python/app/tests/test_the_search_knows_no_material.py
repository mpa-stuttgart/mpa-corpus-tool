"""The search knows no material (2026-11-30).

The synonym and material rings the search ladder expands a query with came
from one department: its joining processes, their abbreviations, the alloys
of its archive. They were Python literals in `backend/data/search/shared.py`,
which broke exactly here the rule that the core holds no knowledge of a
discipline. They are data now (`backend.data.search.rings`, shipped in
`seed/search_rings.json`, a group's own in `search_rings`), and the search
code names none of them.

  * no ring literal and none of the old names in `backend/data/search`;
  * the shipped rings still say what the literals said, so an installation
    searches as before until somebody edits them;
  * the roles keep their meaning: an input-only abbreviation triggers and is
    never added, a target is added and never triggers, a phrase never
    triggers a synonym ring, a material compares without separators.
"""
from __future__ import annotations

import re
from pathlib import Path

from backend.data.search import rings as R

SEARCH = Path(R.__file__).resolve().parent

#: What only the old literals held: designations, a process, their names.
OLD = re.compile(r"1\.4301|x5crni18-10|aisi\s*304|rührreibschweißen|reibrührschweißen"
                 r"|\bfsw\b|_SYNONYMS|_MATERIAL_RINGS|_INPUT_ONLY",
                 re.IGNORECASE)


def test_no_ring_literal_in_the_search_code():
    offenders = {}
    for path in SEARCH.rglob("*.py"):
        found = sorted({m.group(0) for m in OLD.finditer(path.read_text(encoding="utf-8"))})
        if found:
            offenders[str(path.relative_to(SEARCH))] = found
    assert offenders == {}


def test_the_shipped_rings_say_what_the_literals_said():
    c = R.compile_rings(R.seed())
    # A synonym ring, both ways, phrases as targets.
    assert {"reibruhrschweißen", "friction stir"} <= c.syn_f["fsw"]
    assert "fsw" in c.syn_f["ruhrreibschweißen"]
    # The index that keeps umlauts gets them as written.
    assert "rührreibschweißen" in c.syn_l["fsw"]
    # An input-only abbreviation triggers its targets and is never added.
    assert c.syn_f["rbs"] == {"reibschweißen", "friction welding"}
    assert not any("rbs" in v for v in c.syn_f.values())
    # A material ring, through every spelling.
    for typed in ("1.4301", "X5CrNi18-10", "AISI 304", "aisi304"):
        from backend.data.search.shared import _wnorm
        assert "v2a" in c.material[_wnorm(typed)]
    assert len(R.seed()) == 78


def test_the_roles_keep_their_meaning():
    c = R.compile_rings(R.check([
        {"kind": "synonym", "members": ["Alpha", "beta", "gamma delta"]},
        {"kind": "synonym", "members": [{"term": "ab", "role": "input"},
                                        {"term": "Ämter", "role": "target"},
                                        {"term": "epsilon", "role": "target"}]},
        {"kind": "material", "members": ["XY 12-3", "Zeta 9"]},
    ]))
    assert c.syn_f["alpha"] == {"beta", "gamma delta"}
    assert "gamma delta" not in c.syn_f        # a phrase is only a target
    assert c.syn_f["ab"] == {"amter", "epsilon"}
    assert c.syn_l["ab"] == {"ämter", "epsilon"}
    assert "amter" not in c.syn_f and "epsilon" not in c.syn_f
    assert c.material["xy123"] == {"zeta 9"} and c.material["zeta9"] == {"xy 12-3"}


def test_a_list_is_checked_before_it_is_stored():
    clean = R.check([{"kind": "synonym", "members": [" Foo ", "foo", "BAR"]},
                     {"kind": "synonym", "members": ["alone"]}])
    assert clean == [{"kind": "synonym", "members": [
        {"term": "foo", "role": "both"}, {"term": "bar", "role": "both"}]}]
    for bad in ({"kind": "synonym"}, [{"kind": "colour", "members": ["a", "b"]}],
                [{"kind": "synonym", "members": [{"term": "a", "role": "sometimes"}, "b"]}]):
        try:
            R.check(bad)
        except R.Invalid:
            continue
        raise AssertionError(bad)
