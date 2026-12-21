"""The boundary this package exists to keep.

Standalone image support is the second thing written on the plugin contract,
and it is the first one written AFTER the contract grew a facet for it
(`content.ContentType.visual`, stage 9). That makes it the honest test of
whether the facet is usable from outside: if this package had to reach into
`mpa_corpus` to get its pictures in front of the vision steps, the facet would
be decoration and the steps would still be figure-only.

So this reads the imports rather than the docstring, because a comment claiming
a boundary is not a boundary. A failure here is not a lint finding — it means
image support reached for something the contract does not offer, and either the
reach is unnecessary or the contract is missing something every plugin author
will miss too.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "mpa_image_plugin"

#: What a plugin may import: the SDK, its raster libraries (Pillow, and resvg
#: for SVG), its own modules, the standard library. Everything else is the
#: host, whatever it is called today — or a library this plugin left behind:
#: `fitz` (PyMuPDF, AGPL-3.0) is not on the list since 2026-12-16, so it
#: cannot come back unnoticed.
ALLOWED_ROOTS = {"mpa_plugin_sdk", "mpa_image_plugin", "PIL", "resvg_py"}
FORBIDDEN_ROOTS = {"mpa_corpus", "backend"}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            roots.add(node.module.split(".")[0])
    return roots


@pytest.mark.parametrize("path", sorted(SRC.rglob("*.py")), ids=lambda p: p.name)
def test_the_plugin_reaches_for_nothing_of_the_hosts(path):
    reached = _imports(path)
    assert not (reached & FORBIDDEN_ROOTS), (
        f"{path.name} imports {sorted(reached & FORBIDDEN_ROOTS)} — image"
        f" support that needs the host is image support the contract cannot"
        f" carry")


@pytest.mark.parametrize("path", sorted(SRC.rglob("*.py")), ids=lambda p: p.name)
def test_it_reaches_for_nothing_surprising_either(path):
    import sys

    third_party = {
        root for root in _imports(path)
        if root not in ALLOWED_ROOTS and root not in sys.stdlib_module_names
    }
    assert not third_party, (
        f"{path.name} imports {sorted(third_party)}; a plugin's dependencies"
        f" are its own, and every one of them is something a deployment has to"
        f" install beside the host")


def test_it_contributes_no_analysis_of_its_own():
    """The claim the whole stage rests on.

    This plugin brings ingestion, presentation and drawing. It does NOT bring a
    describe step, an embedding or a prompt — those are the platform's, and
    they run on `image/picture` and `image/drawing` because the types say they
    have a picture, not because this package reimplemented them.

    Two nodes since 2026-10-12, and both are DIVIDERS: a file in, the one item
    it is out, no model spent. The drawing's words are read out of its markup,
    which is a text layer, not an analysis. If a node ever appears here that
    spends a model or works on anything but a file, that claim needs
    re-examining before the test is updated: a plugin that forks the
    description prompt is a plugin whose results the benchmark no longer
    describes.
    """
    from mpa_image_plugin import plugin

    nodes = plugin.manifest()["analysis"]["nodes"]
    assert sorted(n["kind"] for n in nodes) == ["drawing", "extract"]
    for node in nodes:
        assert node["group"] == "ingest", node["kind"]
        assert node["input_type"] == "mpa/file", node["kind"]
        assert not node.get("model_param"), node["kind"]
