"""No versioned file names an address of the house network or a colleague.

The repository is published beside a paper. What it may say is that it is a
tool of and for the MPA; what it may not say is where the tool runs in the
house (the private network of its cluster, the jump host, the registry, the
model orchestrator) or who said what on which day. Feedback in a
comment is dated, never attributed — the reason a decision was taken is the
substance, not the name of the person who asked for it.

No file is allowed to name the house network (2026-12-21): the in-house
cluster's values and the workflow of the house runner left the tree when the
repository moved to GitHub, where a tag builds and publishes the images
(`.github/workflows/release.yml`). Nor does any file name the in-house code
forge or the nodes of the house cluster.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

#: Built from parts so that this file does not have to exempt itself.
HOUSE_NET = re.compile(r"\b10\." + r"132\.\d{1,3}\.\d{1,3}\b")
COLLEAGUE = re.compile(r"\b" + "Ger" + r"rit\b", re.IGNORECASE)
HOUSE_FORGE = re.compile("git" + "ea", re.IGNORECASE)
HOUSE_NODES = re.compile(r"\b" + "sa" + r"ko\d*\b", re.IGNORECASE)


def _tracked() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True,
                             capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [p for p in out.decode("utf-8").split("\0") if p]


def _lines_matching(pattern: re.Pattern[str], allowed: set[str]) -> dict[str, list[str]]:
    found = {}
    for path in _tracked():
        if path in allowed:
            continue
        file = ROOT / path
        if not file.is_file():
            continue                      # deleted in the working tree
        raw = file.read_bytes()
        if b"\0" in raw:
            continue                      # binary (icons, fonts)
        text = raw.decode("utf-8", errors="replace")
        lines = [line.strip() for line in text.splitlines() if pattern.search(line)]
        if lines:
            found[path] = lines
    return found


def test_no_file_names_an_address_of_the_house_network():
    assert _lines_matching(HOUSE_NET, set()) == {}


def test_no_file_names_the_house_forge_or_its_nodes():
    assert [p for p in _tracked() if HOUSE_FORGE.search(p) or HOUSE_NODES.search(p)] == []
    assert _lines_matching(HOUSE_FORGE, set()) == {}
    assert _lines_matching(HOUSE_NODES, set()) == {}


def test_no_file_names_a_colleague():
    assert _lines_matching(COLLEAGUE, set()) == {}
