"""What a kind of file is divided into, said in the manifest.

`file_type` said what a file is CALLED and what it looks like; a node said what
it PRODUCES; and no declaration joined the two. So the host could not answer
"there are thirty files of this kind and no branch of this graph makes their
parts", and "a file is subdivided once" could only be enforced one file at a
time, at write time, after the graph had been published and started.

With the link the same question is answerable before a run — and where the
answer is provable it is a problem rather than a warning.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, plugins


def _manifest(plugin_id, media, part="sheet", parent="mpa/file", subdivides="sheet"):
    entry = {"content_type": media, "extensions": [f".{plugin_id}"]}
    if subdivides:
        entry["subdivides"] = subdivides
    return {
        "id": plugin_id, "contract": "1.0", "version": "1",
        "presentation": {
            "content_types": [{"id": part, "parent": parent,
                               "locator": {"n": "int"}}],
            "file_types": [entry],
        },
        "analysis": {"nodes": [
            {"kind": "read", "input_type": "mpa/file", "output_type": part,
             "outputs": ["out", "error"]}]},
    }


@pytest.fixture(autouse=True)
def _clean():
    """Both ends. This file is about who may CLAIM a kind of file, so it starts
    from nobody claiming one — including the stand-in the suite enables for
    everything else."""
    plugins.reset()
    content.reset()
    yield
    plugins.reset()
    content.reset()


def _n(node_id, kind, **params):
    return {"node_id": node_id, "kind": kind, "params": params or {}}


def _e(a, b, port="out"):
    return {"from_node": a, "from_port": port, "to_node": b, "to_port": "in"}


# --- what the manifest may say ------------------------------------------------

def test_a_plugin_says_what_its_kind_of_file_is_divided_into():
    plugins.enable(plugins.parse(_manifest("xl", "application/vnd.ms-excel")))

    assert plugins.subdivides("application/vnd.ms-excel") == "xl/sheet"
    # By extension too, for a file nobody sniffed — the same fallback
    # `claimant_of` makes, and for the same reason.
    assert plugins.subdivides("application/octet-stream", ".xl") == "xl/sheet"


def test_a_type_the_manifest_does_not_declare_is_refused():
    """Allowing a full id would let a plugin claim that ITS files are divided
    into somebody else's parts, and the two would disagree about who makes
    them."""
    bad = _manifest("xl", "application/vnd.ms-excel", subdivides="mpa/figure")
    with pytest.raises(plugins.ManifestError, match="not one"):
        plugins.parse(bad)


def test_a_given_up_type_may_be_claimed_only_for_the_files_it_divides():
    """`mpa/page` is a type the engine keeps the rows of and no longer makes
    (`content.ContentType.contributed`), so a manifest may name it in full —
    that is how the PDF plugin came to divide the corpus's reports without a
    row moving.

    It is bound to `application/pdf`, and this is the hole that binding closes:
    as a plain "anybody may claim this" flag, a spreadsheet plugin could
    declare that workbooks divide into report pages and write into the very
    table every citation of this corpus points at. The engine gave up MAKING
    the type, not what it means."""
    ok = _manifest("pdf", "application/pdf", subdivides="mpa/page")
    assert plugins.parse(ok).file_types[0]["subdivides"] == content.PAGE

    bad = _manifest("xl", "application/vnd.ms-excel", subdivides="mpa/page")
    with pytest.raises(plugins.ManifestError, match="what a application/pdf divides"):
        plugins.parse(bad)


def test_a_part_of_a_part_cannot_be_a_files_first_level():
    bad = _manifest("xl", "application/vnd.ms-excel", part="cell", parent="sheet",
                    subdivides="cell")
    bad["presentation"]["content_types"].append(
        {"id": "sheet", "parent": "mpa/file"})
    with pytest.raises(plugins.ManifestError, match="hangs off the file"):
        plugins.parse(bad)


def test_saying_nothing_stays_legal_and_changes_no_digest():
    """A manifest written before this field existed must load unchanged — the
    host refuses a manifest that moved under an unchanged version, so a field
    with a default would rekey every plugin already deployed."""
    quiet = _manifest("xl", "application/vnd.ms-excel", subdivides="")
    before = plugins.digest(quiet)
    manifest = plugins.parse(quiet)
    assert "subdivides" not in manifest.file_types[0]
    assert plugins.subdivides("application/vnd.ms-excel") == ""
    assert plugins.digest(quiet) == before


# --- what it lets the graph refuse --------------------------------------------

def test_a_second_plugin_claiming_the_same_kind_of_file_is_refused():
    """Not a graph somebody drew wrong — two answers to a question that has
    one. Left ambiguous, which of them applied would depend on the order of an
    environment variable."""
    plugins.enable(plugins.parse(_manifest("xl", "application/vnd.ms-excel")))

    rival = _manifest("tab", "application/vnd.ms-excel", part="grid",
                      subdivides="grid")
    with pytest.raises(plugins.ManifestError, match="subdivided once"):
        plugins.enable(plugins.parse(rival))


def test_two_ways_of_dividing_different_kinds_of_file_is_only_a_warning():
    """Two producers on different branches of a `route.file` are correct, and
    the graph cannot tell them from two on one branch — so it says so instead
    of refusing a graph that works."""
    plugins.enable(plugins.parse(_manifest("xl", "application/vnd.ms-excel")))
    plugins.enable(plugins.parse(_manifest("doc", "application/msword",
                                           part="chapter", subdivides="chapter")))

    nodes = [_n("src", "source.documents"), _n("a", "xl:read"), _n("b", "doc:read")]
    edges = [_e("src", "a"), _e("src", "b")]

    assert not [p for p in pipelines.validate(nodes, edges)
                if "subdivided once" in p]
    assert "two_subdivisions" in {w["code"] for w in pipelines.warnings(nodes, edges)}


def test_a_plugin_that_says_nothing_is_warned_about_and_not_refused():
    """Silence is not a claim. Refusing on it would make the field mandatory in
    everything but name, for a manifest that predates it."""
    plugins.enable(plugins.parse(_manifest("xl", "application/vnd.ms-excel",
                                           subdivides="")))
    plugins.enable(plugins.parse(_manifest("tab", "application/vnd.ms-excel",
                                           part="grid", subdivides="")))

    nodes = [_n("src", "source.documents"), _n("a", "xl:read"), _n("b", "tab:read")]
    edges = [_e("src", "a"), _e("src", "b")]

    assert not [p for p in pipelines.validate(nodes, edges)
                if "subdivided once" in p]
    assert "two_subdivisions" in {w["code"] for w in pipelines.warnings(nodes, edges)}


def test_what_a_kind_of_file_divides_into_has_one_source_now():
    """There used to be two answers here and they could differ.

    `subdivides()` said what the deployment DOES and `declared_subdivision()`
    what the manifests WANT, and the first won, because the index thread really
    did open every PDF and write its pages. That gap was the whole of the
    problem: a producer the graph could not see held the one subdivision slot
    for `application/pdf`, so the PDF plugin's claim on the file type it exists
    for was permanently a statement of intent.

    The thread is gone (2026-08-24), the engine divides nothing, and the two
    questions have one answer."""
    plugins.enable(plugins.parse(_manifest("pdf", "application/pdf",
                                           part="page", subdivides="page")))

    assert plugins.subdivides("application/pdf") == "pdf/page"
    assert plugins.declared_subdivision("application/pdf") == "pdf/page"


def test_two_manifests_cannot_disagree_so_a_graph_no_longer_can_either():
    """`validate` used to refuse a graph that divided reports a second way, and
    the check is gone with what made it necessary.

    It could only ever fire against a producer the graph could not see — the
    index thread, which opened every PDF and wrote its pages without being a
    node. Between manifests the case cannot arise: `enable` refuses a second
    plugin that divides a kind of file the first already divides differently,
    so there is one answer per kind of file before a graph is drawn.

    Two dividers of DIFFERENT kinds of file in one graph is what a corpus
    holding reports and spreadsheets looks like. That is correct, and all that
    is left is a warning, only where a `route.file` cannot prove them apart."""
    plugins.enable(plugins.parse(_manifest("pdf", "application/pdf",
                                           part="page", subdivides="page")))
    second = _manifest("other", "application/pdf", part="leaf",
                       subdivides="leaf")
    with pytest.raises(plugins.ManifestError, match="subdivided once"):
        plugins.enable(plugins.parse(second))
