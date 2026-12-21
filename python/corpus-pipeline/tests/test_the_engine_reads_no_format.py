"""The engine opens no file of any kind (2026-08-25).

The target this architecture is measured against is one sentence: file support
is provided by a PLUGIN. The probe is whether full support for a new format —
docx, xlsx — could be added as a plugin only, and for three stages the answer
had one leftover: `pymupdf` was a dependency of `mpa_corpus`, because the
engine still read PDFs itself.

It read them in five places, and each went as the contract grew a place for it:

    the subdivision      pages out of a report        -> pdf:extract   (08-24)
    the crops            figures off a page           -> pdf:figures   (08-24)
    reading a page       a model looks at the raster  -> pdf:transcribe(08-24)
    the searchable copy  OCR over a scan              -> pdf:searchable(08-24)
    the layout           blocks with coordinates      -> pdf:blocks     (08-25)

What is left in the engine is what is TRUE OF EVERY FORMAT: which reading of an
item is live, what is known about a file, how items are found, what a model
says about a picture, and how the blocks of a part fold into a document graph.

This test is the guard. It reads the imports, like
`python/pdf-plugin/tests/test_contract_only.py` reads the plugin's — the same
check from the other side, and the two together are what the sentence above
means in code.
"""
from __future__ import annotations

import ast
import pathlib

import mpa_corpus

#: Modules no part of the engine may import. `fitz` is pymupdf's import name.
FORBIDDEN = {"fitz", "pymupdf", "PIL", "docx", "openpyxl", "pptx"}

ROOT = pathlib.Path(mpa_corpus.__file__).parent


def _imports(path: pathlib.Path) -> set[str]:
    # utf-8 and not the platform default: a module of this engine may carry
    # German in a docstring or a prompt, and cp1252 does not REFUSE those
    # bytes — it decodes them to something else. The imports would survive
    # that (they are ASCII), which is exactly what makes it worth naming.
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


def test_no_module_of_the_engine_imports_a_format_library():
    offenders = {}
    for path in sorted(ROOT.rglob("*.py")):
        hits = _imports(path) & FORBIDDEN
        if hits:
            offenders[str(path.relative_to(ROOT))] = sorted(hits)
    assert offenders == {}, (
        "the engine must open no file format itself — that is a plugin's job,"
        f" and these still do: {offenders}")


def test_the_package_declares_no_format_library():
    """The import guard above would pass on a dependency nobody imports yet,
    and a dependency is what a deployment INSTALLS. A host that indexes
    spreadsheets should not be pulling in a PDF library."""
    pyproject = (ROOT.parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    body = pyproject.split("dependencies = [", 1)[1].split("]", 1)[0]
    for name in FORBIDDEN:
        assert name.lower() not in body.lower(), name


def test_no_built_in_kind_reads_a_file_it_would_have_to_decode():
    """The other half, and the one that would fail first if a format crept
    back in: a step that READS THE SOURCE has to decode whatever the file is,
    so a built-in one is a built-in decoder by another name.

    Two are allowed and both are format-blind. `source.documents` enumerates
    and `store.*` project; what is asserted here is that nothing in the
    catalogue asks for a file's bytes.
    """
    from mpa_corpus import nodes as node_types

    readers = sorted(kind for kind, nt in node_types.NODE_TYPES.items()
                     if not nt.plugin and nt.reads_source)
    assert readers == [], readers
