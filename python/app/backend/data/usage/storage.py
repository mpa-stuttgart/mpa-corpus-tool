"""What a group holds, counted by a snapshot in the background.

Every derived row hangs off a file, a file off a project, a project off the
group that owns it — so each kind is one grouped scan, and the snapshot is a
handful of them. They are full scans of the biggest tables, which is why they
run on a thread of their own, once a day in the process that schedules, or
when somebody asks (`recount_in_background`), and the page only ever reads
the last snapshot (`usage_storage`).

Bytes are what the rows hold: `octet_length` on Postgres, the byte length of
the text on SQLite — the payload, not the page overhead of the table around
it. The bytes in the blob store (renditions, crops that are stored, the
originals the platform holds) are measured by LISTING the store once — one
request per thousand objects on S3, a stat per file locally — and never by
asking per key.

What belongs to no group is counted for the installation (group -1): the
database's indexes (the BM25 index above all), the database as a whole, the
blob store as a whole. A group's share of an index is estimated by its rows.
"""
from __future__ import annotations

import calendar
import logging
import threading
import time

from backend.data.store import config as store_config
from mpa_corpus.tree import FOLDER

_log = logging.getLogger(__name__)

#: The installation's row: what no group owns.
INSTALLATION = -1
#: How old a snapshot may be before the daily housekeeping takes a new one.
STALE_S = 20 * 3600.0

_running = threading.Lock()
_state: dict = {"running": False, "error": ""}

_GROUP = "COALESCE(p.group_id, 0)"
#: The file of an (item_type, item_id) row: an item's file, or the file itself.
_ITEM_FILE = (" LEFT JOIN items i ON x.item_type <> 'mpa/file' AND i.id = x.item_id"
              " JOIN files f ON f.id = COALESCE(i.file_id, CASE WHEN"
              " x.item_type = 'mpa/file' THEN x.item_id END)"
              " JOIN projects p ON p.id = f.project_id")
_FILE = (" JOIN files f ON f.id = x.file_id"
         " JOIN projects p ON p.id = f.project_id")


def _bytes(column: str) -> str:
    if store_config.DB_BACKEND == "postgres":
        return f"COALESCE(octet_length({column}), 0)"
    return f"COALESCE(length(CAST({column} AS BLOB)), 0)"


def _kinds() -> dict[str, tuple[str, str, str]]:
    """kind -> (table, join, byte expression over `x`)."""
    b = _bytes
    return {
        "items": ("items", _FILE,
                  f"{b('x.locator')} + {b('x.meta_json')}"),
        "item_text": ("item_text", _FILE, f"{b('x.text')} + {b('x.label')}"),
        "file_text": ("file_text", _FILE, b("x.text")),
        "statements": ("item_statements", _ITEM_FILE,
                       f"{b('x.text')} + {b('x.detail')}"),
        "vectors": ("item_vectors", _ITEM_FILE, b("x.vector")),
        "visual_vectors": ("item_visual_vectors", _ITEM_FILE, b("x.vector")),
        "attributes": ("file_attributes", _FILE, b("x.value")),
        "field_values": ("file_field_values", _FILE, b("x.value")),
    }


def _originals(conn) -> list[tuple[int, str, int, int]]:
    rows = conn.execute(
        f"SELECT {_GROUP} AS g, CASE WHEN f.storage_plugin = 'builtin'"
        " THEN 'originals_platform' ELSE 'originals_agent' END AS kind,"
        " COUNT(*) AS n, COALESCE(SUM(f.file_size), 0) AS bytes"
        " FROM files f JOIN projects p ON p.id = f.project_id"
        " WHERE f.content_type <> ? AND f.storage_plugin IS NOT NULL"
        " GROUP BY 1, 2", (FOLDER,)).fetchall()
    return [(int(r["g"]), r["kind"], int(r["bytes"]), int(r["n"]))
            for r in rows]


def _derived(conn) -> list[tuple[int, str, int, int]]:
    out = []
    for kind, (table, join, size) in _kinds().items():
        rows = conn.execute(
            f"SELECT {_GROUP} AS g, COUNT(*) AS n, SUM({size}) AS bytes"
            f" FROM {table} x{join} GROUP BY 1").fetchall()
        out += [(int(r["g"]), kind, int(r["bytes"] or 0), int(r["n"]))
                for r in rows]
    return out


