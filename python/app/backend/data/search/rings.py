"""Search rings: the synonyms and material equivalences the search ladder
expands a query with, as data per group (2026-11-30).

A ring names interchangeable spellings of the same thing. `synonym` rings
hold a technical term in its languages and abbreviations; `material` rings
hold one alloy under its standards and countries, compared without spaces
and separators (`shared._wnorm`), so "AB 12", "AB12" and "AB-12" hit the
same ring. Each member has a role:

  * `both`   — typed, it triggers the ring; found in it, it is added;
  * `input`  — triggers, is never added (an abbreviation that as a prefix
               wildcard would flood the hits: mag* -> Magnesium);
  * `target` — is added, never triggers (the expansions of an `input`).

A multi-word member of a synonym ring goes into the query as a phrase and
never triggers, whatever its role; a material member triggers through its
compacted spelling.

The rings act at query time and never touch the index: no step key, nothing
recomputed. They are a group setting, like the levels and the research
prompts. A group reads its own rings once it has saved some, else the
installation's; the installation reads its own once the global admin saved
them, else the ones shipped in `seed/search_rings.json`. Whether a scope has
its own is a setting (`search_rings`, `search_rings@<group>`), so an empty
list of one's own is possible and stays empty.

What belongs to one discipline lives in that file and in the table, never
in the code of the search (guard `test_the_search_knows_no_material.py`).

A ring also spells vocabulary values (2026-12-04, `mpa_corpus.vocabulary`):
a ring with a member equal to a value of a vocabulary group (compared by
`wnorm`) makes every member a spelling of that value, for filters and facet
counts, whatever the roles. A ring with two values of one group is not used
for it (`clashes`, a warning in the editor). The vocabulary aliases that
said this before (table `vocabulary_aliases`, 2026-11-30) moved into the
installation's rings once (`move_vocabulary_aliases`).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path

_log = logging.getLogger(__name__)

SETTING = "search_rings"
KINDS = ("synonym", "material")
ROLES = ("both", "input", "target")
#: What the installation reads while it has no rings of its own.
SEED = Path(__file__).resolve().parents[3] / "seed" / "search_rings.json"
#: How long a compiled scope is served from memory; a save forgets at once.
CACHE_S = 30.0
#: Bounds of one save, so a pasted file cannot grow without limit.
MAX_RINGS = 2000
MAX_MEMBERS = 40
MAX_TERM = 120


class Invalid(ValueError):
    """A list of rings that cannot be stored; `reason` names the message."""

    def __init__(self, reason: str, **detail):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


# -- the shape -----------------------------------------------------------------

def check(raw) -> list[dict]:
    """A list of rings as stored: each `{"kind", "members": [{"term",
    "role"}]}`, terms trimmed and lowercased, duplicates in a ring dropped,
    rings with fewer than two members dropped. A member may be given as a
    bare string (role `both`). Raises `Invalid` for what cannot be read."""
    if not isinstance(raw, list):
        raise Invalid("shape")
    if len(raw) > MAX_RINGS:
        raise Invalid("too_many", max=MAX_RINGS)
    rings = []
    for ring in raw:
        if not isinstance(ring, dict) or ring.get("kind") not in KINDS:
            raise Invalid("shape")
        members, seen = [], set()
        for m in ring.get("members") or []:
            if isinstance(m, str):
                m = {"term": m, "role": "both"}
            if not isinstance(m, dict) or m.get("role", "both") not in ROLES:
                raise Invalid("shape")
            term = " ".join(str(m.get("term") or "").split()).lower()
            if not term or term in seen:
                continue
            if len(term) > MAX_TERM:
                raise Invalid("term_too_long", max=MAX_TERM)
            seen.add(term)
            members.append({"term": term, "role": m.get("role", "both")})
        if len(members) > MAX_MEMBERS:
            raise Invalid("too_many_members", max=MAX_MEMBERS)
        if len(members) >= 2:
            rings.append({"kind": ring["kind"], "members": members})
    return rings


def seed() -> list[dict]:
    """The rings shipped with the tool; none where the file is missing."""
    try:
        return check(json.loads(SEED.read_text(encoding="utf-8"))["rings"])
    except (OSError, ValueError, KeyError, Invalid):
        _log.warning("the shipped search rings (%s) could not be read — the"
                     " search expands spelling only", SEED, exc_info=True)
        return []


# -- the table -----------------------------------------------------------------

def _key(group: int | None) -> str:
    from mpa_corpus import domains
    return domains.setting_key(SETTING, None if group is None else int(group))


def _domain_sql(group: int | None) -> tuple[str, tuple]:
    return ("domain IS NULL", ()) if group is None else ("domain = ?", (int(group),))


def has_own(conn, group: int | None) -> bool:
    from backend.data import app_settings
    return app_settings.get_setting(_key(group), conn) == "1"


def _rows(conn, group: int | None) -> list[dict]:
    where, args = _domain_sql(group)
    rings: dict[int, dict] = {}
    for r in conn.execute(
            f"SELECT ring, kind, term, role FROM search_rings WHERE {where}"
            " ORDER BY ring, position", args).fetchall():
        rings.setdefault(int(r["ring"]), {"kind": r["kind"], "members": []})[
            "members"].append({"term": r["term"], "role": r["role"]})
    return list(rings.values())


def read(conn, group: int | None) -> dict:
    """What a scope searches with: `{"own": bool, "rings": [...]}` — its own
    rings, else the installation's (a group) or the shipped ones (the
    installation)."""
    if has_own(conn, group):
        return {"own": True, "rings": _rows(conn, group)}
    if group is not None:
        return {"own": False, "rings": read(conn, None)["rings"]}
    return {"own": False, "rings": seed()}


def write(conn, group: int | None, rings: list[dict] | None) -> None:
    """Store a scope's own rings, whole (already checked, `check`); None
    gives them up, so the scope reads the installation's or the shipped ones
    again."""
    from backend.data import app_settings
    where, args = _domain_sql(group)
    conn.execute(f"DELETE FROM search_rings WHERE {where}", args)
    if rings is not None:
        for n, ring in enumerate(rings):
            for pos, m in enumerate(ring["members"]):
                conn.execute(
                    "INSERT INTO search_rings (domain, ring, kind, term, role,"
                    " position) VALUES (?, ?, ?, ?, ?, ?)",
                    (None if group is None else int(group), n, ring["kind"],
                     m["term"], m["role"], pos))
    app_settings.set_setting(_key(group), "1" if rings is not None else "", conn)
    conn.commit()
    forget()


# -- compiled for the search ---------------------------------------------------

@dataclass(frozen=True)
class Compiled:
    """A scope's rings keyed the way the two adapters look terms up.

    `syn_f`: folded trigger -> folded members (an index that folds umlauts,
    FTS5 unicode61). `syn_l`: folded trigger -> members as written,
    lowercased (an index that keeps them; pg_search did). `material`: compacted
    trigger -> folded members."""
    syn_f: dict[str, frozenset[str]]
    syn_l: dict[str, frozenset[str]]
    material: dict[str, frozenset[str]]


def compile_rings(rings: list[dict]) -> Compiled:
    from mpa_corpus.vocabulary import fold as _fold
    from mpa_corpus.vocabulary import wnorm as _wnorm
    syn_f: dict[str, set[str]] = {}
    syn_l: dict[str, set[str]] = {}
    material: dict[str, set[str]] = {}
    for ring in rings:
        added = [m["term"] for m in ring["members"] if m["role"] != "input"]
        triggers = [m["term"] for m in ring["members"] if m["role"] != "target"]
        folded = {_fold(a) for a in added}
        for t in triggers:
            k = _fold(t)
            if ring["kind"] == "material":
                material.setdefault(_wnorm(t), set()).update(folded - {k})
            elif " " not in k:       # a phrase is only a target
                syn_f.setdefault(k, set()).update(folded - {k})
                syn_l.setdefault(k, set()).update(
                    a.lower() for a in added if _fold(a) != k)
    freeze = lambda d: {k: frozenset(v) for k, v in d.items() if v}  # noqa: E731
    return Compiled(freeze(syn_f), freeze(syn_l), freeze(material))


_cache: dict[int | None, tuple[float, Compiled]] = {}
_lock = threading.Lock()


def forget() -> None:
    """Forget every compiled scope, and the vocabulary spellings read from
    the rings (`mpa_corpus.vocabulary`), after a save."""
    from mpa_corpus import vocabulary
    with _lock:
        _cache.clear()
    vocabulary.forget()


def compiled(conn, group: int | None) -> Compiled:
    """The rings a group's search expands with, from memory when read within
    `CACHE_S`. Never raises: rings that cannot be read are the shipped ones."""
    now = time.monotonic()
    with _lock:
        hit = _cache.get(group)
    if hit is not None and now - hit[0] < CACHE_S:
        return hit[1]
    try:
        found = compile_rings(read(conn, group)["rings"])
    except Exception:   # noqa: BLE001 -- a ring is never worth a failed search
        _log.warning("the search rings of group %s could not be read — the"
                     " shipped ones apply", group, exc_info=True)
        found = compile_rings(seed())
    with _lock:
        _cache[group] = (now, found)
    return found


def group_of(filters: dict | None) -> int | None:
    """The group a search runs for: the turn's (`access.GROUP` in its
    filters), else the request's, else none (the installation's rings)."""
    from backend.data import access
    if filters and filters.get(access.GROUP) is not None:
        return int(filters[access.GROUP])
    viewer = access._VIEWER.get()
    return viewer.group() if viewer is not None else None


# -- the vocabulary a ring spells (2026-12-04) ----------------------------------

def clashes(conn, rings: list[dict]) -> list[dict]:
    """The rings that hold two values or more of one vocabulary group: not
    used to spell that group's values, since its counts would merge two
    values (`mpa_corpus.vocabulary`). `{"terms", "group", "values"}` each,
    for the editor's warning; a save is not refused for it."""
    from mpa_corpus import vocabulary
    groups = [r["group_name"] for r in conn.execute(
        "SELECT DISTINCT group_name FROM vocabulary ORDER BY group_name").fetchall()]
    return vocabulary.clashes(conn, rings, groups)


