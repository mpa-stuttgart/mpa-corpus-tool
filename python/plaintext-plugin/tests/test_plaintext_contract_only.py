"""The boundary this package exists to keep.

The plain text plugin is the fourth format family written on the contract and
the first that needs nothing but the standard library to read its files. So
the guard is stricter than the others': not only no host (`mpa_corpus`,
`backend`), but no third-party import at all — a text file is read with
`codecs` and `re`, and a dependency that crept in is one more thing every
deployment installs beside the host for no reader's benefit.

It reads the imports rather than the docstring, because a comment claiming a
boundary is not a boundary.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "mpa_plaintext_plugin"

#: What this plugin may import: the SDK, its own modules, the standard library.
ALLOWED_ROOTS = {"mpa_plugin_sdk", "mpa_plaintext_plugin"}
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
        f"{path.name} imports {sorted(reached & FORBIDDEN_ROOTS)} — text"
        f" support that needs the host is text support the contract cannot"
        f" carry")


@pytest.mark.parametrize("path", sorted(SRC.rglob("*.py")), ids=lambda p: p.name)
def test_it_reads_text_with_the_standard_library(path):
    third_party = {
        root for root in _imports(path)
        if root not in ALLOWED_ROOTS and root not in sys.stdlib_module_names
    }
    assert not third_party, (
        f"{path.name} imports {sorted(third_party)}; this plugin reads text"
        f" files with the standard library, and a dependency is something"
        f" every deployment has to install beside the host")


def test_it_divides_and_spends_nothing():
    """One node, a DIVIDER: a file in, its sections out, no model spent and
    no analysis of its own. The sections' text is published, embedded and read
    by the platform's own steps; a describe step or a prompt here would be a
    fork of the platform's."""
    from mpa_plaintext_plugin import V_SECTIONS, plugin

    nodes = plugin.manifest()["analysis"]["nodes"]
    assert [n["kind"] for n in nodes] == ["sections"]
    [node] = nodes
    assert node["group"] == "ingest"
    assert node["input_type"] == "mpa/file"
    assert node["text"] is True
    assert not node.get("model_param")
    # Keyed by its own version, so a later step beside it does not recompute
    # every text file in the holdings.
    assert node["version"] == V_SECTIONS


def test_no_line_of_an_address_reads_as_a_part_number():
    """The host takes every `int` field of an address for a number a person
    says ("read me section 7", `content.numbered`). Only the section number
    is one; a section starting on line 7 is not section 7."""
    from mpa_plaintext_plugin import plugin

    [section] = plugin.manifest()["presentation"]["content_types"]
    ints = [k for k, v in section["locator"].items() if v == "int"]
    assert ints == ["section_no"]
