"""Report functions over the length limit and duplicated blocks across the repo.

    uv run python tools/code_quality.py              # both reports
    uv run python tools/code_quality.py --length     # functions over --max-nloc only
    uv run python tools/code_quality.py --duplicates # duplicated blocks only

Measured with lizard (language independent: Python, TypeScript, Vue, Rust), run
through `uvx` at a pinned version so the measurement does not drift with the
environment. Length is NLOC — code lines without blanks and comments — because the
code base explains itself in comments and a comment is not what makes a function
hard to read. Tests are reported separately: a long table-driven test is a
smaller problem than a long production function. The exit code is the number of
production functions over the limit (capped at 100), so CI can hold the line.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIZARD = ["uvx", "--from", "lizard==1.26.1", "lizard"]
SOURCE = re.compile(r"\.(py|ts|vue|rs)$")
# Generated or vendored text, not code anyone writes by hand.
SKIPPED = re.compile(r"(^|/)(i18n|locales|node_modules|dist|target)/|\.d\.ts$")
TESTS = re.compile(r"(^|/)tests?/|\.test\.ts$|(^|/)test_[^/]+\.py$")
WARNING = re.compile(r"^(?P<file>[^:]+):(?P<line>\d+): warning: (?P<name>.+?) has (?P<nloc>\d+) NLOC")


def _tracked_sources() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True)
    return [f for f in out.stdout.splitlines() if SOURCE.search(f) and not SKIPPED.search(f)]


def _lizard(args: list[str], files: list[str]) -> str:
    listing = "\n".join(files)
    proc = subprocess.run(
        [*LIZARD, *args, "-f", "/dev/stdin"], cwd=ROOT, input=listing, capture_output=True, text=True
    )
    return proc.stdout


def long_functions(files: list[str], max_nloc: int) -> list[tuple[int, str, str]]:
    found = []
    for line in _lizard(["-w", "-L", str(max_nloc)], files).splitlines():
        m = WARNING.match(line)
        if m and int(m["nloc"]) > max_nloc:
            found.append((int(m["nloc"]), f"{m['file']}:{m['line']}", m["name"]))
    return sorted(found, reverse=True)


def duplicates(files: list[str], min_lines: int) -> list[str]:
    text = _lizard(["-Eduplicate"], [f for f in files if not TESTS.search(f)])
    blocks = []
    for block in text.split("Duplicate block:")[1:]:
        spans = re.findall(r"^(\S+):(\d+) ~ (\d+)$", block, re.M)
        if spans and max(int(b) - int(a) + 1 for _, a, b in spans) >= min_lines:
            blocks.append(" | ".join(f"{f}:{a}-{b}" for f, a, b in spans))
    rate = re.search(r"Total duplicate rate: ([\d.]+%)", text)
    blocks.append(f"total duplicate rate: {rate[1] if rate else 'n/a'}")
    return blocks


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--length", action="store_true")
    ap.add_argument("--duplicates", action="store_true")
    ap.add_argument("--max-nloc", type=int, default=50)
    ap.add_argument("--min-dup-lines", type=int, default=15)
    args = ap.parse_args()
    both = not (args.length or args.duplicates)
    files = _tracked_sources()
    over_limit = 0
    if args.length or both:
        found = long_functions(files, args.max_nloc)
        production = [f for f in found if not TESTS.search(f[1])]
        over_limit = len(production)
        print(f"# functions over {args.max_nloc} NLOC: {len(production)} production, {len(found) - len(production)} tests")
        for nloc, where, name in found:
            print(f"{nloc:5d}  {where}  {name}")
    if args.duplicates or both:
        print(f"\n# duplicated blocks of at least {args.min_dup_lines} lines (tests excluded)")
        for row in duplicates(files, args.min_dup_lines):
            print(row)
    return min(over_limit, 100)


if __name__ == "__main__":
    sys.exit(main())
