"""A share that exercises everything the directory agent can be told to do.

`fabricate_share.py` fills ONE directory with invented reports. That shows a
mirror working and nothing else — every setting the agent has is off. This
builds the other four cases beside it, and writes the configuration that names
them, so a development instance (and the end-to-end run, `e2e_dir_agent.py`)
has one of each in front of it:

    dev-freigabe/   container · auto   · upload, delete, rename
    dev-archiv/     project   · manual · read-only
    dev-eingang/    project   · auto   · upload only

Three directories, and between them every answer the configuration file has:
a shelf of projects against a single one, a project the corpus makes for itself
against one that waits to be picked, and all three write permissions against
one and against none. What that buys is a surface where a refusal can be SEEN
next to a permission — a read-only tree and a writable one, both mirrored by
one agent, which is exactly the case the per-directory permissions exist for.

Two things in the share are there to be absent from the corpus: a `.git`
directory and `_entwurf`, both kept out by `mirror: false` rules of the
configuration (the agent has no built-in list since 2026-12-15). Both would
otherwise be offered as projects of their own, and a mirror that shows
somebody's tooling is showing the wrong thing.

    uv run python tools/dir_agent_demo.py                    # into data/
    uv run python tools/dir_agent_demo.py --projects 2 --pages 1
    uv run python tools/dir_agent_demo.py --root /tmp/e2e --config /tmp/e2e/agent.yaml

The files are the invented ones `fabricate_corpus.py` makes, for the reason
that file gives: the real holdings are confidential customer reports, and a
tree of files that only CLAIM to be of their type makes every icon, every
viewer and every routing decision a lie.
"""
from __future__ import annotations

import argparse
import random
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from fabricate_corpus import HOLDINGS, _content, _make_pdf  # noqa: E402
from fabricate_share import _meta, _write, fill  # noqa: E402

#: The three directories, and what the agent is told about each. The tuple is
#: (directory, source name, mode, create, write) — the whole grid in one place,
#: because the point of this file is that the grid is covered.
SOURCES = (
    ("dev-freigabe", "vorhaben", "container", "auto",
     ("upload", "delete", "rename"), ("minimal",)),
    ("dev-archiv", "archiv", "project", "manual", (), None),
    ("dev-eingang", "eingang", "project", "auto", ("upload",), ("standard",)),
)

#: Excluded by name in the configuration below: a draft folder in the share
#: that is not a project and must not be offered as one.
EXCLUDED = "_entwurf"


def _small(root: Path, name: str, rng: random.Random, pages: int) -> list[str]:
    """A directory that is one project: a couple of reports and a note."""
    made = []
    for year in (2019, 2020):
        meta = _meta(rng) | {"jahr": year}
        path = Path(str(year)) / f"{meta['mpa_no']}_{meta['doc_type']}.pdf"
        _write(root / path, _make_pdf(root, rng, pages, meta))
        made.append(f"{name}/{path.as_posix()}")
    meta = _meta(rng)
    data, _ = _content(rng, meta, "liesmich.md")
    _write(root / "liesmich.md", data)
    made.append(f"{name}/liesmich.md")
    return made


def build(root: Path, projects: int, pages: int, seed: int,
          clear: bool = False) -> list[str]:
    rng = random.Random(seed)
    made: list[str] = []
    for directory, name, mode, _create, _write_perms, _aspects in SOURCES:
        place = root / directory
        if clear and place.is_dir():
            shutil.rmtree(place)
        place.mkdir(parents=True, exist_ok=True)
        filled = any(p.name not in (".git", EXCLUDED) for p in place.iterdir())
        if mode == "container":
            # These two go in whether or not the share is already filled: they
            # are what must NOT appear, and a demo that only shows them on a
            # fresh directory stops demonstrating anything the second time.
            # A mirror of somebody's working folder should show the work, not
            # the tooling — and not a draft the configuration excluded.
            _write(place / ".git" / "config", b"[core]\n")
            _write(place / EXCLUDED / "skizze.txt", "Entwurf\n".encode())
            made.append(f"{directory}/.git/, {directory}/{EXCLUDED}/:"
                        " present on disk, absent from the corpus")
        if filled:
            made.append(f"{directory}/: left alone (not empty)")
            continue
        if mode == "container":
            made.extend(f"{directory}/{line}" for line in
                        fill(place, projects, pages, seed))
        else:
            made.extend(_small(place, directory, rng, pages))
    return made


def configuration(root: Path, host: str, instance: str, name: str,
                  group: str = "Allgemein") -> str:
    """The agent's configuration for this share, as text.

    Written rather than templated from a file: what the demo makes and what the
    agent is told about it are one decision, and two files would drift the
    first time somebody adds a directory here."""
    lines = [
        "# The directory agent of this instance, written by",
        "# tools/dir_agent_demo.py. It is never rewritten once it exists —",
        "# edit it, or delete it to get this back.",
        f"host: {host}",
        f"instance: {instance}",
        f"name: {name}",
        "",
        "sources:",
    ]
    for directory, source, mode, create, write, aspects in SOURCES:
        lines.append(f"  - name: {source}")
        lines.append(f"    path: {(root / directory).as_posix()}")
        lines.append(f"    mode: {mode}")
        lines.append(f"    create: {create}")
        lines.append(f"    write: [{', '.join(write)}]")
        # The group a project made from here goes into: without one the
        # platform makes none (no default group since 2026-11-13).
        lines.append(f"    group: {group}")
        # What is not mirrored is a rule of the configuration; the agent
        # keeps no list of its own. A `mirror: false` rule wins wherever it
        # stands.
        lines.append("    files:")
        kept_out = [".git", EXCLUDED] if mode == "container" else [".git"]
        for kept in kept_out:
            lines.append(f'      - match: {{ name: "{kept}" }}')
            lines.append("        mirror: false")
        # One share deliberately says nothing: the platform has to tell "no
        # opinion" from "analyse it for nothing", and the demo is where that
        # difference is actually exercised.
        if aspects is not None:
            lines.append(f"    aspects: [{', '.join(aspects)}]")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT / "data"),
                        help="where the three directories are made")
    parser.add_argument("--config", default=str(ROOT / "data" / "dev-agent.yaml"),
                        help="the agent configuration to write (never overwritten)")
    parser.add_argument("--host", default="ws://127.0.0.1:8040")
    parser.add_argument("--instance", default="werkstatt")
    parser.add_argument("--name", default="Freigabe (diese Maschine)")
    parser.add_argument("--group", default="Allgemein",
                        help="the platform group projects made from the share go into")
    parser.add_argument("--projects", type=int, default=6,
                        help="project folders in the container share")
    parser.add_argument("--pages", type=int, default=6,
                        help="pages per report, give or take two")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--clear", action="store_true",
                        help="empty the three directories first")
    parser.add_argument("--force-config", action="store_true",
                        help="write the configuration even if one is there")
    args = parser.parse_args()

    root = Path(args.root).expanduser().resolve()
    # The same refusal `fabricate_corpus.py` makes, for the same directory: on
    # a machine that HAS the holdings that name holds confidential
    # customer reports, and invented files have no business there.
    if HOLDINGS in root.parts:
        print(f"refusing to write into {HOLDINGS}/", file=sys.stderr)
        return 2
    root.mkdir(parents=True, exist_ok=True)
    for line in build(root, args.projects, args.pages, args.seed, args.clear):
        print(line)

    config = Path(args.config).expanduser().resolve()
    if config.exists() and not args.force_config:
        print(f"{config}: left alone (it exists)")
        return 0
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        configuration(root, args.host, args.instance, args.name, args.group),
        encoding="utf-8")
    print(f"{config}: written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
