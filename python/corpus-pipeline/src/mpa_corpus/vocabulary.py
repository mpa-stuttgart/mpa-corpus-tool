"""Other spellings of vocabulary values, read from the search rings: one
resolver (2026-11-30; from the rings since 2026-12-04).

A vocabulary value (`vocabulary.abbreviation`) is the canonical spelling.
Which other spellings mean the same value is said in one place, the search
rings of a group (`backend.data.search.rings`, edited on the group's
Research tab): a ring with a member that equals a value of a vocabulary
group (compared by `wnorm`) makes every member of that ring a spelling of
that value. Roles do not matter for this exact comparison; they keep their
meaning for the search ladder. Used at query time only:

  * a facet filter and the query language compare a requested value by its
    canonical value, so asking for any member of the ring finds files stored
    under the value and the reverse (`spellings`);
  * facet counts group stored spellings under their value (`canonical`);
  * `llm.extract` lists the other members of a value's ring beside it when
    the node asks to (`show_aliases`, keyed only when set). The members are
    read at run time, so editing a ring recomputes no extraction.

A ring that holds two values of the same vocabulary group is not used for
that group: its counts would merge two values (`clashes` names them, so the
ring editor can warn).

Whose rings: the group in whose context a query runs, passed as `domain`
(an engine domain is a group's id, None the installation's) — the group's
own rings, else the installation's, else the shipped ones, as the search
reads them. The engine does not read the host's tables itself: the host
hands it the rings of a domain (`runtime.Runtime.rings`); without one,
a value has no other spelling.

Spellings are compared folded and compacted (`wnorm`): lowercase, umlauts
without diacritics, no spaces or separators — the comparison key the
material rings use, so "AISI 304", "aisi304" and "AISI-304" are one spelling.

The vocabulary_aliases table that held these spellings until 2026-12-04 is
gone; the host moved its rows into the installation's rings
(`backend.data.search.rings.move_vocabulary_aliases`).
"""
from __future__ import annotations

import logging
import re
import threading
import time

from mpa_corpus.spelling import spell

_log = logging.getLogger(__name__)

#: How long the spellings of one vocabulary group are served from memory; a
#: reload or a saved ring forgets at once (`forget`).
CACHE_S = 60.0


def fold(term: str) -> str:
    """Fold a term the way the unicode61 tokenizer folds the index (lowercase,
    umlauts without diacritics; ß is preserved). Spelled first
    (`mpa_corpus.spelling`): a decomposed `u` + U+0308 (pasted from a PDF,
    typed on a Mac) folds like `ü`, a µ like the μ."""
    return spell(term).lower().translate(str.maketrans("äöü", "aou"))


def wnorm(term: str) -> str:
    """The comparison key of a designation: folded, without spaces and
    separators, so 'AB 12', 'AB12' and 'AB-1.2' compare equal."""
    return re.sub(r"[\s.,/+-]", "", fold(term))


def _members(ring: dict) -> list[str]:
    return [str(m["term"] if isinstance(m, dict) else m)
            for m in ring.get("members") or []]


class _Group:
    """One vocabulary group's spellings under one scope's rings: key ->
    canonical value, and canonical value -> its other spellings as the ring
    writes them; `clashes` the rings that hold two of its values."""

    def __init__(self, values: list[str], rings: list[dict]) -> None:
        self.canonical: dict[str, str] = {}
        self.aliases: dict[str, list[str]] = {}
        self.clashes: list[tuple[list[str], list[str]]] = []
        for value in values:
            self.canonical.setdefault(wnorm(value), value)
        own = dict(self.canonical)
        for ring in rings:
            members = _members(ring)
            hit = list(dict.fromkeys(own[wnorm(t)] for t in members
                                     if wnorm(t) in own))
            if len(hit) > 1:
                self.clashes.append((members, hit))
                continue
            if not hit:
                continue
            value = hit[0]
            for term in members:
                key = wnorm(term)
                if key in own:
                    continue
                self.canonical.setdefault(key, value)
                if self.canonical[key] == value and term not in self.aliases.get(value, []):
                    self.aliases.setdefault(value, []).append(term)