def page(conn, group: int | None) -> dict:
    """What the ring editor shows: the scope's rings (`read`) and a warning
    per ring that holds two values of one vocabulary group (`clashes`)."""
    found = read(conn, group)
    return {**found, "warnings": clashes(conn, found["rings"])}


# -- the vocabulary aliases, moved in (2026-12-04) -------------------------------

def _has_table(conn, name: str) -> bool:
    import sqlite3
    if isinstance(conn, sqlite3.Connection):
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table'"
                            " AND name = ?", (name,)).fetchone() is not None
    return conn.execute("SELECT 1 FROM information_schema.tables"
                        " WHERE table_schema = current_schema()"
                        " AND table_name = ?", (name,)).fetchone() is not None


def merged(rings: list[dict], moved: list[dict]) -> list[dict]:
    """`rings` with `moved` merged in: a moved ring that shares a term with a
    ring there joins it, whatever that ring's kind (a material ring keeps
    comparing its designations compacted); any other is appended."""
    out = [{"kind": r["kind"], "members": [dict(m) for m in r["members"]]}
           for r in rings]
    for ring in moved:
        terms = {m["term"] for m in ring["members"]}
        into = next((r for r in out
                     if terms & {m["term"] for m in r["members"]}), None)
        if into is None:
            out.append({"kind": ring["kind"],
                        "members": [dict(m) for m in ring["members"]]})
            continue
        have = {m["term"] for m in into["members"]}
        into["members"] += [dict(m) for m in ring["members"] if m["term"] not in have]
    return out


