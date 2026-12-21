"""The tool is called MPA-Corpus (2026-11-30), and MPA everywhere (2026-10-15).

It was named after the one collection it started with; it now
searches all the MPA holdings. The first phase renamed what a person reads;
the second renamed what an operator and a developer read — environment
variables (`MPA_*`), the session cookie, the database file and the bucket.
No alias was kept:
the new deployment was a breaking change anyway (decision log "The tool is
called MPA everywhere").

So the old name may not come back into any tracked file: not into code,
configuration, tests or deployment, and — since the repository is published —
not into documentation either, the decision log and the READMEs included. The
history keeps how the tool got here; the tree says what it is. Only the git
remotes still carry the old name, and they are not part of the tree.

The display name that followed it went on 2026-11-30 for MPA-Corpus, the
name the paper uses and the repository already had, and on 2026-12-01 so did
everything that still spelled it: the Helm chart (`deploy/helm/mpa-corpus`),
its labels and the namespace in the instructions, the Python package
(`mpa-corpus-app`) and the MLflow experiment. The `MPA_*` variables,
the session cookie, the storage keys and `data/mpa.db` say MPA and stay.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

#: Built from parts so that this file does not have to exempt itself.
OLD = "vol" + "z"
NAME = re.compile(OLD, re.IGNORECASE)

#: Tracked files that may still say the old name, each with its reason. Empty:
#: there is no reason left.
ALLOWED: frozenset[str] = frozenset()


def _tracked() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True,
                             capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [p for p in out.decode("utf-8").split("\0") if p]


def _checked() -> list[str]:
    return [p for p in _tracked() if p not in ALLOWED]


def _mentions(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if NAME.search(line)]


def test_no_tracked_file_says_the_old_name():
    found = {}
    for path in _checked():
        file = ROOT / path
        if not file.is_file():
            continue                      # deleted in the working tree
        raw = file.read_bytes()
        if b"\0" in raw:
            continue                      # binary (icons, fonts)
        lines = _mentions(raw.decode("utf-8", errors="replace"))
        if lines:
            found[path] = lines
    assert found == {}


def test_no_tracked_file_is_named_after_the_old_tool():
    named = [p for p in _tracked()
             if NAME.search(p)]
    assert named == []


def test_the_display_name_is_mpa_corpus():
    de = (ROOT / "js/app/src/i18n/locales/de.ts").read_text(encoding="utf-8")
    en = (ROOT / "js/app/src/i18n/locales/en-US.ts").read_text(encoding="utf-8")
    assert 'title: "MPA-Corpus"' in de
    assert 'title: "MPA-Corpus"' in en
    assert "<title>MPA-Corpus</title>" in (ROOT / "js/app/index.html").read_text(
        encoding="utf-8")
    assert "title: 'MPA-Corpus'" in (ROOT / "docs/.vitepress/config.mts").read_text(
        encoding="utf-8")


#: The name before 2026-11-30, built from parts like `OLD`: the display name
#: and every slug of it (chart, package, experiment, app id).
FORMER = re.compile("mpa" + r"[-_. ]?" + "(rech" + "erche|rese" + "arch)", re.IGNORECASE)


def test_the_former_name_is_gone():
    found = {}
    for path in _tracked():
        file = ROOT / path
        if not file.is_file():
            continue
        raw = file.read_bytes()
        if b"\0" in raw:
            continue
        lines = [line.strip() for line in raw.decode("utf-8", errors="replace").splitlines()
                 if FORMER.search(line)]
        if lines:
            found[path] = lines
    assert found == {}


def test_no_tracked_file_is_named_after_the_former_name():
    assert [p for p in _tracked() if FORMER.search(p)] == []