_cache: dict[tuple, tuple[float, _Group]] = {}
_lock = threading.Lock()


def forget() -> None:
    """Forget every cached group (after a reload, after a saved ring)."""
    with _lock:
        _cache.clear()


def rings(conn, domain: int | None) -> list[dict]:
    """The rings a domain's queries read, from the host
    (`runtime.Runtime.rings`); none without a host that hands them over, or
    where it fails — a spelling is never worth a failed query."""
    from mpa_corpus import runtime
    if not runtime.configured():
        return []
    source = runtime.current().rings
    if source is None:
        return []
    try:
        return list(source(conn, domain) or [])
    except Exception:   # noqa: BLE001 -- a value then has its own spelling only
        _log.warning("the rings of domain %s could not be read — vocabulary"
                     " values have no other spelling", domain, exc_info=True)
        return []


def _values(conn, group: str) -> list[str]:
    return [r["abbreviation"] for r in conn.execute(
        "SELECT abbreviation FROM vocabulary WHERE group_name = ?"
        " ORDER BY abbreviation", (group,)).fetchall()]


def _group(conn, group: str, domain: int | None = None) -> _Group:
    """One group's spellings under `domain`'s rings, from memory when read
    within `CACHE_S`. `conn` is a connection, or a callable that opens one —
    then it is opened only on a miss and closed again, so a caller without a
    connection pays for one only once a minute."""
    key = (group, domain)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
    if hit is not None and now - hit[0] < CACHE_S:
        return hit[1]
    if not hasattr(conn, "execute"):    # a way to open one
        opened = conn()
        try:
            return _group(opened, group, domain)
        finally:
            opened.close()
    found = _Group(_values(conn, group), rings(conn, domain))
    for members, values in found.clashes:
        _log.info("a search ring holds %s of the vocabulary %s — not used for"
                  " it: %s", ", ".join(values), group, ", ".join(members))
    with _lock:
        _cache[key] = (now, found)
    return found


def canonical(conn, group: str, value: str, domain: int | None = None) -> str:
    """The canonical value `value` spells in `group`; `value` itself where it
    is no value or ring member there."""
    return _group(conn, group, domain).canonical.get(wnorm(value), value)


def aliases(conn, group: str, value: str, domain: int | None = None) -> list[str]:
    """The other spellings of the value `value` spells in `group`: the other
    members of its ring (none for an unknown spelling)."""
    g = _group(conn, group, domain)
    return list(g.aliases.get(g.canonical.get(wnorm(value), value), []))


def spellings(conn, groups: list[str], value: str,
              domain: int | None = None) -> list[str]:
    """Every spelling of `value` across `groups`: its canonical value and that
    value's ring members, `value` itself first. What a filter compares stored
    values with, so a member finds the value and the value finds a member.
    `conn` may be a callable that opens a connection (`_group`)."""
    out = [value]
    for group in groups:
        g = _group(conn, group, domain)
        canon = g.canonical.get(wnorm(value))
        if canon is None:
            continue
        for s in [canon, *g.aliases.get(canon, [])]:
            if s not in out:
                out.append(s)
    return out


def clashes(conn, rings_: list[dict], groups: list[str]) -> list[dict]:
    """The rings of `rings_` that hold two values or more of one vocabulary
    group of `groups` — not used for that group (counts would merge two
    values): `{"terms": [...], "group": name, "values": [...]}` each, for the
    ring editor's warning. Read fresh, not from the cache."""
    out: list[dict] = []
    for group in groups:
        for members, values in _Group(_values(conn, group), rings_).clashes:
            out.append({"terms": members, "group": group, "values": values})
    return out


__all__ = ["CACHE_S", "aliases", "canonical", "clashes", "fold", "forget",
           "rings", "spellings", "wnorm"]
