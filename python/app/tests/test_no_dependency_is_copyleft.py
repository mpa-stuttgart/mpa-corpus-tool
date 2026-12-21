"""No dependency is copyleft, except where an entry below says why (2026-12-16).

The repository is to be released under a permissive licence, and everything
linked into its programs has to allow that. This guard reads the three lock
files of the repository and the licence each locked package declares:

  * Python: `uv.lock`, the licence from the distribution's metadata
    (`License-Expression`, otherwise the `License ::` classifiers, otherwise
    the first line of `License`), read from the workspace environment or,
    for a package it does not hold (the deploy extras: psycopg, boto3,
    mlflow-tracing ...), from the unpacked wheel in uv's cache;
  * npm: `js/package-lock.json` and `docs/package-lock.json`, the `license`
    field npm writes for every package;
  * Rust: `rust/dir-agent/Cargo.lock`, the `license` field of each crate's
    `Cargo.toml` in `~/.cargo/registry/src`. A crate cargo never downloaded
    on this machine (`windows-*`, `objc2-*`, `r-efi`: other platforms) is not
    read; without a registry at all the Rust half is skipped.

Shipped or dev-only is told by the lock files themselves. Python: what the
members' `dependencies` and `optional-dependencies` reach is shipped (every
extra is installed in some image), what only the root's dependency groups and
the members' `dev-dependencies` reach is dev-only; markers are evaluated for
the platforms the images run on (Linux, x86_64 and aarch64). npm: an entry
with `"dev": true` is dev-only, everything else (`devOptional` included)
counts as shipped. Rust: everything in `Cargo.lock` is shipped; the agent has
no dev-dependencies.

The rule:

  * a permissive licence passes (MIT, BSD, Apache-2.0, ISC, PSF, ...);
  * a weak copyleft (LGPL, MPL, EPL, CDDL) passes only with an entry in
    `ALLOWED`, which says where the package is used and why that is fine;
  * a strong copyleft (GPL, AGPL, SSPL, EUPL, OSL) never passes in anything
    shipped; the only exception is a `pending` entry, for a package whose
    removal is under way;
  * an unreadable licence in anything shipped fails;
  * an SPDX `OR` is judged by its best alternative (we take that one), an
    `AND` by its worst part;
  * an entry that matches no locked package any more fails too, so that the
    list shrinks with the dependencies (PyMuPDF, AGPL-3.0, had a pending
    entry until it left `uv.lock` on 2026-12-16).

Separate programs in the images (Tesseract, LibreOffice, PostgreSQL with
pg_textsearch, busybox) are not linked and not checked here: `THIRD_PARTY_NOTICES.md`
lists them. Documentation: docs/develop/testing.md, "Licences".
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass, field
from functools import cache
from importlib import metadata
from pathlib import Path

import pytest
from packaging.markers import Marker

ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class Allowance:
    """One package (or a glob over a family of platform builds) whose licence
    is not permissive, with the reason it may stay."""
    ecosystem: str          # "python" | "npm" | "cargo"
    pattern: str            # package name, fnmatch glob allowed
    scope: str              # "shipped" | "build" (a tool of the build, marked
                            # prod by npm) | "dev" (must be dev-only in its lock)
    why: str
    pending: bool = False   # a strong copyleft on its way out


ALLOWED: tuple[Allowance, ...] = (
    # --- Python, shipped -------------------------------------------------
    Allowance("python", "psycopg", "shipped",
              "LGPL-3.0-only. The app's `postgres` extra (backend image). "
              "Imported as an unmodified, replaceable Python module."),
    Allowance("python", "psycopg-binary", "shipped",
              "LGPL-3.0-only, as psycopg. The wheel bundles libpq "
              "(PostgreSQL licence) and OpenSSL (Apache-2.0)."),
    Allowance("python", "psycopg-pool", "shipped",
              "LGPL-3.0-only, as psycopg (langgraph-checkpoint-postgres)."),
    Allowance("python", "ldap3", "shipped",
              "LGPL-3.0. Directory sign-in (services/directory.py), pure "
              "Python, unmodified."),
    Allowance("python", "certifi", "shipped",
              "MPL-2.0, file-level copyleft over a CA bundle, unmodified "
              "(requests, httpx)."),
    Allowance("python", "orjson", "shipped",
              "MPL-2.0 AND (Apache-2.0 OR MIT): file-level, unmodified "
              "(langgraph, langsmith)."),
    # --- npm ---------------------------------------------------------------
    Allowance("npm", "elkjs", "shipped",
              "EPL-2.0 OR GPL-3.0-or-later, used under the EPL-2.0 "
              "(file-level). The editor's auto-layout, a lazily loaded "
              "chunk of the browser bundle, unmodified."),
    Allowance("npm", "lightningcss", "build",
              "MPL-2.0. The CSS compiler of vite and @tailwindcss/vite, "
              "which the app lists under `dependencies`; runs at build "
              "time, nothing of it reaches the bundle."),
    Allowance("npm", "lightningcss-*", "build",
              "MPL-2.0, the platform binaries of lightningcss."),
    Allowance("npm", "axe-core", "dev",
              "MPL-2.0. Accessibility audits of the browser tests."),
)

# --- classifying a licence ---------------------------------------------------

STRONG = re.compile(
    r"(?<![a-z])A?GPL|Affero|(?<!Lesser )(?<!Library )General Public License"
    r"|SSPL|Server Side Public|EUPL|European Union Public|\bOSL-"
    r"|Open Software License|CC-BY-SA|Sleepycat", re.IGNORECASE)
WEAK = re.compile(
    r"LGPL|Lesser General|Library General|MPL|Mozilla Public|\bEPL"
    r"|Eclipse Public|CDDL|Common Development and Distribution"
    r"|\bCPL-|Common Public License", re.IGNORECASE)
PERMISSIVE = re.compile(
    r"MIT|BSD|Apache|ISC|PSF|Python Software Foundation|Python-2\.0|CNRI"
    r"|Unlicense|CC0|Public Domain|Zlib|BlueOak|BSL-1\.0|Boost Software"
    r"|HPND|Historical Permission|WTFPL|Unicode|CDLA-Permissive|X11"
    r"|PostgreSQL|Artistic-2\.0", re.IGNORECASE)
RANK = {"permissive": 0, "weak": 1, "unknown": 2, "strong": 3}


def _split_top(expr: str, op: str) -> list[str]:
    """`expr` split at `op` (` OR ` / ` AND `) outside parentheses."""
    parts, depth, start, i, upper = [], 0, 0, 0, expr.upper()
    while i < len(expr):
        depth += {"(": 1, ")": -1}.get(expr[i], 0)
        if depth == 0 and upper.startswith(op, i):
            parts.append(expr[start:i])
            start = i = i + len(op)
            continue
        i += 1
    return [*parts, expr[start:]]


def _enclosed(expr: str) -> bool:
    """Whether one pair of parentheses encloses all of `expr`."""
    depth = 0
    for i, ch in enumerate(expr):
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if depth == 0 and i < len(expr) - 1:
            return False
    return expr.startswith("(") and depth == 0


def classify(expr: str) -> str:
    """permissive | weak | strong | unknown, for an SPDX expression or the
    free text of a classifier. `OR`: the best alternative we can name (an
    unreadable one, such as "Artifex Commercial License" next to the AGPL,
    is no alternative we have), `AND`: the worst part."""
    expr = expr.strip()
    while _enclosed(expr):
        expr = expr[1:-1].strip()
    if not expr:
        return "unknown"
    if len(alternatives := _split_top(expr, " OR ")) > 1:
        kinds = {classify(a) for a in alternatives} - {"unknown"} \
            or {"unknown"}
        return min(kinds, key=RANK.__getitem__)
    if len(parts := _split_top(expr, " AND ")) > 1:
        return max((classify(p) for p in parts), key=RANK.__getitem__)
    for kind, pattern in (("strong", STRONG), ("weak", WEAK),
                          ("permissive", PERMISSIVE)):
        if pattern.search(expr):
            return kind
    return "unknown"


@dataclass
class Locked:
    ecosystem: str
    name: str
    version: str
    licence: str | None     # None: not readable here
    shipped: bool


# --- Python: uv.lock and the distributions' metadata --------------------------

TARGETS = [{"sys_platform": "linux", "platform_system": "Linux",
            "os_name": "posix", "platform_machine": machine, "extra": ""}
           for machine in ("x86_64", "aarch64")]


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _applies(dep: dict) -> bool:
    marker = dep.get("marker")
    return not marker or any(Marker(marker).evaluate(env) for env in TARGETS)


def _edges(deps: list[dict]) -> list[tuple[str, str]]:
    """`(package, extra)` for every entry that applies, "" = the package."""
    return [(d["name"], e) for d in deps if _applies(d)
            for e in ("", *d.get("extra", ()))]


def _deps_of(package: dict, extra: str, member: bool) -> list[dict]:
    optional = package.get("optional-dependencies", {})
    if extra:
        return optional.get(extra, [])
    deps = package.get("dependencies", [])
    return [*deps, *(d for ds in optional.values() for d in ds)] if member \
        else deps


def _reach(lock: dict, roots: list[dict], members: set[str]) -> set[str]:
    """Every package the dependency entries `roots` reach: markers for the
    image platforms, the extras each edge asks for, every extra of a
    member."""
    packages = {p["name"]: p for p in lock["package"]}
    seen: set[tuple[str, str]] = set()
    todo = _edges(roots)
    while todo:
        name, extra = todo.pop()
        if (name, extra) not in seen:
            seen.add((name, extra))
            todo += _edges(_deps_of(packages[name], extra, name in members))
    return {name for name, _ in seen} - members


def _uv_roots() -> tuple[dict, list[dict], list[dict], set[str]]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    members = set(lock["manifest"]["members"])
    shipped = [{"name": m} for m in members]
    dev = [d for ds in lock["manifest"].get("dependency-groups", {}).values()
           for d in ds]
    dev += [d for p in lock["package"] if p["name"] in members
            for ds in p.get("dev-dependencies", {}).values() for d in ds]
    return lock, shipped, dev, members


def _uv_cache() -> Path:
    if os.environ.get("UV_CACHE_DIR"):
        return Path(os.environ["UV_CACHE_DIR"])
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "uv"


@cache
def _cached_wheels() -> dict[tuple[str, str], Path]:
    """`(name, version)` → an unpacked `*.dist-info` in uv's cache."""
    found = {}
    for info in (_uv_cache() / "archive-v0").glob("*/*.dist-info"):
        name, _, version = info.name.removesuffix(".dist-info").rpartition("-")
        found[(_norm(name), version)] = info
    return found


