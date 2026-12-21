"""A step that persists something has to declare it.

`NodeType.writes` is the answer to "what does this leave behind, and who gets
to read it" — the badge on the canvas, the never-projected warning, and the
question an operator asks before deleting a node. It is a DECLARATION beside
the code that does the writing, so the two can drift apart silently, and they
did: `W_PROJECT_NAME` sat on `attr.regex` (which reads the title) while
`_name_project` is called by `store.attributes` (which writes it), and
`store.attributes` never said it writes the `file_field_values` rows that every
filter and every facet in the product reads.

Neither is catchable by running a pipeline: the rows land, the search works,
and only the canvas lies. So this reads the executors instead — the doors
through which anything reaches the database — and asks the catalogue whether
the node owning that executor admits to using them.

It is deliberately about DOORS, not about tables. `mpa_corpus` has one place
per kind of thing where a row is written (`items.make`, `attributes.put`,
`statements.put`, `projection.put_item_text`, `visuals.store_vectors`), which
is what makes the question answerable at all — and a new door that nothing
maps here is the one blind spot, which is why `test_the_doors_are_still_there`
fails loudly rather than passing over a rename.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from mpa_corpus import nodes as node_types

RUNNER = (Path(node_types.__file__).parent / "runner.py")

#: What using this door means the node writes — one of these `W_*`, at any
#: tier. Several where the door is shared and the distinction is the node's:
#: a description and a plausibility check both go through `_save_description`,
#: and which of the two they are is exactly what `text` vs `statement` says.
DOORS: dict[str, tuple[str, ...]] = {
    "item_door.make(": (node_types.W_ITEMS,),
    "store.put(": (node_types.W_ATTRIBUTES,),
    "store.project(": (node_types.W_ATTRIBUTES,),
    # The extraction writes its attributes one module further in
    # (`executors/metadata.py`), so the door for it is the call that goes
    # there. A step's executor package counts as the step.
    "metadata.extract_one(": (node_types.W_ATTRIBUTES,),
    "_name_project(": (node_types.W_PROJECT_NAME,),
    "projection.put_item_text(": (node_types.W_TEXT,),
    "projection.rebuild_files(": (node_types.W_TEXT,),
    "visuals.store_vectors(": (node_types.W_VECTORS,
                               node_types.W_VISUAL_VECTORS),
    # The projection embeds what it just published, one helper further in.
    # Same reasoning as `metadata.extract_one(` above: the door for a step
    # that delegates is the call that goes there.
    "_embed_published(": (node_types.W_VECTORS,),
    "_save_description(": (node_types.W_TEXT, node_types.W_STATEMENT),
    "visuals.save_statement(": (node_types.W_TEXT, node_types.W_STATEMENT),
    "_write_page_text(": (node_types.W_TEXT,),
    "statements.put(": (node_types.W_TEXT, node_types.W_STATEMENT,
                        node_types.W_SEMANTICS),
}

_STRINGS = re.compile(r'""".*?"""|\'\'\'.*?\'\'\'|"[^"\n]*"|\'[^\'\n]*\'',
                      re.S)
_COMMENT = re.compile(r"#.*")


def _code_only(text: str) -> str:
    """Docstrings and comments name doors they do not use — `store.item`'s
    docstring says `store.page_text` twice, about the two nodes it replaced."""
    return _COMMENT.sub("", _STRINGS.sub('""', text))


def _bodies() -> dict[str, str]:
    """Each `@_executor("kind")` and its function — up to the first line back
    at column zero, which is the next thing in the file and not this step. Not
    "up to the next decorator": `_name_project` is defined between two
    executors, and reading it as part of `attr.lookup` would credit that step
    with a write it does not make. (Which is the same mistake, one level up,
    as the one this file was written for.)"""
    source = RUNNER.read_text(encoding="utf-8").split("\n")
    out = {}
    for i, line in enumerate(source):
        m = re.match(r'@_executor\("([^"]+)"\)', line)
        if not m:
            continue
        j = i + 2                      # past the decorator and the `def`
        while j < len(source) and (not source[j].strip()
                                   or source[j][:1].isspace()):
            j += 1
        out[m.group(1)] = _code_only("\n".join(source[i:j]))
    return out


BODIES = _bodies()


def test_the_doors_are_still_there():
    """A renamed door would make every case below vacuously true."""
    everything = _code_only(RUNNER.read_text(encoding="utf-8"))
    missing = [door for door in DOORS if door not in everything]
    assert not missing, (
        f"doors named here that runner.py no longer has: {missing} — either "
        "they moved and this map has to follow, or they are gone and the "
        "check they carried is gone with them")


def test_every_executor_belongs_to_a_kind():
    unknown = [kind for kind in BODIES if kind not in node_types.NODE_TYPES]
    assert not unknown, unknown


@pytest.mark.parametrize("kind", sorted(BODIES))
def test_a_step_declares_what_it_writes(kind):
    body = BODIES[kind]
    declared = {w.what for w in node_types.get(kind).writes}
    for door, allowed in DOORS.items():
        if door not in body:
            continue
        assert declared & set(allowed), (
            f"`{kind}` goes through `{door.rstrip('(')}` and declares "
            f"{sorted(declared) or 'nothing'} — one of {list(allowed)} "
            "belongs in its `writes`, or the node should not be writing there")


@pytest.mark.parametrize("kind", sorted(BODIES))
def test_a_step_does_not_claim_a_door_it_never_uses(kind):
    """The other direction, and the one that put the project name on the wrong
    node: a declaration nothing backs up is a badge for work done elsewhere."""
    body = BODIES[kind]
    used = {what for door, whats in DOORS.items() if door in body
            for what in whats}
    # Only the kinds this map can speak about. `graph`, `file_columns` and
    # `blocks` are written with plain SQL or by the host after a remote step
    # returns, and a door for them would be an invention.
    checkable = {node_types.W_ITEMS, node_types.W_ATTRIBUTES,
                 node_types.W_PROJECT_NAME, node_types.W_VECTORS,
                 node_types.W_VISUAL_VECTORS}
    nt = node_types.get(kind)
    if nt.revisable:
        # A review step's statement is what a PERSON endorsed, and it arrives
        # through the decision route rather than out of the executor — which
        # settles every subject with the provisional answer and deliberately
        # says nothing. So the declaration is true and no door in this file
        # can see it. `human.review` slipped past unnoticed only because
        # `W_TEXT` is not checkable here; `human.attributes` made it visible.
        return
    for write in nt.writes:
        if write.what in checkable:
            assert write.what in used, (
                f"`{kind}` declares `{write.what}` and never writes one — the "
                "step that does is where the declaration belongs")
