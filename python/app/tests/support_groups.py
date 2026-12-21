"""The groups a test's data lives in (no default group since 2026-11-13).

The engine makes projects without a group (`tree.create_project`), and a
project without one is nobody's to read. A test that lays projects through
the engine and reads them as its signed-in admin puts them into the
instance's first group — where `sign_in` seats that admin.
"""
from __future__ import annotations


def first_group(conn, admin_id: str | None = None) -> int:
    """The instance's first group — made if there is none, as a fresh
    instance's start makes it — with `admin_id` as its admin."""
    from backend.data import access
    access.ensure_groups(conn)
    row = conn.execute("SELECT id FROM access_groups ORDER BY id LIMIT 1").fetchone()
    if row is None:
        cur = conn.execute("INSERT INTO access_groups (name, description,"
                           " created_at) VALUES ('Allgemein', NULL, 'x')")
        gid = int(cur.lastrowid)
    else:
        gid = int(row["id"])
    if admin_id is not None:
        conn.execute(
            "INSERT OR IGNORE INTO group_members (group_id, user_id, role,"
            " added_at) VALUES (?, ?, 'admin', '2026-11-06T00:00:00Z')",
            (gid, admin_id))
    conn.commit()
    return gid


def in_first_group(conn, project_id: int) -> int:
    """Put `project_id` into the first group; returns the project id."""
    gid = first_group(conn)
    conn.execute("UPDATE projects SET group_id = ? WHERE id = ?",
                 (gid, int(project_id)))
    conn.commit()
    return int(project_id)


def all_in_first_group(conn) -> int:
    """Put every project without a group (not the private uploads) into the
    first group — for a test that seeds through `mpa_corpus.testing`, which
    knows no groups. Returns how many moved."""
    gid = first_group(conn)
    moved = conn.execute("UPDATE projects SET group_id = ? WHERE group_id IS NULL"
                         " AND private = 0", (gid,)).rowcount
    conn.commit()
    return int(moved)
