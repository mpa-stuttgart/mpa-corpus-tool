"""Agent chat history (service layer) — a signed-in-only feature.

Persists the agent conversations of a user so they can be found again later. A
chat is a TREE of message nodes (not a linear list): each node knows its
`parent_id` (the message it follows) and `active_child_id` (which child is on the
active path). Edit/retry append a sibling node under the same parent — another
version of that turn — so a reopened chat keeps its `< 1/2 >` version navigation.
The active path is walked from `chats.active_child_id` along the pointers. Nodes
hold only what is worth searching and re-reading: the user prompts and the agent's
answer text. The model's reasoning and the live step tree are deliberately NOT
stored (feature spec).

Writes are incremental: a turn adds only its new nodes (add_nodes — inserting a
child makes it its parent's active child), a version switch flips one pointer
(set_active). No rewrite of the transcript per turn.

Storage is the index DB behind the store seam (works on SQLite in dev and
Postgres in the deploy) — plain SQL through the same connection facade the rest
of the backend uses. Search is a substring match over title + all node content
(so a match in an inactive branch still finds the chat); the matching runs in
Python for correct Unicode casefolding (SQLite's SQL lower() only folds ASCII),
which is fine because a single user's history is small.

The title is generated once, from the first prompt, via the local chat model
(GDPR line — like every other LLM call, in-house). A failed/empty generation
falls back to a truncated prompt, so a chat is never left without a title.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid

from mpa_corpus import sampling as sampler

from backend.data import connect
from backend.i18n import DEFAULT as DEFAULT_LANG, t
from backend.services.llm import chat as llm_chat

_log = logging.getLogger("backend.chat_history")

# Cap for the auto title (characters) and the list preview (first user prompt).
TITLE_MAX = 80
PREVIEW_MAX = 160


def _now() -> float:
    return time.time()


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


# --- Title generation --------------------------------------------------------

def _fallback_title(prompt: str) -> str:
    """First line of the prompt, trimmed — used verbatim when the LLM title is
    unavailable, so a chat always has something readable in the list."""
    first = re.sub(r"\s+", " ", (prompt or "").strip()) or "Chat"
    return first[:TITLE_MAX].strip()


def generate_title(prompt: str, lang: str = DEFAULT_LANG) -> str:
    """A short chat title from the first prompt via the local chat model. Never
    raises — any LLM/parse issue falls back to the truncated prompt."""
    prompt = (prompt or "").strip()
    if not prompt:
        return "Chat"
    try:
        # think=False and a tiny budget: this is a one-line label, not reasoning.
        res = llm_chat([{"role": "user",
                         "content": t("chat.title_prompt", lang, prompt=prompt[:1000])}],
                       max_tokens=40, sampling=sampler.STRUCTURED,
                       think=False, lang=lang)
        title = re.sub(r"\s+", " ", (res.text or "").strip())
        # Models like to wrap the title in quotes or prefix "Titel:" — strip that,
        # and drop a trailing period so it stays keyword-like, not a sentence.
        title = title.strip('"\'“”').strip()
        title = re.sub(r"^(titel|title)\s*[:\-]\s*", "", title, flags=re.I).strip()
        title = title.rstrip(".").strip()
        if title:
            return title[:TITLE_MAX].strip()
    except Exception as exc:  # noqa: BLE001 — a missing title must never break saving
        _log.warning("title generation failed, using the short form: %s", exc)
    return _fallback_title(prompt)


# --- Row shapes --------------------------------------------------------------

def _chat_public(row, preview: str | None = None) -> dict:
    """A chat summary as the frontend list consumes it (see stores/chatHistory).
    `meta` (lang/model/filters) is parsed back for the resume path; None on old
    rows or a parse error."""
    return {"id": row["id"], "title": row["title"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "preview": preview, "meta": _json_field(row, "meta")}


def _json_field(row, key):
    """Parse a JSON text column back to an object, tolerant of NULL / old rows /
    a missing column (returns None)."""
    raw = row[key] if key in row.keys() else None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def _json_or_none(raw):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def _node_public(row) -> dict:
    """One message node as the frontend rebuilds the tree from (id + parent +
    active-child pointers + payload)."""
    return {"id": row["id"], "parent_id": row["parent_id"],
            "active_child_id": row["active_child_id"],
            "role": row["role"], "content": row["content"],
            "sources": _json_or_none(row["sources"]),
            "tools": _json_or_none(row["tool_calls"]),
            "steps": _json_or_none(row["steps"]),
            # Input sources the user attached to a prompt (user turns only); the
            # frontend shows them in the sources list's "referenced" section.
            "references": _json_or_none(row["ref_docs"] if "ref_docs" in row.keys() else None)}


def mark_dead_citations(conn, nodes: list[dict],
                        written_at: dict[str, str]) -> None:
    """Say which of a chat's citations no longer point at what they quoted.

    A citation names a report and a page. Both survive a file being re-read —
    page 7 of that report still exists — which is exactly what makes this
    dangerous: the passage the answer quoted may not be on it any more, and
    nothing about the rendering would look wrong. Since stage 4b the corpus
    keeps one generation of a file, so the earlier bytes are genuinely gone.

    Two ways to know, and the older chats need the second one:

      by generation  — since stage 7 a citation carries the file and the
                       GENERATION it was written against. A stored version
                       below the file's current one is dead, full stop: no
                       clock, no ordering, nothing to be off by.
      by timestamp   — everything cited before that existed carries a report
                       name and a page. `files.content_changed_at` against the
                       message's own `created_at` dates those, which is why
                       nobody had to have the foresight to stamp them.

    Two marks, and they are different facts:

      dead    — the file has been re-read since this was written. What is on
                that page now is not what was quoted.
      missing — the holder no longer has the file at all. The page cannot be
                opened, whatever it says."""
    def cited(node) -> list[dict]:
        return [s for s in (node["sources"] or ()) if isinstance(s, dict)]

    names = sorted({s["file"] for node in nodes for s in cited(node)
                    if s.get("file")})
    ids = sorted({int(s["file_id"]) for node in nodes for s in cited(node)
                  if s.get("file_id") is not None})
    if not names and not ids:
        return

    by_name: dict[str, dict] = {}
    by_id: dict[int, dict] = {}
    # Only what the asker may still read (2026-10-14): a citation into a
    # project they no longer see says nothing about that file, not even
    # whether it changed.
    from backend.data.search import shared
    seen, seen_params = shared.holdings_sql()
    for column, wanted, into in (("filename", names, by_name),
                                 ("id", ids, by_id)):
        for start in range(0, len(wanted), 500):
            piece = wanted[start:start + 500]
            marks = ",".join("?" for _ in piece)
            for row in conn.execute(
                    f"SELECT d.id, d.filename, d.content_version,"
                    f" d.content_changed_at, d.state FROM files d"
                    f" WHERE d.{column} IN ({marks}){seen}",
                    (*piece, *seen_params)):
                into[row[column]] = {"version": row["content_version"],
                                     "changed": row["content_changed_at"],
                                     "state": row["state"]}

    for node in nodes:
        written = written_at.get(node["id"]) or ""
        for source in cited(node):
            file_id = source.get("file_id")
            fact = (by_id.get(int(file_id)) if file_id is not None
                    else by_name.get(source.get("file")))
            if not fact:
                continue
            cited = source.get("file_version")
            if cited is not None and fact["version"] is not None:
                if int(cited) < int(fact["version"]):
                    source["dead"] = True
            elif fact["changed"] and written and fact["changed"] > written:
                source["dead"] = True
            if fact["state"] == "missing":
                source["missing"] = True


def _active_path(nodes: list[dict], active_root_id: str | None) -> list[dict]:
    """The active conversation as a flat, ordered list: start at the active root
    and follow each node's `active_child_id`. Used for the resume transcript and
    the list preview — the inactive branches are not part of it. Guards against a
    cyclic/broken pointer chain (never loops forever)."""
    by_id = {n["id"]: n for n in nodes}
    out: list[dict] = []
    seen: set[str] = set()
    cur = active_root_id
    while cur and cur in by_id and cur not in seen:
        seen.add(cur)
        node = by_id[cur]
        out.append(node)
        cur = node["active_child_id"]
    return out


# --- Operations --------------------------------------------------------------

def create_chat(user_id: str, prompt: str, lang: str = DEFAULT_LANG,
                model: str | None = None, filters: dict | None = None,
                fork_of: dict | None = None, run_id: int | None = None,
                group_id: int | None = None) -> dict:
    """Create an empty chat and return its summary IMMEDIATELY. The title starts as
    the truncated prompt (fast, no LLM) so the row — and its `/chat/:id` URL —
    exists the moment the user hits enter; `refine_title` upgrades it to the
    LLM-generated title in the background. Message nodes are added separately
    (add_nodes). `meta` (lang/model/filters/run) is stored so a later resume keeps
    the same frame — including the DATA STATE the research ran on, or continuing
    an old chat would quietly answer out of whichever state is adopted today.
    `fork_of` ({id, title}) records the origin chat when this one is a fork, so
    its timeline can show a clickable "fork of …" divider. `group_id` is the
    group it reads in (2026-10-15), the one its person is in now."""
    title = _fallback_title(prompt)
    now = _iso(_now())
    cid = uuid.uuid4().hex
    meta = json.dumps({"lang": lang, "model": model, "filters": filters or None,
                       "forkOf": fork_of or None, "run_id": run_id},
                      ensure_ascii=False)
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO chats (id, user_id, title, created_at, updated_at, meta,"
            " group_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cid, user_id, title, now, now, meta, group_id))
        conn.commit()
        row = conn.execute("SELECT * FROM chats WHERE id = ?", (cid,)).fetchone()
        return _chat_public(row)
    finally:
        conn.close()


def refine_title(user_id: str, chat_id: str, prompt: str,
                 lang: str = DEFAULT_LANG) -> None:
    """Replace a freshly created chat's placeholder title with the LLM-generated
    one (run as a background task after create_chat returns, so it never delays the
    chat becoming visible). Best-effort: any failure leaves the fallback title in
    place. Only touches a chat the user owns; `updated_at` is left unchanged (a
    title refinement is not conversation activity)."""
    title = generate_title(prompt, lang)
    conn = connect()
    try:
        conn.execute("UPDATE chats SET title = ? WHERE id = ? AND user_id = ?",
                     (title, chat_id, user_id))
        conn.commit()
    except Exception as exc:  # noqa: BLE001 — a title refresh must never crash
        _log.warning("title refinement failed (%s): %s", chat_id, exc)
    finally:
        conn.close()


def _owned_chat(conn, user_id: str, chat_id: str):
    row = conn.execute("SELECT * FROM chats WHERE id = ? AND user_id = ?",
                       (chat_id, user_id)).fetchone()
    if row is None:
        raise KeyError(chat_id)
    return row


def _set_active_child(conn, chat_id: str, parent_id: str | None,
                      child_id: str | None) -> None:
    """Point a branch node at its active child (parent_id NULL = the chat's active
    root). Incremental: one pointer, no rewrite of the path."""
    if parent_id is None:
        conn.execute("UPDATE chats SET active_child_id = ? WHERE id = ?",
                     (child_id, chat_id))
    else:
        conn.execute(
            "UPDATE chat_messages SET active_child_id = ? WHERE id = ? AND chat_id = ?",
            (child_id, parent_id, chat_id))


def add_nodes(user_id: str, chat_id: str, nodes: list[dict]) -> str:
    """Append message nodes to a chat's tree (incremental — only the new nodes of
    a turn, parents already stored). Each node: {id, parent_id, role, content,
    sources?, tools?, steps?}. Inserting a node also makes it its parent's active
    child (an appended turn / a fresh edit becomes the visible one). Idempotent
    per id (re-inserting an existing node updates its payload, keeps its pointer).
    Returns the new updated_at. KeyError if the chat is unknown or not owned."""
    conn = connect()
    try:
        _owned_chat(conn, user_id, chat_id)
        now = _iso(_now())
        for node in nodes:
            nid = node.get("id")
            content = (node.get("content") or "").strip()
            if not nid or not content:
                continue
            role = "user" if node.get("role") == "user" else "agent"
            parent_id = node.get("parent_id") or None
            sources = node.get("sources") if role == "agent" else None
            # The turn's tool calls as a replay spec (tool + args), NOT the fat
            # results — chat resume re-derives them (see agent.resume_session).
            tools = node.get("tools") if role == "agent" else None
            # Compact display timeline (thinking + tool rows with durations) so a
            # reopened chat can show the actions/thinking, not just the answer.
            steps = node.get("steps") if role == "agent" else None
            # Reports the user attached to the prompt (user turns only) — the
            # input side of the sources list, kept apart from the agent's finds.
            references = node.get("references") if role == "user" else None
            sources_json = json.dumps(sources, ensure_ascii=False) if sources else None
            tools_json = json.dumps(tools, ensure_ascii=False) if tools else None
            steps_json = json.dumps(steps, ensure_ascii=False) if steps else None
            refs_json = json.dumps(references, ensure_ascii=False) if references else None
            exists = conn.execute(
                "SELECT 1 FROM chat_messages WHERE id = ? AND chat_id = ?",
                (nid, chat_id)).fetchone()
            if exists:
                conn.execute(
                    "UPDATE chat_messages SET content = ?, sources = ?,"
                    " tool_calls = ?, steps = ?, ref_docs = ?"
                    " WHERE id = ? AND chat_id = ?",
                    (content, sources_json, tools_json, steps_json, refs_json,
                     nid, chat_id))
            else:
                conn.execute(
                    "INSERT INTO chat_messages (id, chat_id, parent_id,"
                    " active_child_id, role, content, sources, tool_calls, steps,"
                    " ref_docs, created_at)"
                    " VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)",
                    (nid, chat_id, parent_id, role, content, sources_json,
                     tools_json, steps_json, refs_json, now))
                # An appended child becomes the active branch of its parent.
                _set_active_child(conn, chat_id, parent_id, nid)
        conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now, chat_id))
        conn.commit()
        return now
    finally:
        conn.close()


def set_active(user_id: str, chat_id: str, parent_id: str | None,
               child_id: str | None) -> str:
    """Switch which child of a branch point is on the active path (the `< 1/2 >`
    version switcher). parent_id NULL switches the active root. Bumps updated_at.
    KeyError if the chat is unknown or not owned."""
    conn = connect()
    try:
        _owned_chat(conn, user_id, chat_id)
        _set_active_child(conn, chat_id, parent_id, child_id)
        now = _iso(_now())
        conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now, chat_id))
        conn.commit()
        return now
    finally:
        conn.close()


def list_chats(user_id: str, query: str | None = None,
               limit: int = 100, offset: int = 0,
               group_id: int | None = None) -> list[dict]:
    """The user's chats, newest first — with `group_id`, only the ones that
    read in that group (2026-10-15). With a query, keep only chats whose title or any message content
    contains it (case-insensitive substring). Each entry carries a preview =
    the first user prompt, truncated."""
    conn = connect()
    try:
        where, params = "user_id = ?", [user_id]
        if group_id is not None:
            where += " AND group_id = ?"
            params += [int(group_id)]
        chats = conn.execute(
            "SELECT id, title, created_at, updated_at, active_child_id FROM chats"
            f" WHERE {where} ORDER BY updated_at DESC", params).fetchall()
        if not chats:
            return []
        ids = [c["id"] for c in chats]
        placeholders = ",".join("?" for _ in ids)
        msgs = conn.execute(
            f"SELECT chat_id, id, content FROM chat_messages"
            f" WHERE chat_id IN ({placeholders})", ids).fetchall()
        # Search runs over ALL nodes (every version), so a match in an inactive
        # branch still finds the chat. The preview is the active root prompt.
        haystack: dict[str, list[str]] = {}
        by_key: dict[tuple[str, str], str] = {}
        for m in msgs:
            haystack.setdefault(m["chat_id"], []).append(m["content"] or "")
            by_key[(m["chat_id"], m["id"])] = m["content"] or ""
        preview: dict[str, str] = {}
        for c in chats:
            content = by_key.get((c["id"], c["active_child_id"]))
            if content:
                preview[c["id"]] = re.sub(r"\s+", " ", content.strip())[:PREVIEW_MAX]

        needle = (query or "").strip().casefold()
        out: list[dict] = []
        for c in chats:
            if needle:
                hay = (c["title"] + " " + " ".join(haystack.get(c["id"], []))).casefold()
                if needle not in hay:
                    continue
            out.append(_chat_public(c, preview.get(c["id"])))
        return out[offset:offset + limit] if (offset or limit) else out
    finally:
        conn.close()


def get_chat(user_id: str, chat_id: str) -> dict:
    """A chat with its full node tree and the active path. `nodes` (all versions,
    with parent/active-child pointers) lets the frontend rebuild the version
    navigation; `messages` is the flat active path (root → leaf) for the resume
    transcript and back-compat. `group_id` is the group it reads in, for the
    page to read there too. KeyError if unknown/not owned."""
    conn = connect()
    try:
        chat = _owned_chat(conn, user_id, chat_id)
        group_id = chat["group_id"]
        rows = conn.execute(
            "SELECT id, parent_id, active_child_id, role, content, sources,"
            " tool_calls, steps, ref_docs, created_at"
            " FROM chat_messages WHERE chat_id = ?"
            " ORDER BY created_at", (chat_id,)).fetchall()
        nodes = [_node_public(r) for r in rows]
        # A citation into bytes that have since been replaced is not rendered as
        # if it still held — see mark_dead_citations.
        mark_dead_citations(conn, nodes,
                            {r["id"]: r["created_at"] for r in rows})
        active_root = chat["active_child_id"] if "active_child_id" in chat.keys() else None
        return {**_chat_public(chat),
                "group_id": group_id,
                "active_child_id": active_root,
                "nodes": nodes,
                "messages": _active_path(nodes, active_root)}
    finally:
        conn.close()


def delete_chat(user_id: str, chat_id: str) -> None:
    """Delete a chat and its messages. KeyError if unknown/not owned."""
    conn = connect()
    try:
        _owned_chat(conn, user_id, chat_id)
        conn.execute("DELETE FROM chat_messages WHERE chat_id = ?", (chat_id,))
        conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
        conn.commit()
    finally:
        conn.close()
