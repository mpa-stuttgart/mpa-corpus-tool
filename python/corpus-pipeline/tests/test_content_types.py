"""The content-type registry, and the one part of it that is stored data.

`target_kind` is written into every `step_results` row. The ids are new and
free; one value is not — `mpa/file` is the word that was already in the rows
before content types existed, and a file is still a row in `files`. Changing it
orphans every result row of that kind: the rows stay, the queries look for a
discriminator that is no longer written, and the pipeline rediscovers work it
has already done. Silently.

The other two gave their words up when their rows moved into `items`, where
the discriminator is matched against `items.type` — `figure` is not
`mpa/figure` and `page` is not `mpa/page`. Both moves re-keyed their result
rows as they moved them.

Same failure mode as `test_step_contract.py`, one level over: no exception, no
log line, just a corpus that reads as unprocessed.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, plugins, testing
from mpa_corpus import nodes as node_types

#: What `step_results.target_kind` holds. STORED DATA — see the module
#: docstring.
#: `mpa/figure` was in here and is not any more. It did not CHANGE — it left,
#: with the detection that made it, into the PDF plugin as `pdf/figure`
#: (2026-08-24). A type the engine no longer owns is not one
#: this test can freeze: what its discriminator is, is the plugin's
#: business.
GOLDEN_TARGET_KIND = {
    "mpa/file": "document",
    "mpa/page": "mpa/page",
}


def test_the_stored_discriminator_of_the_built_ins_never_moves():
    actual = {t.id: t.target_kind for t in content.all_types()}
    changed = {k: (v, actual.get(k)) for k, v in GOLDEN_TARGET_KIND.items()
               if actual.get(k) != v}
    assert not changed, (
        "target_kind changed for: "
        + ", ".join(f"{k} ({old} -> {new})" for k, (old, new) in changed.items())
        + ". Every step_results row of that kind carries the old word; a "
          "change here makes the derivation rediscover finished work.")


def test_a_new_type_stores_its_own_id():
    """Only the one with history deviates. Anything a plugin adds carries its
    id, so nobody has to invent a second name for a type they just declared."""
    content.register(content.ContentType(id="xlsx/sheet", parent=content.FILE))
    try:
        assert content.target_kind("xlsx/sheet") == "xlsx/sheet"
    finally:
        content.reset()


def test_the_types_the_node_catalogue_names_all_exist():
    """A node declaring a type nobody registered would derive work against a
    table lookup that raises — at scheduling time, in a worker thread.

    The FACETS are exempt and are the only exemption: each is a question, not a
    type — "whatever my predecessor produces, as long as it has a picture",
    "…as long as it is a subdivision of a file" — and the concrete type comes
    from the graph (`work.item_type`). Written as an explicit subtraction over
    the declared facets rather than as a filter over anything unregistered, so
    a genuine typo in a type id still fails here."""
    named = set()
    for nt in node_types.NODE_TYPES.values():
        named.add(nt.input_type)
        if nt.output_type:
            named.add(nt.output_type)
    named -= set(node_types.FACETS)
    missing = sorted(t for t in named if not content.known(t))
    assert not missing, f"node types name unregistered content types: {missing}"


def test_a_describing_kind_accepts_every_type_the_corpus_speaks_about():
    """The facet is resolved against the REGISTRY, so a type a plugin
    contributes is offered to the vision steps the moment it is enabled."""
    assert node_types.accepted_types("vision.describe") == [testing.FIGURE]
    content.register(content.ContentType(
        id="cam/photo", parent=content.FILE,
        visual=content.VISUAL_FILE))
    try:
        assert node_types.accepted_types("vision.describe") == [
            testing.FIGURE, "cam/photo"]
    finally:
        content.reset()


def test_a_page_can_be_drawn_and_is_not_a_subject():
    """The two questions the facet split separated (2026-08-24).

    A page CAN be drawn — that is how a reader shows one and how one gets
    visually embedded. It is not something the corpus says things about: a page
    is transcribed, and the drawing is how that happens. While `visual` meant
    both, giving a page a picture would have queued every page in the corpus
    for a description nobody asked for, so nobody could give it one."""
    assert content.is_visual(content.PAGE)
    assert not content.is_described(content.PAGE)

    assert content.PAGE in node_types.accepted_types("embed.visual")
    for kind in ("vision.describe", "llm.review", "llm.classify"):
        assert content.PAGE not in node_types.accepted_types(kind), kind

    # The projection and the text embedding take it, and they take a crop too:
    # they work on ANY item and ask nothing about pictures. That is the merge
    # of 2026-08-24 — a page and a crop are published and embedded by one node
    # each, and it was the `described` facet that used to keep them apart.
    for kind in ("store.item", "store.item"):
        assert content.PAGE in node_types.accepted_types(kind), kind


def test_a_plugin_may_declare_a_drawable_type_that_is_not_a_subject():
    """The split facet, from the manifest side.

    A plugin could only ever say `visual`, so a type that admitted to being
    drawable was thereby enrolled in `vision.describe` and `llm.review`. The
    engine could say otherwise about its own page and a plugin could not say it
    about anything — which meant a format whose parts are drawn in order to be
    READ had no way to declare that without also queueing every one of them for
    a description nobody asked for.
    """
    manifest = {
        "id": "xl", "contract": "1.0", "version": "1",
        "presentation": {"content_types": [
            {"id": "sheet", "parent": "mpa/file", "visual": "drawn",
             "described": False},
            {"id": "chart", "parent": "mpa/file", "visual": "drawn"},
        ]},
    }
    plugins.enable(plugins.parse(manifest))

    assert content.is_visual("xl/sheet") and content.is_visual("xl/chart")
    # Both are drawable, one is a subject.
    assert not content.is_described("xl/sheet")
    assert content.is_described("xl/chart")
    described = node_types.accepted_types("vision.describe")
    assert "xl/chart" in described and "xl/sheet" not in described
    # ...and both reach the step that only wants a picture.
    visual = node_types.accepted_types("embed.visual")
    assert "xl/sheet" in visual and "xl/chart" in visual


def test_the_hierarchy_reads_upwards():
    assert content.ancestors(testing.FIGURE) == [content.PAGE, content.FILE]
    assert content.ancestors(content.FILE) == []
    assert content.descends_from(testing.FIGURE, content.FILE)
    assert not content.descends_from(content.FILE, testing.FIGURE)


def test_a_cycle_is_broken_rather_than_followed():
    """A registry filled from manifests can contain one, and a walk that does
    not terminate is a worse failure than a short answer."""
    content.register(content.ContentType(id="a/one", parent="a/two"))
    content.register(content.ContentType(id="a/two", parent="a/one"))
    try:
        assert content.ancestors("a/one") == ["a/two"]
    finally:
        content.reset()


def test_an_unknown_type_says_what_it_knows():
    with pytest.raises(LookupError, match="mpa/page"):
        content.get("nope/nope")


# --- edges between types ------------------------------------------------------

def test_a_parent_child_boundary_is_connectable_in_both_directions():
    """The derivation knows how to cross one: a file's step waits for all its
    pages, a page's step waits for its file."""
    assert content.connectable(content.PAGE, content.FILE)
    assert content.connectable(content.FILE, content.PAGE)
    assert content.connectable(testing.FIGURE, content.PAGE)
    assert content.connectable(content.PAGE, content.PAGE)


