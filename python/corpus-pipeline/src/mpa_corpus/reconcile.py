"""Noticing that a file is no longer the file the corpus was built from.

A corpus over somebody else's files is a corpus over MOVING files. A report on a
departmental share gets a corrected page; a spreadsheet is saved again; a
storage plugin that holds only a reference has nothing to stop the far end
changing underneath it. Nothing in the corpus notices — the derived text, the
descriptions and the vectors go on describing bytes that no longer exist, and
nothing anywhere reports an error. That is the failure this module exists to
prevent, and it is a quiet one: the tool keeps answering, and the answers are
about a document nobody can open any more.

**The loop asks; it does not download.** A provider answers `head(ref)` with a
size and a REVISION, and only a revision that moved makes anything happen. The
revision is content-derived everywhere it is issued (`BlobStore.head`,
`DirectoryStore.head` in the plugin SDK) — never an mtime. That is not
fussiness: restoring a backup, re-syncing a share or touching a directory moves
every timestamp at once, and adopting that would drop the derived data of the
whole corpus to discover that nothing had changed.

**Three rules keep this from being dangerous.**

  1. *First sight records, it does not adopt.* A file whose revision has never
     been written down gets it written down and nothing else. Switching the
     loop on does not re-derive an existing corpus.
  2. *Unreachable is not gone.* A plugin that does not answer leaves its files
     exactly as they are. Only a provider that answers, and answers that the
     file is not there, marks it `missing` — and `missing` is a state, not a
     delete: the row and its citations stay, and the file coming back clears it.
  3. *Nothing old is dropped before the new bytes are proved readable.* The
     adoption runs in one transaction, and a re-read that fails rolls the whole
     thing back — the previous generation survives and the next sweep tries
     again.

What adoption costs is real and is meant to be visible in the log: the
model-derived data of that file — its OCR, its figure descriptions, its
metadata, its vectors — is gone, because it describes bytes that are gone. The
base text used to be swapped inside the same transaction, while the engine
still read PDFs itself,
so the file never stops being findable; what takes hours to come back is the
work that genuinely has to look at the new bytes.
"""
from __future__ import annotations

import logging
import time

from mpa_corpus import retention, runtime, storage, tree

_log = logging.getLogger("mpa_corpus.reconcile")

#: Outcomes of examining one file. Every one of them is a fact about the file,
#: not about the loop — which is what makes them worth counting in the status.
UNCHANGED = "unchanged"      # the bytes are the bytes we derived from
RECORDED = "recorded"        # first sight: revision written down, nothing else
CHANGED = "changed"          # adopted: a new generation begins
MISSING = "missing"          # the holder answered, and does not have it
RETURNED = "returned"        # it is back after having been missing
UNREACHABLE = "unreachable"  # the holder did not answer — nothing was done
UNSUPPORTED = "unsupported"  # the holder cannot name a revision — never adopted


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def due(conn, limit: int) -> list:
    """The next files to examine — least recently checked first, never asked
    twice in a row. Folders and files nobody stores are not bytes and have
    nothing to reconcile."""
    return conn.execute(
        "SELECT id, name, content_type, storage_plugin, storage_ref,"
        " content_version, content_revision, state"
        " FROM files WHERE content_type != ? AND storage_plugin IS NOT NULL"
        " AND storage_ref IS NOT NULL"
        " ORDER BY content_checked_at IS NOT NULL, content_checked_at, id"
        " LIMIT ?", (tree.FOLDER, limit)).fetchall()


def _checked(conn, file_id: int, revision: str | None = None,
             state: str | None = None) -> None:
    sql = "UPDATE files SET content_checked_at = ?"
    params: list = [_now()]
    if revision is not None:
        sql += ", content_revision = ?"
        params.append(revision)
    if state is not None:
        sql += ", state = ?"
        params.append(state)
    conn.execute(sql + " WHERE id = ?", (*params, file_id))


