"""Parsing of `[Quelle N]` citation markers.

The agent's canonical citation form is `[Quelle N]`; within one bracket it also
writes comma lists (`[Quelle 4, 5]`) and ranges (`[Quelle 1-3]`). This module is
the single source of truth in the backend for turning a bracket body into the
source numbers it names. The frontend mirrors the logic in
`js/app/src/lib/citations.ts`.
"""
import re

# One citation bracket: "Quelle ", then a body of numbers, commas and ranges
# (hyphen or en dash). The model repeats the word inside a list as often as
# not (`[Quelle 16, Quelle 39]`), so every later element may carry it too.
# Group 1 is the body; `expand_body` reads only its numbers. Mirrored by
# `citationBracket` in `js/app/src/lib/citations.ts`.
_CITE_ITEM = r"\d+(?:\s*[-–]\s*\d+)?"
CITE_RE = re.compile(
    rf"\[Quelle\s+({_CITE_ITEM}(?:\s*,\s*(?:Quelle\s+)?{_CITE_ITEM})*)\]")

_ITEM = re.compile(r"(\d+)\s*[-–]\s*(\d+)|(\d+)")


def expand_body(body: str) -> list[int]:
    """Resolve the body of a citation bracket ("1", "4, 5", "1-3", "1-3, 7",
    "16, Quelle 39")
    into the source numbers it names — deduplicated, order preserved."""
    out: list[int] = []
    seen: set[int] = set()
    for m in _ITEM.finditer(body):
        if m.group(3) is not None:
            nums = [int(m.group(3))]
        else:
            a, b = int(m.group(1)), int(m.group(2))
            nums = range(a, b + 1) if a <= b else range(a, b - 1, -1)
        for n in nums:
            if n not in seen:
                seen.add(n)
                out.append(n)
    return out