@cache
def _installed() -> dict[tuple[str, str], metadata.Distribution]:
    return {(_norm(d.metadata["Name"]), d.version): d
            for d in metadata.distributions()}


def _python_metadata(name: str, version: str):
    if (dist := _installed().get((name, version))) is not None:
        return dist.metadata
    info = _cached_wheels().get((name, version))
    return metadata.PathDistribution(info).metadata if info else None


def python_licence(meta) -> str | None:
    """What a distribution declares: the SPDX expression, otherwise its
    licence classifiers (several read as a choice, which is how dual-licensed
    packages list them), otherwise the first line of `License` when it is a
    name and not a pasted text."""
    if meta.get("License-Expression"):
        return meta["License-Expression"]
    classifiers = [c.split(" :: ")[-1] for c in meta.get_all("Classifier") or []
                   if c.startswith("License ::") and c.count("::") > 1]
    if classifiers:
        return " OR ".join(f"({c})" for c in classifiers)
    head = ((meta.get("License") or "").strip().splitlines() or [""])[0]
    return head if 0 < len(head) <= 80 else None


#: Distributions whose metadata names no licence, read by hand from the
#: licence file in the wheel. Pinned to the version that was read: a new
#: version is read again, so the entry fails until it is.
DECLARED_BY_HAND = {
    # resvg-py 0.5.0: dist-info/licenses/LICENSE is MIT; the bundled resvg
    # 0.48.1 and its crates are permissive per the wheel's CycloneDX SBOM.
    ("resvg-py", "0.5.0"): "MIT",
}