def _blob_refs(conn) -> list[tuple[str, int, str]]:
    """(ref, group, kind) of every blob a derived row names."""
    rows = conn.execute(
        f"SELECT x.blob_ref AS ref, {_GROUP} AS g, 'renditions' AS kind"
        f" FROM file_renditions x{_FILE}"
        f" UNION ALL SELECT x.blob_ref, {_GROUP}, 'item_blobs' FROM items x"
        f"{_FILE} WHERE x.blob_ref IS NOT NULL").fetchall()
    return [(str(r["ref"]), int(r["g"]), r["kind"]) for r in rows]


def _blobs(conn, blobs) -> list[tuple[int, str, int, int]]:
    """Renditions and stored crops per group, sized off one listing of the
    store; and the store as a whole for the installation."""
    from backend.data.store.blobs import _norm
    wanted: dict[str, list[tuple[int, str]]] = {}
    for ref, group, kind in _blob_refs(conn):
        wanted.setdefault(_norm(ref), []).append((group, kind))
    sums: dict[tuple[int, str], list[int]] = {}
    total = count = 0
    for key, size in blobs.iter_sizes():
        total, count = total + size, count + 1
        for group, kind in wanted.get(key, ()):
            got = sums.setdefault((group, kind), [0, 0])
            got[0] += size
            got[1] += 1
    out = [(g, k, v[0], v[1]) for (g, k), v in sums.items()]
    out.append((INSTALLATION, "blob_store", total, count))
    return out


def _installation(conn) -> list[tuple[int, str, int, int]]:
    """The database's own size and its indexes — no group's."""
    out = []
    if store_config.DB_BACKEND == "postgres":
        queries = {
            "database": "SELECT pg_database_size(current_database())",
            "index_text": "SELECT pg_indexes_size('item_text')",
            "index_vectors": "SELECT pg_indexes_size('item_vectors')"
                             " + pg_indexes_size('item_visual_vectors')"}
    else:
        queries = {
            "database": "SELECT page_count * page_size FROM"
                        " pragma_page_count(), pragma_page_size()",
            "index_text": "SELECT SUM(pgsize) FROM dbstat"
                          " WHERE name LIKE 'items_fts%'"}
    for kind, sql in queries.items():
        try:
            value = conn.execute(sql).fetchone()[0]
        except Exception:                                       # noqa: BLE001
            conn.rollback()
            continue
        if value is not None:
            out.append((INSTALLATION, kind, int(value), 0))
    return out


def measure(conn, blobs) -> list[tuple[int, str, int, int]]:
    """(group, kind, bytes, rows) for every kind there is."""
    rows = _originals(conn) + _derived(conn) + _installation(conn)
    if blobs is not None:
        rows += _blobs(conn, blobs)
    return rows


def snapshot(conn, blobs, taken_at: str | None = None) -> str:
    """Count and store one snapshot; returns its time."""
    taken_at = taken_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    rows = measure(conn, blobs)
    conn.executemany(
        "INSERT INTO usage_storage (taken_at, group_id, kind, bytes, rows)"
        " VALUES (?,?,?,?,?)",
        [(taken_at, g, kind, size, n) for g, kind, size, n in _summed(rows)])
    conn.commit()
    return taken_at


def _summed(rows) -> list[tuple[int, str, int, int]]:
    out: dict[tuple[int, str], list[int]] = {}
    for group, kind, size, n in rows:
        got = out.setdefault((group, kind), [0, 0])
        got[0] += size
        got[1] += n
    return [(g, k, v[0], v[1]) for (g, k), v in out.items()]


def latest(conn) -> str | None:
    row = conn.execute("SELECT MAX(taken_at) FROM usage_storage").fetchone()
    return row[0] if row else None


def state() -> dict:
    return dict(_state)


def _run() -> None:
    from backend.data import connect, get_blobs
    try:
        conn = connect()
        try:
            snapshot(conn, get_blobs())
            _state["error"] = ""
        finally:
            conn.close()
    except Exception as exc:                                    # noqa: BLE001
        _log.warning("storage snapshot failed: %s", exc)
        _state["error"] = str(exc)
    finally:
        _state["running"] = False
        _running.release()


def recount_in_background(only_if_stale: bool = False) -> bool:
    """Take a snapshot on a thread of its own; False when one is running
    already (or, with `only_if_stale`, the last one is fresh)."""
    if only_if_stale and not _is_stale():
        return False
    if not _running.acquire(blocking=False):
        return False
    _state["running"] = True
    threading.Thread(target=_run, name="usage-storage", daemon=True).start()
    return True


def _is_stale() -> bool:
    from backend.data import connect
    conn = connect()
    try:
        last = latest(conn)
    finally:
        conn.close()
    if not last:
        return True
    taken = calendar.timegm(time.strptime(last, "%Y-%m-%dT%H:%M:%SZ"))
    return time.time() - taken > STALE_S
