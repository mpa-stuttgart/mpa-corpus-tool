"""Every package of the repository names the licence the repository is under.

One licence for the whole tree, in `LICENSE` at the root: Apache-2.0. A
package that names none is read as all rights reserved by whoever packages it
(npm's `UNLICENSED` says exactly that), and one that names
another contradicts the root. The dependency side of the same promise is
`test_no_dependency_is_copyleft.py`.
"""
from __future__ import annotations

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LICENCE = "Apache-2.0"


def _manifests() -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    for path in sorted(ROOT.glob("python/*/pyproject.toml")):
        found[str(path.relative_to(ROOT))] = (
            tomllib.loads(path.read_text())["project"].get("license"))
    for path in [ROOT / "js/package.json", *sorted(ROOT.glob("js/*/package.json")),
                 ROOT / "docs/package.json"]:
        found[str(path.relative_to(ROOT))] = json.loads(path.read_text()).get("license")
    for path in sorted(ROOT.glob("rust/*/Cargo.toml")):
        found[str(path.relative_to(ROOT))] = (
            tomllib.loads(path.read_text())["package"].get("license"))
    return found


def test_the_root_carries_the_licence_text():
    text = (ROOT / "LICENSE").read_text()
    assert "Apache License" in text and "Version 2.0, January 2004" in text
    assert "END OF TERMS AND CONDITIONS" in text
    notice = (ROOT / "NOTICE").read_text()
    assert "Copyright" in notice and "The MPA-Corpus contributors" in notice


def test_every_package_names_the_licence():
    manifests = _manifests()
    assert len(manifests) > 10, "the guard found no manifests"
    wrong = {path: licence for path, licence in manifests.items()
             if licence != LICENCE}
    assert not wrong, f"packages that do not name {LICENCE}: {wrong}"