@cache
def python_packages() -> tuple[Locked, ...]:
    lock, shipped_roots, dev_roots, members = _uv_roots()
    shipped = _reach(lock, shipped_roots, members)
    dev_only = _reach(lock, dev_roots, members) - shipped
    versions = {p["name"]: p["version"] for p in lock["package"]}
    out = []
    for name in sorted(shipped | dev_only):
        meta = _python_metadata(name, versions[name])
        licence = python_licence(meta) if meta else None
        licence = licence or DECLARED_BY_HAND.get((name, versions[name]))
        out.append(Locked("python", name, versions[name], licence,
                          name in shipped))
    return tuple(out)


# --- npm: the lock files carry the licence ------------------------------------

NPM_LOCKS = ("js/package-lock.json", "docs/package-lock.json")


@cache
def npm_packages() -> tuple[Locked, ...]:
    out = []
    for lock_file in NPM_LOCKS:
        path = ROOT / lock_file
        if not path.exists():
            continue
        for where, info in json.loads(path.read_text())["packages"].items():
            # "" is the root, a path without node_modules/ a workspace member,
            # a link the member's alias: ours, not a dependency.
            if "node_modules/" not in where or info.get("link"):
                continue
            name = where.rpartition("node_modules/")[2]
            licence = info.get("license")
            out.append(Locked("npm", name, info.get("version", ""),
                              licence if isinstance(licence, str) else None,
                              not info.get("dev")))
    return tuple(out)


