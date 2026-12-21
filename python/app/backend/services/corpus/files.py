"""Removing a file, and everything the analysis derived from it.

A file is not one row. Around it sit its parts and their projected text, the
step-keyed readings of each, the crops taken out of them with their
descriptions and vectors, the document metadata and its tags — thirty-odd
tables that all point back at it. Deleting the `files` row alone would leave
every one of them orphaned, and the FTS5 external-content index would be worse
than orphaned: a row has to be removed from `items_fts` WITH the values it was
indexed under before it goes, or the index reports "database disk image is
malformed" on the next search.

That order lives in `mpa_corpus.retention`, because the delete is not its only
caller: a file whose bytes change has exactly the same artefacts to retire, and
the reconciliation loop runs the same code. What is left in this module is what
the delete adds on top — the bytes, the row, the emptied project.

The blob keys come back rather than being deleted here: the database
transaction commits first, and a blob store that is briefly out of reach must
not turn a completed delete into an error.
"""
from __future__ import annotations

from mpa_corpus import retention, tree


def purge_file(conn, file_id: int) -> list[str]:
    """Delete one file and every artefact derived from it, in dependency order.

    The order itself lives in `mpa_corpus.retention` — the same code the
    reconciliation loop runs when a file's bytes change, because "everything
    derived from these bytes" is one question with one answer, and two copies
    of it drift. What is left here is what the delete adds on top: the file's
    own bytes, its row, and the project it leaves behind.

    Returns the blob keys that belonged to it — the original, every rendition
    and every figure crop — for the caller to remove after the commit. Does
    NOT commit."""
    row = conn.execute(
        "SELECT id, project_id, storage_ref, content_type"
        " FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        return []
    if row["content_type"] == tree.FOLDER:
        tree.remove(conn, file_id)      # refuses a folder that is not empty
        return []

    keys = retention.purge(conn, file_id)
    # `retention.purge` keeps the resolved aspect set on purpose (a new
    # generation is analysed for the same things); the row is going, so the
    # set goes too — `file_aspects.file_id` is a real foreign key.
    conn.execute("DELETE FROM file_aspects WHERE file_id = ?", (file_id,))
    conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
    tree.prune_project(conn, int(row["project_id"]))

    if row["storage_ref"]:
        keys.append(row["storage_ref"])
    return keys


def purge_project(conn, project_id: int) -> list[str]:
    """The project and everything in it. Deepest first, so a folder is always
    empty by the time it is reached and `tree.remove`'s refusal never fires on
    a delete the caller did ask for."""
    rows = conn.execute(
        "SELECT id FROM files WHERE project_id = ?"
        " ORDER BY LENGTH(path_in_project) - LENGTH(REPLACE(path_in_project,"
        " '/', '')) DESC", (project_id,)).fetchall()
    keys: list[str] = []
    for r in rows:
        keys.extend(purge_file(conn, r["id"]))
    # purge_file prunes an emptied project; an empty one had nothing to prune.
    conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    return keys


def drop_blobs(blobs, keys) -> None:
    """Best effort, after the commit. The index is already consistent; a blob
    that is gone or a store that is briefly unreachable must not turn a
    completed delete into an error."""
    for key in keys:
        if not key:
            continue
        try:
            blobs.delete(key)
        except Exception:   # noqa: BLE001
            pass
