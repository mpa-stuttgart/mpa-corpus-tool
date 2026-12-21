"""Every page of the docs site exists in both languages and is in the sidebar.

The site is one page tree in two languages: English at the root of `docs/`,
German under `docs/de/`, and one list of pages in `docs/.vitepress/config.mts`
that labels each page in both and builds both sidebars from it. A page written
in one language only builds without complaint and is simply missing from the
other half of the site, and a page left out of the list is reachable only by
a link; neither failure shows up anywhere but here.

This checks the tree, not the wording: that the two languages say the same
thing is the review's business (and for the generated pipeline pages,
`test_a_pipeline_page_reads_the_same_in_both_languages.py`).
"""
from __future__ import annotations

import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[3] / "docs"
SKIP = {"node_modules", ".vitepress"}


def _pages(root: Path) -> set[str]:
    out = set()
    for path in root.rglob("*.md"):
        rel = path.relative_to(root)
        if rel.parts[0] in SKIP or rel.name == "README.md":
            continue
        if root == DOCS and rel.parts[0] == "de":
            continue
        out.add(rel.as_posix())
    return out


def _listed() -> set[str]:
    """The pages the config lists, as file paths: `{dir}/{path}.md`, and the
    section's index for an empty path."""
    config = (DOCS / ".vitepress" / "config.mts").read_text("utf-8")
    listed = set()
    for section in re.finditer(r"dir: '([^']+)'.*?pages: \[(.*?)\]", config, re.S):
        directory, body = section.groups()
        for path in re.findall(r"path: '([^']*)'", body):
            listed.add(f"{directory}/{path or 'index'}.md")
    return listed


def test_the_pages_are_found_at_all():
    # A wrong root would make every assertion below vacuously true.
    assert len(_pages(DOCS)) > 20
    assert len(_listed()) > 20


def test_every_english_page_has_a_german_one():
    assert sorted(_pages(DOCS) - _pages(DOCS / "de")) == []


def test_every_german_page_has_an_english_one():
    assert sorted(_pages(DOCS / "de") - _pages(DOCS)) == []


def test_every_page_is_in_the_sidebar():
    pages = _pages(DOCS) - {"index.md"}       # the home page is not in a section
    assert sorted(pages - _listed()) == []
    assert sorted(_listed() - pages) == []


def test_every_page_is_labelled_in_both_languages():
    config = (DOCS / ".vitepress" / "config.mts").read_text("utf-8")
    entries = re.findall(r"\{ (?:path|dir): '[^']*',([^}]*)\}", config)
    assert entries
    unlabelled = [e for e in entries
                  if not re.search(r"\ben: '[^']+'", e)
                  or not re.search(r"\bde: '[^']+'", e)]
    assert unlabelled == []