def test_two_types_on_different_branches_cannot_be_connected():
    """The rule that only starts mattering once plugins add a second branch —
    and the reason it has to exist BEFORE they do: an edge that quietly never
    delivers an item is the hardest kind of broken graph to see."""
    content.register(content.ContentType(id="xlsx/sheet", parent=content.FILE))
    try:
        assert not content.connectable("xlsx/sheet", content.PAGE)
        assert not content.connectable(content.PAGE, "xlsx/sheet")
        # Both still reach the file they are parts of.
        assert content.connectable("xlsx/sheet", content.FILE)
    finally:
        content.reset()


def test_an_unregistered_type_is_not_a_second_complaint():
    """Whoever names an unknown type gets told that; connectability does not
    pile a second, more confusing message on top of it."""
    assert content.connectable("nope/nope", content.PAGE)


# --- Where an item sits, in words --------------------------------------------
#
# The label is a template over the locator's own fields, and the locator's shape
# belongs to the type. Everything below is a way for a third party's template to
# be wrong: the host is holding a data string from somebody else and rendering
# it into a list a person reads.

def sheet(label: dict) -> None:
    content.register(content.ContentType(
        id="xlsx/sheet", parent=content.FILE,
        locator={"sheet": "str"}, label=label))


def test_a_type_names_its_own_place():
    sheet({"de": "Blatt {sheet}", "en-US": "Sheet {sheet}"})
    try:
        assert content.render_locator("xlsx/sheet", {"sheet": "Zugversuch"},
                                      "de") == "Blatt Zugversuch"
        assert content.render_locator("xlsx/sheet", {"sheet": "Zugversuch"},
                                      "en-US") == "Sheet Zugversuch"
        # An unknown locale falls back rather than answering nothing: a citation
        # with no place at all is worse than one in the wrong language.
        assert content.render_locator("xlsx/sheet", {"sheet": "A"},
                                      "fr") == "Blatt A"
    finally:
        content.reset()


def test_a_builtin_is_rendered_by_its_own_template_like_any_other():
    """`mpa/page` carried no template until 2026-08-25, and its wording lived
    in the two places that showed a citation — the host's own `S.{n}` beside
    every hit, and the interface's catalogue. Those two disagreed with the
    "S. 7" `pdf/figure` has rendered for a crop on that same page since the
    crops became the plugin's, and neither could be reached by anything that
    did not already know a report is made of pages."""
    assert content.render_locator(content.PAGE, {"page_no": 7}, "de") == "S. 7"
    assert content.render_locator(content.PAGE, {"page_no": 7}, "en-US") == "p. 7"
    # The file itself has no place inside it and says so.
    assert content.render_locator(content.FILE, {}, "de") == ""


def test_a_template_missing_its_field_renders_nothing():
    """Half a label — "Blatt {sheet}" with the braces showing — is worse than
    none, and the caller has its own fallback for exactly this."""
    sheet({"de": "Blatt {sheet}"})
    try:
        assert content.render_locator("xlsx/sheet", {"page_no": 3}, "de") == ""
        assert content.render_locator("xlsx/sheet", None, "de") == ""
    finally:
        content.reset()


def test_a_template_that_is_not_a_template_does_not_raise():
    """It is a string out of somebody else's manifest, rendered while building
    a list of citations. It may not be able to take the list down."""
    sheet({"de": "Blatt {0} {"})
    try:
        assert content.render_locator("xlsx/sheet", {"sheet": "A"}, "de") == ""
    finally:
        content.reset()


def test_a_very_long_label_is_cut():
    """A plugin that returns a paragraph would push the report's name off the
    row — the citation is the plugin's to name, not the interface to take
    over."""
    sheet({"de": "B" * 500})
    try:
        assert len(content.render_locator("xlsx/sheet", {}, "de")) \
            == content.MAX_LABEL
    finally:
        content.reset()


def test_an_unknown_type_renders_nothing():
    assert content.render_locator("nope/nope", {"page_no": 1}) == ""
