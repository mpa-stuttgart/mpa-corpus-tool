"""The boundary this package exists to keep.

Office support is the third format family written on the plugin contract, and
the first that divides three formats three ways from one manifest. If it had
to reach into `mpa_corpus` to do that, the contract would be one that only
carries formats shaped like a PDF. So this reads the imports rather than the
docstring, because a comment claiming a boundary is not a boundary.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "mpa_office_plugin"

#: What this plugin may import: the SDK, its three readers, the XML layer
#: under them, the raster library, its own modules, the standard library.
#: Everything else is the host, whatever it is called today.
ALLOWED_ROOTS = {"mpa_plugin_sdk", "mpa_office_plugin", "docx", "pptx",
                 "openpyxl", "lxml", "PIL"}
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
def test_office_support_reaches_for_nothing_of_the_hosts(path):
    reached = _imports(path)
    assert not (reached & FORBIDDEN_ROOTS), (
        f"{path.name} imports {sorted(reached & FORBIDDEN_ROOTS)} — office"
        f" support that needs the host is office support the contract cannot"
        f" carry")


@pytest.mark.parametrize("path", sorted(SRC.rglob("*.py")), ids=lambda p: p.name)
def test_office_support_reaches_for_nothing_surprising(path):
    third_party = {
        root for root in _imports(path)
        if root not in ALLOWED_ROOTS and root not in sys.stdlib_module_names
    }
    assert not third_party, (
        f"{path.name} imports {sorted(third_party)}; a plugin's dependencies"
        f" are its own, and every one of them is something a deployment has to"
        f" install beside the host")


def test_it_brings_no_model_of_its_own():
    """Dividing and finding pictures, and nothing that spends a model.

    The pictures are described by the platform's own `vision.describe`, on
    the strength of the types saying they have a picture. A plugin that brought
    its own describe step would fork the prompt the benchmark was built on."""
    from mpa_office_plugin import plugin

    nodes = plugin.manifest()["analysis"]["nodes"]
    assert sorted(n["kind"] for n in nodes) == [
        "section_figures", "sections", "sheets", "slide_figures", "slides"]
    assert not [n for n in nodes if n.get("model_param")]
