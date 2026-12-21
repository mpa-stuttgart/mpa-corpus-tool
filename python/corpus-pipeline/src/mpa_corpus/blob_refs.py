"""Whether a blob key is claimed by a row — asked of the keys, not of the tables.

The index loop (`scheduler._index_loop`) lists the blob store every pass and
puts into the tree what no row claims and a plugin reads. It answered "claimed"
by reading every `files.storage_ref`, every `file_renditions.blob_ref` and
every `items.blob_ref` into one Python set: 400 thousand file rows and 4.7
million item rows every twenty seconds, 4.25 s a pass on the house
installation by 2026-12-18 and growing with the corpus.

It is a membership test, which the database answers by index (the partial
indexes beside each column). And a key that was claimed on the last pass is
claimed on this one, almost always: `Claims` remembers them, so a pass asks only
about the keys it has not seen claimed. Almost: a row can go while its blob
stays (a delete whose blob store was out of reach). The old scan took such a
key up again on the next pass; this forgets what it remembers every
`FORGET_S`, so it is taken up within that.
"""
from __future__ import annotations

import time

#: Where a key can be claimed: table, column, and the condition the partial
#: index on it carries (so the planner can use it).
SOURCES: tuple[tuple[str, str, str], ...] = (
    ("files", "storage_ref", "storage_ref IS NOT NULL"),
    ("file_renditions", "blob_ref", "blob_ref IS NOT NULL AND blob_ref != ''"),
    ("items", "blob_ref", "blob_ref IS NOT NULL AND blob_ref != ''"),
)

#: Keys one statement asks about (below SQLite's oldest variable limit).
PROBE = 500

#: How long a key is remembered as claimed without being asked again.
FORGET_S = 3600.0


def claimed(conn, keys, sources=SOURCES) -> set[str]:
    """The keys among `keys` that some row of `sources` claims."""
    keys = list(dict.fromkeys(keys))
    out: set[str] = set()
    for i in range(0, len(keys), PROBE):
        rest = keys[i:i + PROBE]
        for table, column, held in sources:
            if not rest:
                break
            marks = ",".join("?" for _ in rest)
            found = {r[0] for r in conn.execute(
                f"SELECT {column} FROM {table}"
                f" WHERE {column} IN ({marks}) AND {held}", rest)}
            out |= found
            rest = [k for k in rest if k not in found]
    conn.commit()
    return out


class Claims:
    """The keys known to be claimed, between the passes of one process."""

    def __init__(self, forget_s: float = FORGET_S, clock=time.monotonic):
        self._forget_s = forget_s
        self._clock = clock
        self._known: set[str] = set()
        self._since = clock()

    def unclaimed(self, conn, keys: list[str],
                  sources=SOURCES) -> list[str]:
        """The keys of `keys` no row claims, in their order. Asks only about
        those not remembered, and remembers only keys still listed."""
        if self._clock() - self._since >= self._forget_s:
            self._known = set()
            self._since = self._clock()
        listed = set(keys)
        self._known &= listed
        fresh = [k for k in keys if k not in self._known]
        found = claimed(conn, fresh, sources)
        self._known |= found
        return [k for k in fresh if k not in found]


__all__ = ["Claims", "FORGET_S", "PROBE", "SOURCES", "claimed"]
