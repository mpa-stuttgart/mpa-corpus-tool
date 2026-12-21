"""Nothing in the repository imports PyMuPDF (2026-12-16).

The repository is Apache-2.0, and nothing in it is AGPL. PyMuPDF (`fitz`,
`pymupdf`; AGPL-3.0 or a commercial licence) read every PDF of the PDF plugin
and every picture of the image plugin until 2026-12-16; PDFium (pypdfium2),
pdfplumber, pypdf, Pillow and resvg do that now, and the tests, fixtures and
tools build their PDFs with reportlab and pypdf.

`test_no_dependency_is_copyleft.py` keeps it out of the lock file; this keeps
it out of the source, where an `import fitz` in a test or a tool would work on
any machine that still has it installed and so pass unnoticed. It reads every
versioned Python file — plugins, engine, app, tests, tools — for an import,
and for the two calls that import by name (`pytest.importorskip`,
`importlib.import_module`), because a test that skips without PyMuPDF is a
test that still wants it.
"""
from __future__ import annotations

import ast
import subprocess
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

#: PyMuPDF's import names: the package, and the name it was imported by.
FORBIDDEN = {"fitz", "pymupdf"}
#: Calls that import the module named by their first argument.
IMPORTING_CALLS = {"importorskip", "import_module", "__import__"}


def _python_files() -> list[Path]:
    listed = subprocess.run(["git", "ls-files", "-z", "*.py"], cwd=ROOT,
                            capture_output=True, check=True).stdout
    return [ROOT / name for name in listed.decode().split("\0") if name]


def _called(node: ast.Call) -> str | None:
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else \
        func.id if isinstance(func, ast.Name) else None
    if name not in IMPORTING_CALLS or not node.args:
        return None
    first = node.args[0]
    return first.value if isinstance(first, ast.Constant) \
        and isinstance(first.value, str) else None


def imported(source: str) -> set[str]:
    """The root of every module `source` imports, by statement or by call."""
    roots: set[str] = set()
    with warnings.catch_warnings():     # another file's escape is not ours
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module \
                and not node.level:
            roots.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call) and (name := _called(node)):
            roots.add(name.split(".")[0])
    return roots


def test_no_versioned_python_file_imports_pymupdf():
    offenders = {}
    for path in _python_files():
        if path.exists():
            hits = imported(path.read_text(encoding="utf-8")) & FORBIDDEN
            if hits:
                offenders[str(path.relative_to(ROOT))] = sorted(hits)
    assert offenders == {}, (
        f"PyMuPDF (AGPL-3.0) imported in {offenders}: the repository is "
        "Apache-2.0 — read a PDF through `mpa_pdf_plugin.engine`, build one "
        "with reportlab or pypdf")


def test_the_guard_sees_every_way_in():
    for source in ("import fitz", "import pymupdf as p", "from fitz import x",
                   "pytest.importorskip('fitz')",
                   "importlib.import_module('pymupdf.utils')"):
        assert imported(source) & FORBIDDEN, source
    assert not imported("import pypdfium2\nfrom PIL import Image") & FORBIDDEN
    assert len(_python_files()) > 100
