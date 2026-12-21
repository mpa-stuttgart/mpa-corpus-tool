"""Which files changed since the scheduler last looked — the change feed.

Open work is derived (`mpa_corpus.work`): a statement over the corpus, no
bookkeeping about what became stale, healing itself the moment an input says
something new. Asked of the whole corpus for every step on every planning
pass, the statement was the scheduler's whole cost — on 8040 (2026-10-27) the
planner spent minutes counting before it handed out a single slice.

Everything such a statement reads about an item is about ONE file: its parts,
their readings, the step results on them, the file's generation, its aspects,
its project. So the question "what is open" can be asked again of the files
whose rows changed instead of the corpus (`mpa_corpus.backlog`). This module
says which those are, and nothing else.

The database says it, not the writers: a trigger on every table the
derivation reads appends the file a written row belongs to to `file_changes`.
A writer that forgets is how such a feed goes wrong, and the engine has many
writers — so none of them knows about it, the same way none of them computes
`text_key`. The planner side looks at what is there (`look`) and forgets it
only once it has been applied (`ack`): a row a transaction has not committed
yet is not seen and stays for the next look, and a committed one is seen until
the backlog has applied it — at least once, also across a restart (2026-12-18:
a change taken by a process that died before applying it was lost, and a
finished run that relies on the feed alone must not lose one).

Append-only and never updated in place, so two writers on one file never wait
for each other on a row of their own. `EVERYTHING` (file 0) is what a change
no file can answer for appends — which projects a domain holds, the default
group: the backlog sweeps everything again.

A table that is not listed here is a table the derivation must not read: a
new one goes into `ENGINE` (or the host's own list, `watch`) with the file its
rows belong to. The hourly sweep (`backlog.AUDIT_S`) is the backstop for what
slips through, not the mechanism.
"""
from __future__ import annotations

from dataclasses import dataclass

#: The table. `file_id` 0 is `EVERYTHING`.
TABLE = "file_changes"
EVERYTHING = 0

#: An item's file, from a row carrying `item_type`/`item_id`. The file type's
#: items are the files themselves; every other type lives in `items`.
_OF_ITEM = ("SELECT CASE WHEN {row}.item_type = 'mpa/file' THEN {row}.item_id"
            " ELSE (SELECT i.file_id FROM items i WHERE i.id = {row}.item_id)"
            " END AS file_id")
#: The same from a step result, whose target kind for a file is `document`.
_OF_TARGET = ("SELECT CASE WHEN {row}.target_kind = 'document'"
              " THEN {row}.target_id ELSE (SELECT i.file_id FROM items i"
              " WHERE i.id = {row}.target_id) END AS file_id")


def of_project(column: str = "id") -> str:
    """Every file of the project a row names in `column`."""
    return ("SELECT f.id AS file_id FROM files f"
            f" WHERE f.project_id = {{row}}.{column}")


@dataclass(frozen=True)
class Watch:
    """One table the derivation reads, and how a row of it names its file.

    `source` selects `file_id` for one row (`{row}` is NEW or OLD). `columns`
    limits an UPDATE to the ones the derivation reads; empty means any."""
    table: str
    source: str
    columns: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return f"mpa_changed_{self.table}"


def _column(name: str) -> str:
    return f"SELECT {{row}}.{name} AS file_id"


#: The engine's tables (`store/schema_sqlite.sql`). The host adds its own.
ENGINE: tuple[Watch, ...] = (
    # Generation, project, folder-or-not and the aspects a file hands down.
    # Not any column: the change check stamps `content_checked_at` on every
    # file it looks at, and a path rename is nothing a step reads.
    Watch("files", _column("id"),
          ("content_version", "project_id", "content_type", "aspects")),
    Watch("items", _column("file_id")),
    Watch("item_text", _column("file_id")),
    Watch("item_statements", _OF_ITEM),
    Watch("item_vectors", _OF_ITEM),
    Watch("item_visual_vectors", _OF_ITEM),
    Watch("item_exclusions", _OF_ITEM),
    # Not `file_id`: the database fills it in after the row is written
    # (`result_files`), and that is nothing the derivation has not seen.
    Watch("step_results", _OF_TARGET,
          ("step_key", "target_kind", "target_id", "outcome", "detail", "ms",
           "cpu_ms", "created_at")),
    Watch("file_aspects", _column("file_id")),
    Watch("file_attributes", _column("file_id")),
    Watch("file_field_values", _column("file_id")),
    Watch("doc_graphs", _column("file_id")),
    Watch("doc_evidence_vectors", _column("file_id")),
    Watch("projects", of_project(), ("analysis_enabled",)),
    # Which projects a domain holds reads which domains have a pipeline of
    # their own (a group inherits the default one until it makes its own).
    Watch("pipelines", f"SELECT {EVERYTHING} AS file_id", ("domain",)),
)


def _insert(source: str, row: str) -> str:
    return (f"INSERT INTO {TABLE} (file_id) SELECT c.file_id FROM"
            f" ({source.format(row=row)}) c WHERE c.file_id IS NOT NULL;")


