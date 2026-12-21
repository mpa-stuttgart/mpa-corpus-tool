"""The boundary this package exists to test.

PDF support is the platform's own hardest file type, and the point of writing
it as a plugin is to find out whether the CONTRACT can carry it. That question
only has a meaning if this package is held to what a third party is held to —
so this reads the imports rather than trusting the docstring, because a comment
claiming a boundary is not a boundary.

A failure here is not a lint finding. It means PDF support reached for
something the contract does not offer, and that is exactly the discovery stage
6 exists to make: either the reach is unnecessary, or the contract is missing
something every plugin author will miss too.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "mpa_pdf_plugin"

#: What a plugin may import: the SDK, its own modules, the standard library
#: and its permissive PDF libraries — `pypdfium2` only in `engine.py` (below),
#: `pdfplumber` for tables, `pypdf` to write PDFs, Pillow for pixels.
#: Everything else is the host, whatever it is called today.
ALLOWED_ROOTS = {"mpa_plugin_sdk", "mpa_pdf_plugin",
                 "pypdfium2", "PIL", "pdfplumber", "pypdf"}
#: The host, and PyMuPDF (AGPL-3.0), which this plugin read through until
#: 2026-12-16: the repository is Apache-2.0, and nothing it links is AGPL.
FORBIDDEN_ROOTS = {"mpa_corpus", "backend", "fitz", "pymupdf"}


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
        f"{path.name} imports {sorted(reached & FORBIDDEN_ROOTS)} — PDF support"
        f" that needs the host is PDF support the contract cannot carry, and"
        f" PyMuPDF would make the plugin AGPL")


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


def test_only_the_engine_opens_pdfium():
    """PDFium is not thread-safe: every call goes through `engine`'s lock,
    and a second module importing pypdfium2 would call past it."""
    src = Path(__file__).resolve().parents[1] / "src" / "mpa_pdf_plugin"
    elsewhere = sorted(path.name for path in src.rglob("*.py")
                       if path.name != "engine.py"
                       and "pypdfium2" in _imports(path))
    assert elsewhere == [], f"pypdfium2 imported outside engine.py: {elsewhere}"