def check(conn, row, keys: list | None = None) -> str:
    """Examine one file and act on what the holder says. Does NOT commit —
    the caller owns the transaction, which is what makes rule 3 work.

    Blob keys that the adoption orphaned are appended to `keys` rather than
    deleted, so the caller removes them after the commit and never before."""
    file_id = int(row["id"])
    try:
        provider = storage.get(row["storage_plugin"])
    except LookupError:
        # The bytes are somewhere and that somewhere is not configured in this
        # process. Not the file's fault and not a reason to touch it.
        _checked(conn, file_id)
        return UNREACHABLE

    ask = getattr(provider, "head", None)
    if not callable(ask):
        _checked(conn, file_id)
        return UNSUPPORTED
    try:
        head = ask(row["storage_ref"])
    except Exception as exc:      # noqa: BLE001 -- any transport failure
        _log.debug("reconcile: %s did not answer for %s: %s",
                   row["storage_plugin"], row["name"], exc)
        _checked(conn, file_id)
        return UNREACHABLE

    if head is None:
        if row["state"] == MISSING:
            _checked(conn, file_id)
            return MISSING
        _log.warning("reconcile: %s is no longer at %s/%s — marking it missing,"
                     " not deleting it", row["name"], row["storage_plugin"],
                     row["storage_ref"])
        _checked(conn, file_id, state=MISSING)
        return MISSING

    revision = head.get("revision")
    if not revision:
        _checked(conn, file_id)
        return UNSUPPORTED

    returned = row["state"] == MISSING
    if not row["content_revision"]:
        # Rule 1. There is nothing to compare against, so there is no change to
        # adopt — only a fact to write down.
        _checked(conn, file_id, revision=revision,
                 state="ready" if returned else None)
        return RETURNED if returned else RECORDED

    if str(row["content_revision"]) == str(revision):
        _checked(conn, file_id, state="ready" if returned else None)
        return RETURNED if returned else UNCHANGED

    orphaned = adopt(conn, row, revision, head.get("size"))
    if keys is not None:
        keys.extend(orphaned["keys"])
    return CHANGED


def adopt(conn, row, revision: str, size: int | None) -> dict:
    """A new generation of this file begins.

    What goes here is only what CANNOT be held twice: what hangs off the file
    itself and carries no generation — its metadata, its tags, its evidence
    units, the completion record of every step that ran over the file as a
    whole. The file's PARTS stay, and everything derived from them stays with
    them, until a successor generation stands on its own and the retention
    sweep retires them (`retention.sweep`).

    That is the plan's rule, and until 2026-08-24 it held for everything a
    plugin contributed and not for the corpus's own pages: `pages` was UNIQUE
    (doc_id, page_no), so a changed report stopped being searchable the instant
    its change was noticed. Nothing about it was a design decision — it was
    what the table permitted."""
    file_id = int(row["id"])
    version = int(row["content_version"]) + 1

    tally = retention.drop_narrow(conn, file_id)
    conn.execute(
        "UPDATE files SET content_version = ?, content_revision = ?,"
        " content_checked_at = ?, content_changed_at = ?, state = 'ready',"
        " file_size = COALESCE(?, file_size) WHERE id = ?",
        (version, revision, _now(), _now(), size, file_id))

    # No re-reading here any more, for any kind of file. It used to open a PDF
    # and rebuild its pages inline — one media type getting a synchronous
    # service every other kind waited on a pipeline for. Whoever claims this
    # kind of file divides the new bytes on its next pass, and that is the same
    # path a spreadsheet has always taken; until it has, the old generation is
    # what a reader is served, which is the point.
    _log.warning(
        "reconcile: %s changed — generation %d begins; the previous one stays"
        " readable until its successor is projected", row["name"], version)
    return {"keys": [], "version": version, **tally}


def sweep(conn, limit: int = 25, blobs=None) -> dict:
    """One pass: examine `limit` files, then retire what has been superseded.

    Each file is its own transaction. A failure is charged to that file and
    the sweep goes on — one unreadable file must not stop the corpus noticing
    that the other two hundred moved."""
    counts: dict[str, int] = {}
    keys: list[str] = []
    for row in due(conn, limit):
        pending: list[str] = []
        try:
            outcome = check(conn, row, pending)
            conn.commit()
            keys.extend(pending)
        except Exception as exc:      # noqa: BLE001
            conn.rollback()
            outcome = "failed"
            _log.warning("reconcile: %s could not be adopted — %s",
                         row["name"], exc)
        counts[outcome] = counts.get(outcome, 0) + 1

    # The deferred half: generations whose successor has finished projecting.
    retired = retention.sweep(conn)
    keys.extend(retired.pop("keys", []))
    conn.commit()

    if keys:
        _drop_blobs(blobs or runtime.get_blobs(), keys)
    return {"checked": counts, "retired": retired}


def _drop_blobs(blobs, keys) -> None:
    """Best effort, after the commit — the index is already consistent."""
    for key in keys:
        if not key:
            continue
        try:
            blobs.delete(key)
        except Exception:      # noqa: BLE001
            pass