def move_vocabulary_aliases(conn) -> int:
    """Carry the vocabulary aliases (the table `vocabulary_aliases`, from
    2026-11-30 to 2026-12-04) into the installation's rings, then drop the
    table: each value with its aliases one `synonym` ring, every member
    `both`, merged with the rings the installation reads (its own, else the
    shipped ones, which then become its own). Returns how many aliases moved.
    Run once per database at start, on both backends; a table that is gone
    is nothing to do. Where the merged list cannot be stored (`check`), the
    table stays and the start goes on — nothing is lost. Never raises: a
    start is not worth an alias."""
    try:
        return _move_vocabulary_aliases(conn)
    except Exception:   # noqa: BLE001 -- the table stays, the next start tries again
        _log.error("the vocabulary aliases could not be moved into the"
                   " installation's search rings — the table vocabulary_aliases"
                   " stays", exc_info=True)
        conn.rollback()
        return 0


def _move_vocabulary_aliases(conn) -> int:
    if not _has_table(conn, "vocabulary_aliases"):
        return 0
    rows = conn.execute(
        "SELECT group_name, abbreviation, alias FROM vocabulary_aliases"
        " ORDER BY group_name, abbreviation, alias").fetchall()
    moved: dict[tuple[str, str], list[str]] = {}
    for r in rows:
        moved.setdefault((r["group_name"], r["abbreviation"]),
                         [r["abbreviation"]]).append(r["alias"])
    if moved:
        new = [{"kind": "synonym",
                "members": [{"term": t, "role": "both"} for t in terms]}
               for terms in moved.values()]
        try:
            clean = check(merged(read(conn, None)["rings"], check(new)))
        except Invalid as exc:
            _log.error("the vocabulary aliases could not be moved into the"
                       " installation's search rings (%s) — the table"
                       " vocabulary_aliases stays", exc.reason)
            conn.rollback()
            return 0
        write(conn, None, clean)
        _log.warning("moved %d vocabulary aliases of %d values into the"
                     " installation's search rings (synonym rings, role both)",
                     len(rows), len(moved))
    conn.execute("DROP TABLE vocabulary_aliases")
    conn.commit()
    return len(rows)


__all__ = ["Compiled", "Invalid", "KINDS", "ROLES", "SEED", "check", "compile_rings",
           "clashes", "compiled", "forget", "group_of", "has_own", "merged",
           "move_vocabulary_aliases", "page", "read", "seed", "write"]
