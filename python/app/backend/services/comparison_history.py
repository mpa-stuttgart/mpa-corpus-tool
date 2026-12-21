"""History of the direct comparison (service layer) — a signed-in-only feature.

The `/compare` view runs one question through several columns at once, each on
its own answering model and its own data state. Until now that ran in the
browser and nowhere else: a comparison was gone with the next reload, while its
catalog sibling (the overnight lab, backend.data.evals) had been recorded from
the start. This module persists the live side too — what was compared, against
which data state, and what each column answered.

Storage mirrors the chat history (backend.services.chat_history) node for node:
the same payload per turn (answer text, source registry, replay spec, display
timeline), the same incremental writes, the same per-user ownership. One
deliberate difference: a comparison column has NO edit/retry branching, so its
transcript is a LINEAR list ordered by `position` instead of a tree of
parent/active-child pointers. Because the payload is identical, a stored column
can be handed to the agent's chat-resume path unchanged (`column_transcript`)
and continued on a fresh thread.

The columns freeze their axes — model, data state and that state's display name
at the time, and the analysis levels the column reads that state as if it had
been analysed for (`aspects`, None = as computed). A comparison names what it
compared and has to keep naming it after somebody adopts a different state or
renames the pipeline.

An agent turn keeps how long it took (`elapsed_ms`, as the page watched it):
in a comparison the time is one of the things compared, so it is stored with
the answer and written to the log as the turn is saved.

The title is generated once from the shared prompt via the local chat model
(GDPR line — like every other LLM call, in-house), with the truncated prompt as
the fallback.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid

from backend.data import connect
from backend.i18n import DEFAULT as DEFAULT_LANG
from backend.services.chat_history import (PREVIEW_MAX, TITLE_MAX,  # noqa: F401
                                           generate_title)

_log = logging.getLogger("backend.comparison_history")


def _now() -> float:
    return time.time()


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _fallback_title(prompt: str) -> str:
    """First line of the shared prompt, trimmed — what a comparison is called
    until the LLM title lands (and for good if that fails)."""
    first = re.sub(r"\s+", " ", (prompt or "").strip()) or "Vergleich"
    return first[:TITLE_MAX].strip()


# --- Row shapes --------------------------------------------------------------

def _json_or_none(raw):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def _comparison_public(row, preview: str | None = None) -> dict:
    """A comparison summary as the history list consumes it (see
    stores/comparisonHistory). `meta` (lang/filters) is parsed back for the
    restore; None on a parse error."""
    return {"id": row["id"], "title": row["title"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "preview": preview, "meta": _json_or_none(row["meta"])}


def _column_public(row, messages: list[dict]) -> dict:
    return {"id": row["id"], "position": row["position"], "model": row["model"],
            "run_id": row["run_id"], "run_label": row["run_label"],
            "aspects": _aspects_of(row), "messages": messages}


def _aspects_of(row) -> list[str] | None:
    """The levels a column reads its state as if analysed for; None = as
    computed (a column stored before columns had levels too)."""
    value = _json_or_none(row["aspects"])
    return [str(a) for a in value] if isinstance(value, list) else None


def _aspects_json(col: dict) -> str | None:
    aspects = col.get("aspects")
    if aspects is None:
        return None
    return json.dumps(sorted({str(a) for a in aspects}), ensure_ascii=False)


def _node_public(row) -> dict:
    """One turn of a column, in the same shape the chat history returns its
    nodes in — so the frontend can rebuild it with the code it already has."""
    return {"id": row["id"], "role": row["role"], "content": row["content"],
            "sources": _json_or_none(row["sources"]),
            "tools": _json_or_none(row["tool_calls"]),
            "steps": _json_or_none(row["steps"]),
            "references": _json_or_none(row["ref_docs"]),
            "elapsed_ms": row["elapsed_ms"]}


# --- Ownership ---------------------------------------------------------------

def _owned(conn, user_id: str, comparison_id: str):
    row = conn.execute(
        "SELECT * FROM comparisons WHERE id = ? AND user_id = ?",
        (comparison_id, user_id)).fetchone()
    if row is None:
        raise KeyError(comparison_id)
    return row


def _owned_column(conn, comparison_id: str, column_id: str):
    row = conn.execute(
        "SELECT * FROM comparison_columns WHERE comparison_id = ? AND id = ?",
        (comparison_id, column_id)).fetchone()
    if row is None:
        raise KeyError(column_id)
    return row


def _touch(conn, comparison_id: str) -> str:
    now = _iso(_now())
    conn.execute("UPDATE comparisons SET updated_at = ? WHERE id = ?",
                 (now, comparison_id))
    return now


# --- Operations --------------------------------------------------------------

def create_comparison(user_id: str, prompt: str, lang: str = DEFAULT_LANG,
                      filters: dict | None = None,
                      columns: list[dict] | None = None) -> dict:
    """Open a comparison and return its summary IMMEDIATELY — placeholder title
    (the truncated prompt, no LLM), so the row and its `/compare/:id` URL exist
    the moment the run starts; `refine_title` upgrades it in the background.

    `columns` are the panels as they stand at the start ({id, position, model,
    run_id, run_label, aspects}); their turns are added separately
    (add_nodes)."""
    title = _fallback_title(prompt)
    now = _iso(_now())
    cid = uuid.uuid4().hex
    meta = json.dumps({"lang": lang, "filters": filters or None},
                      ensure_ascii=False)
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO comparisons (id, user_id, title, created_at, updated_at,"
            " meta) VALUES (?, ?, ?, ?, ?, ?)", (cid, user_id, title, now, now, meta))
        for col in columns or []:
            _write_column(conn, cid, col, now)
        conn.commit()
        row = conn.execute("SELECT * FROM comparisons WHERE id = ?", (cid,)).fetchone()
        return _comparison_public(row)
    finally:
        conn.close()


def refine_title(user_id: str, comparison_id: str, prompt: str,
                 lang: str = DEFAULT_LANG) -> None:
    """Replace the placeholder title with the LLM-generated one (background task
    after create_comparison returned). Best-effort; `updated_at` stays untouched
    — naming a comparison is not activity in it."""
    title = generate_title(prompt, lang)
    conn = connect()
    try:
        conn.execute(
            "UPDATE comparisons SET title = ? WHERE id = ? AND user_id = ?",
            (title, comparison_id, user_id))
        conn.commit()
    except Exception as exc:  # noqa: BLE001 — a title refresh must never crash
        _log.warning("title refinement failed (%s): %s", comparison_id, exc)
    finally:
        conn.close()


def _write_column(conn, comparison_id: str, col: dict, now: str) -> None:
    """Insert or update one column row (idempotent per id). A model or data-state
    change arrives here as an update — the panel drops its conversation on that
    switch, so `clear_column` follows from the caller."""
    col_id = col.get("id")
    if not col_id:
        return
    model = col.get("model") or ""
    exists = conn.execute(
        "SELECT 1 FROM comparison_columns WHERE comparison_id = ? AND id = ?",
        (comparison_id, col_id)).fetchone()
    if exists:
        conn.execute(
            "UPDATE comparison_columns SET position = ?, model = ?, run_id = ?,"
            " run_label = ?, aspects = ? WHERE comparison_id = ? AND id = ?",
            (int(col.get("position") or 0), model, col.get("run_id"),
             col.get("run_label"), _aspects_json(col), comparison_id, col_id))
    else:
        conn.execute(
            "INSERT INTO comparison_columns (id, comparison_id, position, model,"
            " run_id, run_label, aspects, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (col_id, comparison_id, int(col.get("position") or 0), model,
             col.get("run_id"), col.get("run_label"), _aspects_json(col), now))


def save_column(user_id: str, comparison_id: str, column: dict) -> str:
    """Add a column or update its axes (model / data state / levels / position). Returns
    the new updated_at. KeyError if the comparison is unknown or not owned."""
    conn = connect()
    try:
        _owned(conn, user_id, comparison_id)
        now = _iso(_now())
        _write_column(conn, comparison_id, column, now)
        now = _touch(conn, comparison_id)
        conn.commit()
        return now
    finally:
        conn.close()


def delete_column(user_id: str, comparison_id: str, column_id: str) -> str:
    """Remove a column and its transcript (the panel's X). KeyError if the
    comparison is unknown or not owned."""
    conn = connect()
    try:
        _owned(conn, user_id, comparison_id)
        conn.execute(
            "DELETE FROM comparison_messages WHERE comparison_id = ? AND column_id = ?",
            (comparison_id, column_id))
        conn.execute(
            "DELETE FROM comparison_columns WHERE comparison_id = ? AND id = ?",
            (comparison_id, column_id))
        now = _touch(conn, comparison_id)
        conn.commit()
        return now
    finally:
        conn.close()


def clear_column(user_id: str, comparison_id: str, column_id: str) -> str:
    """Drop a column's transcript but keep the column (the panel's reset, and the
    forced reset when its model or data state changes). KeyError if the
    comparison is unknown or not owned."""
    conn = connect()
    try:
        _owned(conn, user_id, comparison_id)
        conn.execute(
            "DELETE FROM comparison_messages WHERE comparison_id = ? AND column_id = ?",
            (comparison_id, column_id))
        now = _touch(conn, comparison_id)
        conn.commit()
        return now
    finally:
        conn.close()


def add_nodes(user_id: str, comparison_id: str, column_id: str,
              nodes: list[dict]) -> str:
    """Append a turn's message nodes to one column (incremental — only the new
    ones). Each node: {id, role, content, sources?, tools?, steps?, references?,
    elapsed_ms?}. Idempotent per id (a re-sent node updates its payload and
    keeps its place). Returns the new updated_at. KeyError if the comparison or
    column is unknown or not owned."""
    conn = connect()
    try:
        _owned(conn, user_id, comparison_id)
        column = _owned_column(conn, comparison_id, column_id)
        now = _iso(_now())
        row = conn.execute(
            "SELECT MAX(position) AS p FROM comparison_messages"
            " WHERE comparison_id = ? AND column_id = ?",
            (comparison_id, column_id)).fetchone()
        pos = (row["p"] if row and row["p"] is not None else -1) + 1
        for node in nodes:
            row = _node_row(node)
            if row is None:
                continue
            if _write_node(conn, comparison_id, column_id, pos, now, row):
                pos += 1
            if row["elapsed"] is not None:
                _log_turn(comparison_id, column, row["elapsed"], row["steps"])
        now = _touch(conn, comparison_id)
        conn.commit()
        return now
    finally:
        conn.close()


def _dumps_or_none(value) -> str | None:
    return json.dumps(value, ensure_ascii=False) if value else None


def _node_row(node: dict) -> dict | None:
    """The stored form of one message node, or None when it has no id or no
    content."""
    nid = node.get("id")
    content = (node.get("content") or "").strip()
    if not nid or not content:
        return None
    role = "user" if node.get("role") == "user" else "agent"
    # Same split as the chat history: citations, the replay spec and the
    # display timeline belong to agent turns, the attached reports to the
    # prompt that carried them.
    sources = node.get("sources") if role == "agent" else None
    tools = node.get("tools") if role == "agent" else None
    steps = node.get("steps") if role == "agent" else None
    references = node.get("references") if role == "user" else None
    elapsed = node.get("elapsed_ms") if role == "agent" else None
    elapsed = int(elapsed) if elapsed is not None else None
    return {"id": nid, "role": role, "content": content, "steps": steps,
            "elapsed": elapsed,
            "sources_json": _dumps_or_none(sources),
            "tools_json": _dumps_or_none(tools),
            "steps_json": _dumps_or_none(steps),
            "refs_json": _dumps_or_none(references)}


def _write_node(conn, comparison_id: str, column_id: str, pos: int, now: str,
                row: dict) -> bool:
    """Update the node in place or append it at ``pos``; True when appended."""
    nid = row["id"]
    exists = conn.execute(
        "SELECT 1 FROM comparison_messages WHERE comparison_id = ? AND id = ?",
        (comparison_id, nid)).fetchone()
    if exists:
        conn.execute(
            "UPDATE comparison_messages SET content = ?, sources = ?,"
            " tool_calls = ?, steps = ?, ref_docs = ?, elapsed_ms = ?"
            " WHERE comparison_id = ? AND id = ?",
            (row["content"], row["sources_json"], row["tools_json"],
             row["steps_json"], row["refs_json"], row["elapsed"],
             comparison_id, nid))
        return False
    conn.execute(
        "INSERT INTO comparison_messages (id, comparison_id, column_id,"
        " position, role, content, sources, tool_calls, steps, ref_docs,"
        " elapsed_ms, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (nid, comparison_id, column_id, pos, row["role"], row["content"],
         row["sources_json"], row["tools_json"], row["steps_json"],
         row["refs_json"], row["elapsed"], now))
    return True


def _log_turn(comparison_id: str, column, elapsed_ms: int,
              steps: list | None) -> None:
    """One line per timed answer: which column, on what, and how long — with
    the parts the step timeline knows (a model load, the reasoning, the
    tools), so the log answers where the time went without the page."""
    load = thought = tools = 0.0
    calls = 0
    for step in steps or []:
        seconds = step.get("seconds") if isinstance(step, dict) else None
        if not isinstance(seconds, (int, float)):
            continue
        kind = step.get("kind")
        if kind == "model":
            load += seconds
        elif kind == "thinking":
            thought += seconds
        elif kind == "tool":
            tools += seconds
            calls += 1
    _log.info("comparison %s column %s (model %s, run %s, aspects %s): "
              "%.1f s (model load %.1f s, reasoning %.1f s, %d tools %.1f s)",
              comparison_id, column["id"], column["model"], column["run_id"],
              ",".join(_aspects_of(column) or []) or "as computed",
              elapsed_ms / 1000, load, thought, calls, tools)


def list_comparisons(user_id: str, query: str | None = None,
                     limit: int = 100, offset: int = 0) -> list[dict]:
    """The user's comparisons, newest first. With a query, keep only those whose
    title or any turn's content contains it (case-insensitive substring — folded
    in Python, like the chat history, because SQL lower() only folds ASCII). Each
    entry carries a preview = the shared question that started it, truncated."""
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT id, title, created_at, updated_at, meta FROM comparisons"
            " WHERE user_id = ? ORDER BY updated_at DESC", (user_id,)).fetchall()
        if not rows:
            return []
        ids = [r["id"] for r in rows]
        placeholders = ",".join("?" for _ in ids)
        msgs = conn.execute(
            f"SELECT comparison_id, position, role, content FROM comparison_messages"
            f" WHERE comparison_id IN ({placeholders}) ORDER BY position", ids).fetchall()
        haystack: dict[str, list[str]] = {}
        preview: dict[str, str] = {}
        for m in msgs:
            haystack.setdefault(m["comparison_id"], []).append(m["content"] or "")
            # The first user turn of any column is the shared question — every
            # column starts from the same one, so the first hit is the preview.
            if m["role"] == "user" and m["comparison_id"] not in preview:
                preview[m["comparison_id"]] = re.sub(
                    r"\s+", " ", (m["content"] or "").strip())[:PREVIEW_MAX]

        needle = (query or "").strip().casefold()
        out: list[dict] = []
        for r in rows:
            if needle:
                hay = (r["title"] + " " + " ".join(haystack.get(r["id"], []))).casefold()
                if needle not in hay:
                    continue
            out.append(_comparison_public(r, preview.get(r["id"])))
        return out[offset:offset + limit] if (offset or limit) else out
    finally:
        conn.close()


def get_comparison(user_id: str, comparison_id: str) -> dict:
    """A comparison with its columns (left to right) and each column's
    transcript. KeyError if unknown or not owned."""
    conn = connect()
    try:
        row = _owned(conn, user_id, comparison_id)
        cols = conn.execute(
            "SELECT * FROM comparison_columns WHERE comparison_id = ?"
            " ORDER BY position, created_at", (comparison_id,)).fetchall()
        msgs = conn.execute(
            "SELECT * FROM comparison_messages WHERE comparison_id = ?"
            " ORDER BY column_id, position", (comparison_id,)).fetchall()
        by_column: dict[str, list[dict]] = {}
        for m in msgs:
            by_column.setdefault(m["column_id"], []).append(_node_public(m))
        return {**_comparison_public(row),
                "columns": [_column_public(c, by_column.get(c["id"], []))
                            for c in cols]}
    finally:
        conn.close()


def delete_comparison(user_id: str, comparison_id: str) -> None:
    """Delete a comparison with all its columns and turns. KeyError if unknown or
    not owned."""
    conn = connect()
    try:
        _owned(conn, user_id, comparison_id)
        conn.execute("DELETE FROM comparison_messages WHERE comparison_id = ?",
                     (comparison_id,))
        conn.execute("DELETE FROM comparison_columns WHERE comparison_id = ?",
                     (comparison_id,))
        conn.execute("DELETE FROM comparisons WHERE id = ?", (comparison_id,))
        conn.commit()
    finally:
        conn.close()


def column_transcript(user_id: str, comparison_id: str, column_id: str) -> dict:
    """One column's stored conversation in the shape the agent's chat resume
    expects (`meta` + `messages`, root to leaf). The comparison column has no
    branching, so its linear list IS the active path — which is why the resume
    path can be reused unchanged instead of grown a second implementation.

    The column's own frame wins over the comparison's: model, data state and
    the levels it read that state at are what that column ran with, not what
    the view happened to share."""
    conn = connect()
    try:
        row = _owned(conn, user_id, comparison_id)
        col = _owned_column(conn, comparison_id, column_id)
        msgs = conn.execute(
            "SELECT * FROM comparison_messages WHERE comparison_id = ? AND"
            " column_id = ? ORDER BY position", (comparison_id, column_id)).fetchall()
        meta = _json_or_none(row["meta"]) or {}
        return {"id": comparison_id, "title": row["title"],
                "meta": {"lang": meta.get("lang"), "model": col["model"],
                         "filters": meta.get("filters"), "run_id": col["run_id"],
                         "as_if": ({"aspects": _aspects_of(col)}
                                   if _aspects_of(col) is not None else None)},
                "messages": [_node_public(m) for m in msgs]}
    finally:
        conn.close()
