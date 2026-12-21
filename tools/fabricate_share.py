"""Fill a mirrored directory with files to develop against.

The dir plugin mirrors a directory of SOME OTHER machine — a departmental
share, a lab PC, an archive drive — and what makes it worth looking at is that
the tree already has something in it. `scripts/dev.sh` creates
`data/dev-freigabe` empty, which shows the connection working and nothing
else. This puts a share in there:

    uv run python tools/fabricate_share.py                 # into data/dev-freigabe
    uv run python tools/fabricate_share.py --projects 8
    uv run python tools/fabricate_share.py --clear         # empty it first
    uv run python tools/fabricate_share.py --root /some/where

The files are the same invented ones `tools/fabricate_corpus.py` makes, and
for the same reason: the real holdings are confidential customer reports
(CLAUDE.md) and are not on this machine. They are real files of their type —
a PDF with a text layer that `pdf:extract` divides, a PNG/JPEG/TIFF the image
plugin decodes, a CSV a spreadsheet opens — because a tree of files that only
claim to be of their type makes every icon, every viewer and every routing
decision a lie.

What lands here does NOT go into the index. That is the whole point of this
kind of plugin: the bytes stay on the machine that holds them, the platform
mirrors the STRUCTURE, and it fetches a file's bytes when somebody opens it.
Make a project of kind "Verzeichnis" in the interface and the tree appears.
"""
from __future__ import annotations

import argparse
import random
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from fabricate_corpus import (  # noqa: E402
    HOLDINGS, KUNDEN, SHAPES, TYPEN, VERFAHREN, WERKSTOFFE,
    _content, _layout, _make_pdf,
)

#: Loose files beside the folders. A share is not a tidy list of projects —
#: somebody drops a report next to them, and somebody leaves a note. Both are
#: shapes the tree has to draw, and neither appears if every file sits inside
#: a project folder.
LOOSE = 2


def _meta(rng: random.Random) -> dict:
    werkstoff = rng.choice(WERKSTOFFE)
    verfahren = rng.choice(VERFAHREN)
    return {
        "mpa_no": f"{rng.randint(8000, 9999)}{rng.randint(10, 99)}",
        "doc_type": rng.choice(TYPEN),
        "title": f"Untersuchung von {verfahren}-Verbindungen an {werkstoff}",
        "kunde": rng.choice(KUNDEN),
        "werkstoff": werkstoff,
        "verfahren": verfahren,
        "jahr": rng.randint(1998, 2025),
    }


def _report_name(meta: dict) -> str:
    return (f"{meta['mpa_no']}_{meta['doc_type']}_"
            f"{meta['verfahren'].replace(' ', '-')}_{meta['jahr']}.pdf")


def _write(path: Path, data: bytes) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return len(data)


def fill(root: Path, projects: int, pages: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    made = []
    for n in range(projects):
        meta = _meta(rng)
        folder = root / f"{meta['mpa_no']}_{meta['verfahren'].replace(' ', '-')}"
        how_many = max(1, pages + rng.randint(-2, 2))
        _write(folder / _report_name(meta),
               _make_pdf(folder, rng, how_many, meta))
        shape = SHAPES[n % len(SHAPES)]
        # The oversized grey scan goes into exactly one folder, as in the
        # corpus: it is what makes the image plugin's rendering cap, its TIFF
        # decoder and its single-channel colourspace do anything, and one file
        # covers all three.
        paths = _layout(rng, shape, meta, with_scan=(n == 0))
        for path in paths:
            data, _ = _content(rng, meta, path)
            _write(folder / path, data)
        made.append(f"{folder.name}/: {shape} tree, {len(paths) + 1} files")
    for _ in range(LOOSE):
        meta = _meta(rng)
        name = _report_name(meta)
        _write(root / name, _make_pdf(root, rng, max(1, pages - 2), meta))
        made.append(f"{name}: a report beside the folders")
    meta = _meta(rng)
    data, _ = _content(rng, meta, "notizen.md")
    _write(root / "notizen.md", data)
    made.append("notizen.md: a note beside the folders")
    return made


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT / "data" / "dev-freigabe"),
                        help="the directory the agent mirrors")
    parser.add_argument("--projects", type=int, default=6,
                        help="how many project folders")
    parser.add_argument("--pages", type=int, default=6,
                        help="pages per report, give or take two")
    parser.add_argument("--seed", type=int, default=7,
                        help="two runs with the same seed write the same share")
    parser.add_argument("--clear", action="store_true",
                        help="empty the directory first")
    args = parser.parse_args()

    root = Path(args.root).expanduser().resolve()
    # The same refusal `fabricate_corpus.py` makes, for the same directory: on
    # a machine that HAS the holdings that name holds confidential
    # customer reports, and invented files have no business there — least of
    # all with `--clear`.
    if HOLDINGS in root.parts:
        print(f"refusing to write into {HOLDINGS}/", file=sys.stderr)
        return 2
    if args.clear and root.is_dir():
        for entry in root.iterdir():
            shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    root.mkdir(parents=True, exist_ok=True)
    for line in fill(root, args.projects, args.pages, args.seed):
        print(line)
    total = sum(1 for p in root.rglob("*") if p.is_file())
    size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    print(f"{root}: {total} files, {size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