# --- Rust: Cargo.lock and the registry's manifests ----------------------------

def _cargo_registry() -> Path:
    return Path(os.environ.get("CARGO_HOME") or Path.home() / ".cargo") \
        / "registry" / "src"


def _cargo_metadata() -> tuple[Locked, ...] | None:
    """Every crate of the lock, every platform's, as cargo itself reads it:
    `cargo metadata` resolves all targets from the index, so it knows the
    licence of a Windows-only crate nobody downloaded here. None without
    cargo or when it cannot answer offline."""
    cargo = shutil.which("cargo")
    if cargo is None:
        return None
    try:
        run = subprocess.run(
            [cargo, "metadata", "--format-version", "1", "--locked",
             "--offline"], cwd=ROOT / "rust/dir-agent", capture_output=True,
            text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if run.returncode != 0:
        return None
    return tuple(
        Locked("cargo", p["name"], p["version"], p.get("license"), True)
        for p in json.loads(run.stdout)["packages"]
        if (p.get("source") or "").startswith("registry+"))


@cache
def cargo_packages() -> tuple[Locked, ...]:
    """The crates of the directory agent: from cargo when it is here, else
    those it downloaded into the registry (another platform's are missed)."""
    if (found := _cargo_metadata()) is not None:
        return found
    lock = tomllib.loads((ROOT / "rust/dir-agent/Cargo.lock").read_text())
    indexes = list(_cargo_registry().glob("*"))
    out = []
    for crate in lock["package"]:
        if not crate.get("source", "").startswith("registry+"):
            continue
        manifest = next((i / f"{crate['name']}-{crate['version']}/Cargo.toml"
                         for i in indexes
                         if (i / f"{crate['name']}-{crate['version']}"
                             / "Cargo.toml").exists()), None)
        if manifest is None:
            continue                      # another platform's crate
        package = tomllib.loads(manifest.read_text()).get("package", {})
        out.append(Locked("cargo", crate["name"], crate["version"],
                          package.get("license"), True))
    return tuple(out)


# --- the rule -------------------------------------------------------------------

def _allowance(package: Locked) -> Allowance | None:
    return next((a for a in ALLOWED if a.ecosystem == package.ecosystem
                 and fnmatch.fnmatchcase(package.name, a.pattern)), None)


def verdict(package: Locked) -> str | None:
    """Why `package` may not stay, or None."""
    kind = classify(package.licence or "")
    allowance = _allowance(package)
    label = (f"{package.ecosystem} {package.name} {package.version} "
             f"({package.licence or 'licence not readable'})")
    if allowance is None:
        if kind == "permissive" or (not package.shipped
                                    and kind == "unknown"):
            return None
        return f"{label}: {kind}, and no entry in ALLOWED says why it may stay"
    if kind == "permissive":
        return f"{label}: permissive now, delete its entry in ALLOWED"
    if allowance.scope == "dev" and package.shipped:
        return f"{label}: allowed as dev-only, but the lock ships it"
    if kind in ("strong", "unknown") and package.shipped \
            and not allowance.pending:
        return f"{label}: {kind} copyleft in something shipped"
    return None


def _check(packages: tuple[Locked, ...], ecosystem: str) -> None:
    problems = [p for p in map(verdict, packages) if p]
    unused = [a.pattern for a in ALLOWED if a.ecosystem == ecosystem
              and not any(fnmatch.fnmatchcase(p.name, a.pattern)
                          for p in packages)]
    problems += [f"{ecosystem} {u}: in ALLOWED but no longer locked; "
                 "delete the entry" for u in unused]
    assert not problems, "\n".join(problems)


def test_no_python_dependency_is_copyleft():
    packages = python_packages()
    unread = [p.name for p in packages if p.shipped and p.licence is None]
    assert not unread, (
        f"no metadata for shipped {unread}: neither the environment nor "
        "uv's cache has them. `uv sync --all-extras` installs them.")
    _check(packages, "python")


def test_no_npm_dependency_is_copyleft():
    _check(npm_packages(), "npm")


def test_no_crate_of_the_directory_agent_is_copyleft():
    if _cargo_metadata() is None and not _cargo_registry().exists():
        pytest.skip("neither cargo nor a cargo registry on this machine")
    _check(cargo_packages(), "cargo")


# --- the rule itself ------------------------------------------------------------

@pytest.mark.parametrize("expr,kind", [
    ("MIT", "permissive"),
    ("Apache-2.0 AND CNRI-Python", "permissive"),
    ("(MIT) OR (Apache Software License)", "permissive"),
    ("LGPL-3.0-only", "weak"),
    ("GNU Lesser General Public License v3 (LGPLv3)", "weak"),
    ("MPL-2.0 AND (Apache-2.0 OR MIT)", "weak"),
    ("EPL-2.0 OR GPL-3.0-or-later", "weak"),
    ("MIT OR Apache-2.0 OR LGPL-2.1-or-later", "permissive"),
    ("GNU Affero General Public License v3", "strong"),
    ("AGPL-3.0-only", "strong"),
    ("GPL-2.0-or-later WITH Classpath-exception-2.0", "strong"),
    ("SSPL-1.0", "strong"),
    ("Apache-2.0 AND GPL-3.0-only", "strong"),
    ("Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License",
     "strong"),
    ("Dual License", "unknown"),
    ("", "unknown"),
])
def test_a_licence_is_classified(expr, kind):
    assert classify(expr) == kind


def test_an_entry_holds_only_while_its_package_is_locked():
    gone = (Locked("python", "requests", "2", "Apache-2.0", True),)
    with pytest.raises(AssertionError, match="ldap3: in ALLOWED but no "
                                             "longer locked"):
        _check(gone, "python")


def test_only_a_pending_entry_lets_a_strong_copyleft_ship(monkeypatch):
    agpl = Locked("python", "on-its-way-out", "1", "AGPL-3.0-only", True)
    assert "no entry in ALLOWED" in verdict(agpl)
    entry = Allowance("python", "on-its-way-out", "shipped", "leaving")
    monkeypatch.setitem(globals(), "ALLOWED", (entry,))
    assert "strong copyleft in something shipped" in verdict(agpl)
    monkeypatch.setitem(globals(), "ALLOWED", (Allowance(
        "python", "on-its-way-out", "shipped", "leaving", pending=True),))
    assert verdict(agpl) is None


def test_a_strong_copyleft_without_an_entry_fails_and_dev_only_is_told():
    gpl = Locked("npm", "some-gpl-lib", "1.0.0", "GPL-3.0-only", True)
    assert "no entry in ALLOWED" in verdict(gpl)
    # axe-core is allowed as dev-only; a lock that ships it is told so.
    axe = Locked("npm", "axe-core", "1", "MPL-2.0", True)
    assert "the lock ships it" in verdict(axe)


def test_the_guard_reads_what_it_judges():
    """An empty reading would pass everything: the guard sees the backend's
    web framework as shipped, the test runner as dev-only, a browser library
    as shipped and the browser side's test runner as dev-only."""
    python = {p.name: p for p in python_packages()}
    assert python["fastapi"].shipped and python["fastapi"].licence
    assert not python["pytest"].shipped
    npm = {p.name: p for p in npm_packages()}
    assert npm["elkjs"].shipped and not npm["vitest"].shipped


def test_every_licence_read_by_hand_is_still_locked():
    locked = {(p.name, p.version) for p in python_packages()}
    stale = sorted(set(DECLARED_BY_HAND) - locked)
    assert not stale, f"read by hand for a version no longer locked: {stale}"
