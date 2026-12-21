"""Every name the package imports from itself has to exist (2026-08-27).

The package split moved functions between modules, and one import it left
behind — `from mpa_corpus.llm import wait_service_ready` inside the paddle
executor — pointed at a name the new module did not have. Nothing noticed:
the import sits inside a function, so the package imported fine, every test
that stubs the executor passed, and in production the scheduler raised the
ImportError once a second for a week and never got past that step. The
analysis stood still without a single visible error.

This walks every module of the package, finds every `from mpa_corpus… import
name` — module level or nested in a function — and checks that the name
resolves. Cheap, and it turns that silence into a red test.
"""
from __future__ import annotations

import ast
import importlib
import pathlib

import mpa_corpus

SRC = pathlib.Path(mpa_corpus.__file__).parent


def _module_of(path: pathlib.Path) -> str:
    rel = path.relative_to(SRC.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _absolute(node: ast.ImportFrom, here: str) -> str | None:
    if node.level == 0:
        return node.module
    base = here.split(".")
    if not (SRC.parent / pathlib.Path(*base)).is_dir():
        base = base[:-1]                      # a module, not a package
    base = base[:len(base) - node.level + 1]
    return ".".join(base + ([node.module] if node.module else []))


def _resolves(module: str, name: str) -> bool:
    try:
        mod = importlib.import_module(module)
    except ImportError:
        return False
    if hasattr(mod, name):
        return True
    try:
        importlib.import_module(f"{module}.{name}")
        return True
    except ImportError:
        return False


def _package_imports():
    for path in sorted(SRC.rglob("*.py")):
        here = _module_of(path)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            module = _absolute(node, here)
            if not module or not module.startswith("mpa_corpus"):
                continue
            for alias in node.names:
                yield f"{path.relative_to(SRC)}:{node.lineno}", module, alias.name


def test_every_package_import_resolves():
    unresolved = [f"{where}: from {module} import {name}"
                  for where, module, name in _package_imports()
                  if name != "*" and not _resolves(module, name)]
    assert not unresolved, "\n".join(unresolved)


def test_the_guard_sees_the_nested_imports_too():
    """The import that slipped through sat inside a function — the walk has to
    reach those, or the guard guards nothing. The original culprit
    (`wait_service_ready`) left the package with the port split, so the
    sentinel is another function-level import that is expected to stay."""
    found = {(module, name) for _, module, name in _package_imports()}
    assert ("mpa_corpus.runner", "_SliceGuard") in found
