"""Task-text notes appended to a turn: active UI filters and `#`-referenced docs.

Split out of the former classic engine (backend.services.agent) when it was
removed — the LangGraph engine is the only remaining consumer. Both helpers turn
request context into a short German note glued onto the user's task so the model
knows the frame it searches in and which documents to treat as priority sources
(see the system prompt).
"""
from __future__ import annotations

from backend.data import connect
from backend.data.search import shared
from backend.i18n import t


def _filter_note(filters: dict, lang: str) -> str:
    """Active UI filters as a note in the task text — the agent should know the
    frame it searches in (the application also happens hard in the search tool, so
    no search run loses the frame)."""
    # A key with a leading underscore is the server's, not a filter anybody
    # set (`shared.CHAT_FILES`, the query AST, the data state).
    parts = ", ".join(f"{t('agent.filter_label.' + k, lang)}: {v}"
                      for k, v in filters.items() if not k.startswith("_"))
    if not parts:
        return ""
    return t("agent.filter_note", lang, filters=parts)


def _name(fact: dict, lang: str) -> str:
    """What a declared fact is CALLED, in the turn's language."""
    names = fact.get("name") or {}
    return (names.get(lang) or names.get("de") or names.get("en-US")
            or fact.get("id") or "")


def _reference_note(files: list[str] | None, lang: str,
                    chat_files: list[int] | tuple[int, ...] = ()) -> str:
    """Documents the user referenced with `#` as a note in the turn's task — the
    agent should treat them as priority sources (see the system prompt). Each
    known filename is listed with the facts this corpus declares NAME a report
    (`mpa_corpus.fields`, `display="line"`), so the model recognizes them;
    unknown filenames are silently skipped. Returns '' when nothing resolves
    (no note, no behavior change).

    It listed the project, the MPA number, the type and the client — four of
    the MPA's own facts, spelled here, with the German labels in the f-strings
    around them.

    A reference is matched by every name a file has (`tools._file_rows`), not
    by `filename` alone: a file in the tree has only a name and a path, and a
    file put into the chat is referred to by its path in the uploads
    (`Chat-Uploads/<person>/<file>`) — both were silently left out. A chat's
    own files (`chat_files`) are found and said to be that; nobody else's
    are."""
    if not files:
        return ""
    conn = connect()
    try:
        state = shared.with_state(conn, None)
        lines, seen = [], set()
        for f in files:
            if not f or f in seen:
                continue
            seen.add(f)
            seen_sql, seen_params = shared.holdings_sql(
                {shared.CHAT_FILES: list(chat_files)})
            row = conn.execute(
                f"""SELECT d.id, (EXISTS (SELECT 1 FROM items i
                          WHERE i.file_id = d.id) OR EXISTS (SELECT 1
                          FROM item_text it WHERE it.file_id = d.id)) AS divided
                          {shared.facts_sql(state)}
                   FROM files d WHERE (d.filename = ? OR d.name = ?
                     OR d.path_in_project = ?
                     OR (SELECT p.name FROM projects p WHERE p.id = d.project_id)
                        || '/' || d.path_in_project = ?){seen_sql}""",
                (f, f, f, f, *seen_params)).fetchone()
            if row is None:
                continue
            parts = [f"{_name(fact, lang)}: {fact['value']}"
                     for fact in shared.as_hit(row, state)["facts"]]
            if int(row["id"]) in {int(i) for i in chat_files}:
                parts.insert(0, t("agent.reference_chat_file", lang))
                if not row["divided"]:
                    # Analysed only when asked for: the agent has to know that
                    # before its first read comes back empty.
                    parts.insert(1, t("agent.file.unanalysed", lang, file=f))
            lines.append(f"- {f}"
                         + (f" ({', '.join(parts)})" if parts else ""))

    finally:
        conn.close()
    if not lines:
        return ""
    return t("agent.reference_note", lang, docs="\n".join(lines))