def sqlite_triggers(watches: tuple[Watch, ...] = ENGINE) -> str:
    """The triggers, three per table, for `executescript`. Dropped and made
    again on every start, in one transaction, so a changed watch reaches an
    existing database; in SQLite that is cheap and the schema is applied
    once per process."""
    out = ["BEGIN IMMEDIATE;"]
    for w in watches:
        update_of = f" OF {', '.join(w.columns)}" if w.columns else ""
        for suffix, event, body in (
                ("ins", "INSERT", _insert(w.source, "NEW")),
                ("upd", f"UPDATE{update_of}",
                 f"{_insert(w.source, 'OLD')} {_insert(w.source, 'NEW')}"),
                ("del", "DELETE", _insert(w.source, "OLD"))):
            out.append(f"DROP TRIGGER IF EXISTS {w.name}_{suffix};")
            out.append(f"CREATE TRIGGER {w.name}_{suffix} AFTER {event}"
                       f" ON {w.table} BEGIN {body} END;")
    out.append("COMMIT;")
    return "\n".join(out) + "\n"


def postgres_triggers(watches: tuple[Watch, ...] = ENGINE) -> str:
    """A function and a trigger per table. The function is replaced on every
    start (that takes no lock on the table); the trigger is created only when
    the catalog does not have it, or has it on other columns than the watch
    names, because `CREATE TRIGGER` locks the table and a start must not
    queue behind a long read of it."""
    out = []
    for w in watches:
        out.append(
            f"CREATE OR REPLACE FUNCTION {w.name}() RETURNS trigger"
            " LANGUAGE plpgsql AS $fn$ BEGIN"
            f" IF TG_OP <> 'INSERT' THEN {_insert(w.source, 'OLD')} END IF;"
            f" IF TG_OP <> 'DELETE' THEN {_insert(w.source, 'NEW')} END IF;"
            " RETURN NULL; END $fn$;")
        out.append(_postgres_trigger(w))
    return "\n".join(out) + "\n"


def _postgres_trigger(w: Watch) -> str:
    """Create the watch's trigger where it is missing, and again where it
    fires on other columns (`tgattr`, empty for any column)."""
    update_of = f" OF {', '.join(w.columns)}" if w.columns else ""
    names = ", ".join(f"'{c}'" for c in w.columns) or "NULL"
    create = (f"CREATE TRIGGER {w.name} AFTER INSERT OR UPDATE{update_of}"
              f" OR DELETE ON {w.table} FOR EACH ROW EXECUTE FUNCTION"
              f" {w.name}();")
    return (
        "DO $$ DECLARE want int2[]; have int2[]; found boolean; BEGIN"
        " SELECT array_agg(attnum ORDER BY attnum) INTO want"
        f" FROM pg_attribute WHERE attrelid = '{w.table}'::regclass"
        f" AND attname IN ({names});"
        " SELECT true, (SELECT array_agg(a ORDER BY a)"
        " FROM unnest(t.tgattr::int2[]) a) INTO found, have"
        f" FROM pg_trigger t WHERE t.tgname = '{w.name}'"
        f" AND t.tgrelid = '{w.table}'::regclass;"
        f" IF found IS NULL THEN {create}"
        " ELSIF have IS DISTINCT FROM want THEN"
        f" DROP TRIGGER {w.name} ON {w.table}; {create}"
        " END IF; END $$;")


#: Rows one look returns at most. A feed nobody took for a while (the planner
#: was off) is worked off in turns, not in one statement.
TAKE_MAX = 50_000
#: Rows one acknowledging statement removes.
_ACK_CHUNK = 1000


def look(conn) -> tuple[list[int], set[int]]:
    """The changes there are now, without forgetting them: their row ids, to
    `ack` once they have been applied, and the files they name. A row a
    transaction has not committed yet is not seen and is there for the next
    look; one that was seen stays until it is acknowledged, so a process that
    dies between the two hands it to the next one."""
    rows = conn.execute(f"SELECT id, file_id FROM {TABLE} ORDER BY id LIMIT ?",
                        (TAKE_MAX,)).fetchall()
    conn.commit()
    return [int(r[0]) for r in rows], {int(r[1]) for r in rows}


def ack(conn, ids: list[int]) -> None:
    """Forget these rows: what they said has been applied. By id and not up
    to the highest, because a row with a lower id may commit after a higher
    one was seen."""
    for start in range(0, len(ids), _ACK_CHUNK):
        chunk = ids[start:start + _ACK_CHUNK]
        conn.execute(f"DELETE FROM {TABLE} WHERE id IN"
                     f" ({', '.join('?' * len(chunk))})", tuple(chunk))
    conn.commit()


def take(conn) -> set[int]:
    """The files changed since the last take, and forget them at once."""
    ids, files = look(conn)
    ack(conn, ids)
    return files


def mark(conn, files) -> None:
    """Say by hand that files changed — for a write the triggers cannot see."""
    conn.executemany(f"INSERT INTO {TABLE} (file_id) VALUES (?)",
                     [(int(f),) for f in files])


__all__ = ["ENGINE", "EVERYTHING", "TABLE", "Watch", "ack", "look", "mark",
           "of_project", "postgres_triggers", "sqlite_triggers", "take"]
