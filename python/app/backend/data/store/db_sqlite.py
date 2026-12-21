"""SQLite backend of the report index (default, local development).

One file (data/mpa.db), the areas:
  projects/files   - a project is a multi-level tree of files; a folder is a
                     file row with content_type 'inode/directory'
  items            - every addressable part of a file: a report's pages, a
                     crop out of one, whatever a plugin divides a file into
  item_text        - what each of them says, and what its maker called it
  items_fts        - FTS5 full-text index (BM25) over item_text
  register         - order register (MPA no -> research project)
  query_log        - query log (basis of the retrieval evaluation)
  item_vectors     - what an item is worth as a vector, per producing step
  pipelines/runs   - the analysis graph an operator draws, and the versions of
                     it that computed (every derived row is keyed by the
                     step_key of the node that wrote it)
  chats/eval       - agent history, comparisons, retrieval evaluation

Everything model-derived (file_attributes, items, item_vectors) is keyed by the
producing step, so several configurations coexist without overwriting each
other. Which of them the app READS is decided by a projection step
(`store.attributes` -> `file_field_values`, `item_text`), never resolved inside
a query.

This script is the WHOLE SQLite schema: it is applied with `CREATE ... IF NOT
EXISTS` on every first connect, and the go-forward migration chain beside it
(backend.data.migrate) is empty. A schema change goes here, into `PG_SCHEMA`
for the Postgres backend, and into the package's own `schema_sqlite.sql` -- and
into a numbered migration as well, once there is a deployed database that has
to be carried forward rather than built.

`item_text.text` always holds the best available text of a part: the reading
a projection step published out of the candidates in `item_statements`. `items_fts`
is external content over it and is written in the same statement.

This is the SQLite backend behind the store seam (MPA_DB_BACKEND=sqlite). The
Postgres backend is a separate stage (store.db_postgres), because the
search ladder (search.py) is built entirely on FTS5.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .config import SQLITE_PATH

DB_PATH = SQLITE_PATH

#: Columns added to tables that a deployed database already has. `CREATE TABLE
#: IF NOT EXISTS` never reaches an existing table, so each of these is added on
#: its own: here behind a `PRAGMA table_info` check, in Postgres as
#: `ADD COLUMN IF NOT EXISTS` (db_postgres.PG_SCHEMA). The definitions are the
#: ones in SCHEMA; a new column on an existing table goes into this list too.
#: Empty after the fresh install of 2026-10-15; since then a chat knows the
#: group it reads in, a pipeline the group whose holdings it analyses, an
#: edge into a merge its precedence (2026-11-03), and an account where it
#: comes from (2026-11-06), and a file the scope its source set
#: (2026-12-15).
ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("chats", "group_id", "INTEGER"),
    ("pipelines", "domain", "INTEGER"),
    # The description a draft's keys were computed with (2026-11-30).
    ("pipelines", "holdings", "TEXT"),
    ("pipeline_edges", "precedence", "INTEGER NOT NULL DEFAULT 0"),
    # Accounts from a directory sign-in, and directory groups (2026-11-06).
    ("users", "source", "TEXT NOT NULL DEFAULT 'local'"),
    ("users", "kind", "TEXT NOT NULL DEFAULT 'person'"),
    ("users", "external_id", "TEXT"),
    ("users", "display_name", "TEXT"),
    ("users", "last_seen", "TEXT"),
    # The scope a directory agent's rules set for a file (2026-12-15).
    ("files", "source_aspects", "TEXT"),
    ("step_results", "cpu_ms", "INTEGER"),
    # Estimated model tokens, said as such (2026-12-16).
    ("usage_tokens", "estimated_prompt_tokens", "INTEGER NOT NULL DEFAULT 0"),
    ("usage_tokens", "estimated_completion_tokens",
     "INTEGER NOT NULL DEFAULT 0"),
)

#: What a pending count compares instead of a text (`statements.pick_sql`,
#: `work._composed_sql`, the text half of `store.item`). Postgres keeps the md5
#: (db_postgres.TEXT_KEY), so the comparison never detoasts a reading; SQLite
#: has neither md5 nor TOAST and keeps the text itself, virtual. NULL for an
#: empty text in both, which is the `NULLIF(text, '')` the comparison needs.
TEXT_KEY = "TEXT GENERATED ALWAYS AS (NULLIF(text, '')) VIRTUAL"

#: Columns the two dialects define differently: (table, column, definition
#: here). Postgres lists its own definitions (db_postgres.DIALECT_COLUMNS).
DIALECT_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("item_statements", "text_key", TEXT_KEY),
    ("item_text", "text_key", TEXT_KEY),
    # A step result's file (2026-12-18, `mpa_corpus.result_files`): a file id,
    # which Postgres keeps as BIGINT.
    ("step_results", "file_id", "INTEGER"),
)


def add_missing_columns(conn, columns=None) -> None:
    for table, column, ddl in ((*ADDED_COLUMNS, *DIALECT_COLUMNS)
                               if columns is None else columns):
        # `table_xinfo`: `table_info` leaves out generated columns.
        have = {r[1] for r in conn.execute(f"PRAGMA table_xinfo({table})")}
        if column not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

SCHEMA = """
-- Runtime configuration the operator changes while it runs (which model, the
-- model brake, the primary pipeline, the adopted data state). The deployment
-- configuration is env and lives in store.config. See backend.data.app_settings.
CREATE TABLE IF NOT EXISTS app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS projects (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT,
    primary_file_id INTEGER,        -- the file the UI opens and whose extracted
                                    -- metadata stands for the project; NULL is
                                    -- allowed. No FK: the two tables reference
                                    -- each other and one direction must be loose.
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    -- Where this project comes FROM (stage 9). NULL for one that lives here:
    -- files uploaded into the corpus, held by the built-in store. Otherwise
    -- the plugin that owns the source, the instance of it that holds this one
    -- (`dir` is a kind of holder; the laptop and the file server are two), and
    -- the path inside that holder the project is bound to.
    -- The BASE set of aspects every file in this project is analysed for
    -- (`mpa_corpus.aspects`), as a JSON array. NULL means none were chosen, and
    -- then only the steps no aspect gates at all run. What a file finally gets
    -- is this plus what the file and every folder above it add, resolved into
    -- file_aspects.
    aspects         TEXT,
    -- Whether the regular pipeline runs pick this project up at all. 0 keeps
    -- the scheduler off every file in it (`aspects.paused_sql`) and removes
    -- nothing; a demand for one thing in it still runs.
    analysis_enabled INTEGER NOT NULL DEFAULT 1,
    -- 1 for a project whose files are not holdings: the chat uploads
    -- (`services.corpus.uploads`). Analysed like any other, but no list,
    -- search or project page shows them; a file in it is seen only by the
    -- conversation that referenced it (`shared.holdings_sql`).
    private         INTEGER NOT NULL DEFAULT 0,
    -- The access group the project belongs to (`access_groups`, 2026-10-14):
    -- its members read it, its admins change it. Every holding names one
    -- (2026-11-13: no default group any more; a door that knows no group makes
    -- no project). NULL only for the private chat uploads, which nobody reads
    -- as a project. No FK, like primary_file_id: the groups are declared
    -- further down.
    group_id        INTEGER,
    source_plugin   TEXT,
    source_instance TEXT,
    source_path     TEXT
);

-- A directory a person took OUT of the corpus (stage 9). An agent may offer a
-- directory with `create = "auto"`, which means the host makes the project for
-- it by itself; deleting that project would otherwise be undone by the agent's
-- next reconnect. This is the row that says "not again" — written when a bound
-- project is deleted, removed when somebody binds the same directory by hand.
-- It is a DECISION and not a state, which is why it is here and not in memory
-- beside the connection.
CREATE TABLE IF NOT EXISTS mirror_declined (
    plugin_id   TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    path        TEXT NOT NULL,
    declined_at TEXT NOT NULL,
    PRIMARY KEY (plugin_id, instance_id, path)
);

CREATE TABLE IF NOT EXISTS files (
    id              INTEGER PRIMARY KEY,
    project_id      INTEGER NOT NULL REFERENCES projects(id),
    parent_id       INTEGER REFERENCES files(id),  -- NULL = at the project root
    name            TEXT NOT NULL,      -- leaf name in the tree, renameable
    path_in_project TEXT NOT NULL,      -- '/'-joined ancestors + name
    content_type    TEXT NOT NULL,      -- 'inode/directory' for a folder

    storage_plugin  TEXT,               -- who holds the bytes; NULL for folders
    storage_ref     TEXT,               -- that holder's key; NULL for folders
    content_version INTEGER NOT NULL DEFAULT 1,
    content_revision   TEXT,   -- the holder's own revision for those bytes
    content_checked_at TEXT,   -- when reconciliation last asked
    content_changed_at TEXT,   -- when the bytes last moved under us
    state           TEXT NOT NULL DEFAULT 'ready',  -- ready | pending | missing
    -- What this row ADDS to its project's base set, as a JSON array; NULL adds
    -- nothing. Set on a directory row as well -- a folder annotated here hands
    -- its aspects to everything beneath it, which is the only way annotating
    -- hundreds of files stays practical. On a file whose source set its
    -- scope it REPLACES that scope instead: NULL follows the source, '[]' is
    -- analysed for nothing.
    aspects     TEXT,
    -- The file's default scope as a rule of its source set it (a directory
    -- agent's `files:` rules), a JSON array; NULL = no rule did, the
    -- project's base applies (`aspects.base_of`). Written only by the mirror.
    source_aspects TEXT,
    sort_index      INTEGER NOT NULL DEFAULT 0,  -- placement among siblings;
                                    -- 0 = nobody placed it, natural order wins

    filename    TEXT,               -- the name the file arrived under
    mpa_no      TEXT,               -- order/report number parsed from it
    doc_type    TEXT,               -- report, final report, student thesis, ...
    title_guess TEXT,               -- rest of the filename as a title heuristic
    parts       INTEGER,            -- how many parts the subdivision made
    part_type   TEXT,               -- the content type of those parts; what
                                    -- decides whether `parts` reads as pages,
                                    -- sheets or slides (mpa_corpus.items)
    native_chars INTEGER DEFAULT 0, -- chars per part the file's OWN text yields
    file_size   INTEGER,
    order_no    TEXT,               -- matched number from the order register
    project     TEXT,               -- project description from the register --
                                    -- the MPA's word, unrelated to project_id
    inserted_at TEXT,               -- ISO-8601 UTC when indexed; the "as-of"
                                    -- corpus marker for deterministic chat replay
                                    -- for scans; NULL = use storage_ref

    UNIQUE (project_id, path_in_project)
);
-- What the index loop asks of every blob key it lists: is it claimed
-- (`blob_refs.claimed`). Partial, like the question.
CREATE INDEX IF NOT EXISTS idx_files_storage_ref ON files (storage_ref)
    WHERE storage_ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_files_project ON files (project_id);
CREATE INDEX IF NOT EXISTS idx_files_parent ON files (parent_id);
CREATE INDEX IF NOT EXISTS idx_files_filename ON files (filename);
-- Copies are found by revision first (`copies.candidates`).
CREATE INDEX IF NOT EXISTS idx_files_revision ON files (content_revision)
    WHERE content_revision IS NOT NULL AND content_revision <> '';
-- A file's bytes, hashed whole once per generation (`mpa_corpus.copies`):
-- what proves two files with the same owner, revision and media type copies
-- of one another. A holder's revision is only the candidate — the directory
-- agent's default reads the size and the first and last 64 KiB.
CREATE TABLE IF NOT EXISTS file_digests (
    file_id      INTEGER NOT NULL,
    file_version INTEGER NOT NULL,
    digest       TEXT NOT NULL,
    PRIMARY KEY (file_id, file_version)
);
-- A project's files without its folders, in id order: what the listing
-- falls back to for a project with no primary file (every mirrored one) and
-- what every per-project file count reads. Without it `MIN(id)` walks the
-- primary key across every other project's rows.
CREATE INDEX IF NOT EXISTS idx_files_project_leaf ON files (project_id, id)
    WHERE content_type <> 'inode/directory';

-- The RESOLVED aspect set per file: project base, plus every folder above it,
-- plus the file's own. Written by `aspects_store.resolve`, never by hand.
--
-- Denormalised on purpose. The gating clause runs in `work.pending_sql`, which
-- the scheduler evaluates per node per tick over hundreds of thousands of rows;
-- a recursive walk up `files.parent_id` per item is not payable there. This is
-- the shape `item_exclusions` already has for the same reason -- one EXISTS
-- clause both dialects take.
--
-- `source` is not decoration: it carries the answer to "why is this being
-- computed?" and tells a standing configuration apart from a one-off. A row per
-- source, so removing a folder's annotation cannot silently take away what the
-- project's base granted.
CREATE TABLE IF NOT EXISTS file_aspects (
    file_id    INTEGER NOT NULL REFERENCES files(id),
    aspect     TEXT NOT NULL,
    source     TEXT NOT NULL,      -- project | source | folder | file
    granted_at TEXT NOT NULL,
    PRIMARY KEY (file_id, aspect, source)
);
CREATE INDEX IF NOT EXISTS idx_file_aspects_aspect
    ON file_aspects (aspect, file_id);




CREATE TABLE IF NOT EXISTS items (
    id           INTEGER PRIMARY KEY,
    file_id      INTEGER NOT NULL REFERENCES files(id),
    file_version INTEGER NOT NULL DEFAULT 1,   -- the file revision it belongs to
    type         TEXT NOT NULL,      -- a content type id ('pdf/page', …)
    parent_id    INTEGER,           -- the item this one hangs off, NULL for
                                    -- one that hangs off the file. No foreign
                                    -- key: it pointed into `pages` until the
                                    -- pages became items (2026-08-24)
    ordinal      INTEGER NOT NULL DEFAULT 0,    -- order within the parent
    locator      TEXT,               -- JSON, shape declared by the content type;
                                     -- the host stores it and never parses it
    step_key     TEXT,               -- producing step; NULL = structural
    blob_ref     TEXT,               -- bytes of this item alone (a crop), if any
    meta_json    TEXT,
    created_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_file ON items (file_id, type, ordinal);
CREATE INDEX IF NOT EXISTS idx_items_type ON items (type);
CREATE INDEX IF NOT EXISTS idx_items_parent ON items (parent_id);
CREATE INDEX IF NOT EXISTS idx_items_step ON items (step_key);
CREATE INDEX IF NOT EXISTS idx_items_blob ON items (blob_ref)
    WHERE blob_ref IS NOT NULL AND blob_ref != '';

CREATE TABLE IF NOT EXISTS file_renditions (
    file_id      INTEGER NOT NULL REFERENCES files(id),
    file_version INTEGER NOT NULL DEFAULT 1,
    kind         TEXT NOT NULL,      -- 'searchable', 'preview', …
    step_key     TEXT NOT NULL,
    media_type   TEXT NOT NULL,
    blob_ref     TEXT NOT NULL,
    live         INTEGER NOT NULL DEFAULT 0,
    detail       TEXT,
    created_at   TEXT,
    PRIMARY KEY (file_id, file_version, kind, step_key)
);
CREATE INDEX IF NOT EXISTS idx_file_renditions_blob ON file_renditions (blob_ref)
    WHERE blob_ref IS NOT NULL AND blob_ref != '';
CREATE INDEX IF NOT EXISTS idx_file_renditions_live
    ON file_renditions (file_id, kind, live);
CREATE INDEX IF NOT EXISTS idx_file_renditions_step
    ON file_renditions (step_key);


-- Since when a step has been orphaned. Nothing else answers that: every
-- derived row carries the time it was WRITTEN, so a sweep that went by
-- `created_at` would take a year-old result the moment an edit retires its
-- key -- which is the grace it exists to give. Reconciled against the live
-- set (`graph.note_retired`), so an edit that is undone takes the clock with
-- it.
CREATE TABLE IF NOT EXISTS retired_steps (
    step_key   TEXT PRIMARY KEY,
    retired_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS item_text (
    id           INTEGER PRIMARY KEY,
    item_type    TEXT NOT NULL,      -- content type id
    item_id      INTEGER NOT NULL,   -- id within that type's own table
    step_key     TEXT NOT NULL DEFAULT '',   -- who published it; '' = nobody
    file_id      INTEGER NOT NULL REFERENCES files(id),
    file_version INTEGER NOT NULL DEFAULT 1,
    ordinal      INTEGER NOT NULL DEFAULT 0,
    locator      TEXT,               -- JSON address, shape from the content type
    text         TEXT NOT NULL DEFAULT '',   -- what the CORPUS says it contains
    label        TEXT NOT NULL DEFAULT '',   -- what its MAKER already knew:
                                    -- a caption, a table's exact cell text
    char_count   INTEGER NOT NULL DEFAULT 0,
    indexed      INTEGER NOT NULL DEFAULT 1,   -- did this row go into
                                    -- `items_fts`? asked once, at the
                                    -- insert; obeyed by every drop
    source_step  TEXT NOT NULL DEFAULT '',   -- the step whose reading this
                                    -- row publishes, followed through any
                                    -- merge; '' = the publisher's own
    updated_at   TEXT,
    text_key     TEXT GENERATED ALWAYS AS (NULLIF(text, '')) VIRTUAL,
    UNIQUE (item_type, item_id, step_key)
);
CREATE INDEX IF NOT EXISTS idx_item_text_file
    ON item_text (file_id, file_version, ordinal);
CREATE INDEX IF NOT EXISTS idx_item_text_type ON item_text (item_type);
CREATE INDEX IF NOT EXISTS idx_item_text_step ON item_text (step_key);


CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    text,
    label,
    content='item_text',
    content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);

-- What a vision step SAYS about one item, and what that item is worth as a
-- vector — addressed by (item_type, item_id).
--
-- The composite key is the whole point. A crop out of a PDF page and a
-- photograph that arrived as its own file are both pictures, and stage 9 lets
-- one `vision.describe` step work on either; their ids come from different
-- tables and both start at 1, so a table keyed by a bare id would silently
-- merge figure 7 with picture 7. `mpa/figure` kept three narrow tables of its
-- own until 2026-08-24 and does not any more: what that bought was a bare
-- `figure_id`, and what it cost was every reader having to know which kind of
-- picture it was holding first.
CREATE TABLE IF NOT EXISTS item_statements (
    id         INTEGER PRIMARY KEY,
    item_type  TEXT NOT NULL,       -- content type id
    item_id    INTEGER NOT NULL,    -- id within that type's own table
    step_key   TEXT NOT NULL,
    role       TEXT NOT NULL,       -- read | interpret | structure | review |
                                    -- crosscheck | human
    text       TEXT,
    verdict    TEXT,                -- outcome label of the producing node, if any
    detail     TEXT,                -- JSON: reasoning, structured extraction, metrics
    created_at TEXT NOT NULL,
    text_key   TEXT GENERATED ALWAYS AS (NULLIF(text, '')) VIRTUAL,
    UNIQUE (item_type, item_id, step_key)
);

CREATE TABLE IF NOT EXISTS item_vectors (
    item_type   TEXT NOT NULL,
    item_id     INTEGER NOT NULL,
    step_key    TEXT NOT NULL,
    model       TEXT,
    dim         INTEGER NOT NULL,
    vector      BLOB NOT NULL,
    embedded_at TEXT NOT NULL,
    PRIMARY KEY (item_type, item_id, step_key)
);

CREATE TABLE IF NOT EXISTS item_visual_vectors (
    item_type   TEXT NOT NULL,
    item_id     INTEGER NOT NULL,
    step_key    TEXT NOT NULL,
    model       TEXT,
    dim         INTEGER NOT NULL,
    vector      BLOB NOT NULL,
    embedded_at TEXT NOT NULL,
    PRIMARY KEY (item_type, item_id, step_key)
);
CREATE INDEX IF NOT EXISTS idx_item_statements_step ON item_statements (step_key);

-- Two items, a kind, and the step that says so (2026-08-24).
-- Was `block_links`, which said the same thing with the word `block` in it and
-- so could only ever relate the one kind of item a built-in step produced.
-- See `mpa_corpus.links`.
CREATE TABLE IF NOT EXISTS item_links (
    step_key   TEXT NOT NULL,       -- the step that says so
    from_type  TEXT NOT NULL,       -- content type id
    from_id    INTEGER NOT NULL,
    to_type    TEXT NOT NULL,
    to_id      INTEGER NOT NULL,
    kind       TEXT NOT NULL,       -- caption_of | refers_to | interprets
                                    -- | quantifies | continues | same_context
    detail     TEXT,                -- JSON
    PRIMARY KEY (step_key, from_type, from_id, to_type, to_id, kind)
);
CREATE INDEX IF NOT EXISTS idx_item_links_to
    ON item_links (to_type, to_id);
CREATE INDEX IF NOT EXISTS idx_item_vectors_step ON item_vectors (step_key);
CREATE INDEX IF NOT EXISTS idx_item_visual_vectors_step
    ON item_visual_vectors (step_key);

-- What an operator has switched OFF: one row per (item, publishing step,
-- channel). The corpus stops OFFERING that row and goes on holding it.
--
-- Three channels, and they are the three places a piece of a file takes part
-- in an answer: `text` is the published reading (out of `items_fts` and out of
-- every projection read through `shared.scope_sql`), `vector` and `visual` are
-- the two vector sets (out of `_load_matrix`, so out of the dense arms and out
-- of "what is this near"). Independent of each other on purpose: each switch
-- takes exactly its own row out of exactly its own index, and a bad visual
-- embedding over a good description is a real thing to want to turn off.
--
-- Keyed by the STEP, which is what makes an exclusion belong to one data set:
-- two pipelines publish two readings of the same item since 2026-08-26, and
-- switching one off must not silence the other. It survives that step running
-- again -- nothing but this table writes it -- and it does not survive a
-- recompute that drops the rows, which is the same rule the rest of the
-- derivation lives by: a different answer has not been judged.
--
-- It does NOT make a piece unreachable. An address still reads it: the
-- division of its file draws it, a citation that already names it opens it,
-- and `read_page` returns it. Excluded means "not found", not "not there".
CREATE TABLE IF NOT EXISTS item_exclusions (
    item_type   TEXT NOT NULL,      -- content type id
    item_id     INTEGER NOT NULL,
    step_key    TEXT NOT NULL,      -- whose answer is switched off
    channel     TEXT NOT NULL,      -- text | vector | visual
    excluded_by TEXT,               -- who said so
    excluded_at TEXT NOT NULL,
    PRIMARY KEY (item_type, item_id, step_key, channel)
);
CREATE INDEX IF NOT EXISTS idx_item_exclusions_step
    ON item_exclusions (step_key);

-- What was computed because somebody ASKED, not because a file's scope wanted
-- it (`mpa_corpus.demand`). A demand writes the ordinary rows under the
-- ordinary step keys -- a second copy beside the run's would be computed again
-- the day the run reaches it -- so what tells the two apart is kept here:
-- one row per request, and one per (item, step) it ran or made.
--
-- `in_scope` is whether the file's scope already wanted that step when the
-- request ran: a request that merely got there before the scheduler is not
-- data the run would lack. A regular run that later computes the same row
-- again takes it back (`runner.run`), so a row here is always one whose
-- current answer came from a request.
CREATE TABLE IF NOT EXISTS demands (
    id          INTEGER PRIMARY KEY,
    run_id      INTEGER,            -- the adopted run it was served in
    what        TEXT NOT NULL,      -- figures | figure_texts | page_texts
    file_id     INTEGER NOT NULL,
    anchor_type TEXT NOT NULL,      -- a content type id, or mpa/file
    anchor_id   INTEGER NOT NULL,
    via         TEXT NOT NULL,      -- agent | button
    asked_by    TEXT,               -- who asked
    thread_id   TEXT,               -- the conversation an agent asked from
    items       INTEGER NOT NULL DEFAULT 0,   -- how many items it ran
    asked_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS item_demands (
    item_type  TEXT NOT NULL,       -- content type id; mpa/file for a file
    item_id    INTEGER NOT NULL,
    step_key   TEXT NOT NULL,       -- the step that ran on request
    demand_id  INTEGER NOT NULL,
    in_scope   INTEGER NOT NULL DEFAULT 0,   -- did the file's scope want it?
    PRIMARY KEY (item_type, item_id, step_key)
);
CREATE INDEX IF NOT EXISTS idx_item_demands_step ON item_demands (step_key);

CREATE TABLE IF NOT EXISTS file_text (
    file_id      INTEGER NOT NULL REFERENCES files(id),
    file_version INTEGER NOT NULL DEFAULT 1,
    step_key     TEXT NOT NULL DEFAULT '',   -- which projection assembled it
    text         TEXT NOT NULL DEFAULT '',
    char_count   INTEGER NOT NULL DEFAULT 0,
    parts        INTEGER NOT NULL DEFAULT 0,
    updated_at   TEXT,
    PRIMARY KEY (file_id, file_version, step_key)
);

-- The reading order of a file: the section tree `docgraph.assemble` builds
-- out of the layout blocks. Spans are ITEM ids -- the section opens on one
-- part and ends on another, and which part that is belongs to whoever divided
-- the file, not to this table.
CREATE TABLE IF NOT EXISTS doc_sections (
    id            INTEGER PRIMARY KEY,
    file_id       INTEGER NOT NULL REFERENCES files(id),
    step_key      TEXT NOT NULL,    -- the docgraph.assemble step
    parent_id     INTEGER,          -- REFERENCES doc_sections(id), NULL = root
    level         INTEGER NOT NULL,
    title         TEXT NOT NULL,
    part_from     INTEGER,          -- REFERENCES items(id), the part it opens on
    part_to       INTEGER,          -- REFERENCES items(id), the part it ends on
    heading_block INTEGER,          -- REFERENCES items(id)
    seq           INTEGER NOT NULL  -- document order
);
CREATE INDEX IF NOT EXISTS idx_doc_sections_doc ON doc_sections (file_id, step_key);

-- That a step has run over a whole FILE, and what it found. The two remaining
-- per-file completion markers: everything about an ITEM reports through
-- `step_results`, but these two steps have a file as their unit of work and
-- nothing item-shaped to report against.
CREATE TABLE IF NOT EXISTS doc_graphs (
    file_id    INTEGER NOT NULL REFERENCES files(id),
    step_key   TEXT NOT NULL,
    sections   INTEGER NOT NULL DEFAULT 0,
    units      INTEGER NOT NULL DEFAULT 0,
    links      INTEGER NOT NULL DEFAULT 0,
    created_at TEXT,
    PRIMARY KEY (file_id, step_key)
);

CREATE TABLE IF NOT EXISTS doc_evidence_vectors (
    file_id    INTEGER NOT NULL REFERENCES files(id),
    step_key   TEXT NOT NULL,
    created_at TEXT,
    PRIMARY KEY (file_id, step_key)
);


-- --- The analysis pipeline ---------------------------------------------------
--
-- A pipeline is a graph the operator draws; `pipeline_nodes` / `pipeline_edges`
-- hold its DRAFT and compute nothing. What computes is a RUN: it carries the
-- graph it was started with (`pipeline_runs.graph`) and a fingerprint of it
-- (`graph_key`), so a saved edit can never take a running version its ground.
-- Every derived row anywhere in this schema is keyed by the `step_key` of the
-- node that wrote it, which is what lets several versions stand side by side.
CREATE TABLE IF NOT EXISTS pipelines (
    id               INTEGER PRIMARY KEY,
    name             TEXT NOT NULL UNIQUE,
    description      TEXT,
    retrieval        TEXT NOT NULL DEFAULT 'hybrid',   -- hybrid | bm25 | dense
    retrieval_params TEXT,             -- JSON, the mode's own knobs
    paused           INTEGER NOT NULL DEFAULT 0,
    -- The domain it belongs to (`mpa_corpus.domains`): the access group whose
    -- holdings it analyses, NULL = the default group (2026-10-15).
    domain           INTEGER,
    -- The domain's description its draft's keys were computed with, for
    -- `{holdings}` in a prompt (`mpa_corpus.holdings`, 2026-11-30).
    holdings         TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipeline_nodes (
    pipeline_id INTEGER NOT NULL REFERENCES pipelines(id),
    node_id     TEXT NOT NULL,      -- stable across edits
    kind        TEXT NOT NULL,      -- node type, see the registry
    label       TEXT,               -- free caption by the user
    params      TEXT NOT NULL DEFAULT '{}',
    pos_x       REAL NOT NULL DEFAULT 0,
    pos_y       REAL NOT NULL DEFAULT 0,
    step_key    TEXT NOT NULL,      -- fingerprint of kind + params + upstream
    -- Which ASPECTS this node serves (`mpa_corpus.aspects`): a JSON array, or a
    -- JSON object keyed by channel where the two halves of a publish differ.
    -- NULL/empty means the KIND's default applies, and a kind that says nothing
    -- leaves the node ALWAYS -- which is every graph written before aspects
    -- existed. Deliberately NOT in step_key: an aspect says whether a step is
    -- computed, never what comes out, and hashing it would re-key the whole
    -- corpus the first time anybody annotated anything. It IS in
    -- runs.graph_key, beside the ports.
    aspects     TEXT,
    PRIMARY KEY (pipeline_id, node_id)
);
CREATE INDEX IF NOT EXISTS idx_pipeline_nodes_kind ON pipeline_nodes (kind);
CREATE INDEX IF NOT EXISTS idx_pipeline_nodes_step ON pipeline_nodes (step_key);

CREATE TABLE IF NOT EXISTS pipeline_edges (
    pipeline_id INTEGER NOT NULL REFERENCES pipelines(id),
    from_node   TEXT NOT NULL,
    from_port   TEXT NOT NULL DEFAULT 'out',   -- outcome label | out | else | error
    to_node     TEXT NOT NULL,
    to_port     TEXT NOT NULL DEFAULT 'in',
    waypoints   TEXT,               -- JSON [[x, y], ...], drawing only
    -- Which of two readings arriving at the same distance a merge takes
    -- (`work.statement_steps`): higher first. 0 = no preference.
    precedence  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (pipeline_id, from_node, from_port, to_node, to_port)
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_id INTEGER NOT NULL REFERENCES pipelines(id),
    status      TEXT NOT NULL DEFAULT 'running',  -- running | done | stopped
    graph       TEXT,               -- JSON, the version this run computes
    graph_key   TEXT,               -- fingerprint of that graph
    config      TEXT,               -- JSON pin: the data state it writes into
    summary     TEXT,               -- JSON: per-node done/total at close
    started_at  TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_pipeline ON pipeline_runs (pipeline_id);

-- One row per (step, item): the port the item left through, and what the step
-- has to say about it. The general completion report -- a narrow per-kind
-- table is something a plugin could never write into.
-- Which files changed since the scheduler last looked (`mpa_corpus.changes`):
-- appended by the triggers on every table the derivation of open work reads,
-- taken by the backlog (`mpa_corpus.backlog`). `file_id` 0 is everything.
CREATE TABLE IF NOT EXISTS file_changes (
    id      INTEGER PRIMARY KEY,
    file_id INTEGER NOT NULL
);

-- What the backlog knows about the steps of a finished run (`mpa_corpus.backlog`):
-- swept end to end with nothing open, under this statement (`signature`, a
-- digest), as of `swept_at` (epoch seconds), and every change since applied.
-- A restart restores such a step instead of sweeping the corpus for it.
CREATE TABLE IF NOT EXISTS backlog_clean (
    run_id    INTEGER NOT NULL,
    node_id   TEXT NOT NULL,
    signature TEXT NOT NULL,
    swept_at  REAL NOT NULL,
    PRIMARY KEY (run_id, node_id)
);

CREATE TABLE IF NOT EXISTS step_results (
    step_key    TEXT NOT NULL,
    target_kind TEXT NOT NULL,      -- a content type id ('mpa/page', 'mpa/file')
    target_id   INTEGER NOT NULL,
    outcome     TEXT NOT NULL,      -- the port the item left through
    detail      TEXT,               -- JSON
    ms          INTEGER,            -- duration, feeds the cost preview
    cpu_ms      INTEGER,
    created_at  TEXT NOT NULL,
    file_id     INTEGER,        -- the target's file, filled by the database
                                    -- (`mpa_corpus.result_files`)
    PRIMARY KEY (step_key, target_kind, target_id)
);
-- Its index and the trigger that fills `file_id` follow the added
-- columns (`mpa_corpus.result_files`).


CREATE TABLE IF NOT EXISTS plugins (
    id            TEXT PRIMARY KEY,   -- what the deployment registered it as
    version       TEXT,               -- the plugin's own version; enters step_key
    contract      TEXT,               -- the protocol version it speaks
    digest        TEXT,               -- canonical hash of the manifest content
    manifest_json TEXT,               -- the manifest verbatim, as fetched
    state         TEXT NOT NULL DEFAULT 'unknown',
                                      -- enabled | refused | unreachable | unknown
    reason        TEXT,
    fetched_at    TEXT,
    checked_at    TEXT
);

CREATE TABLE IF NOT EXISTS register (
    id         INTEGER PRIMARY KEY,
    order_no   TEXT NOT NULL,
    nr_digits  TEXT NOT NULL,       -- digits only, for prefix matching
    project    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vocabulary (
    group_name   TEXT NOT NULL,      -- VerfahrenHauptgruppe, Werkstoffgruppe, ...
    abbreviation TEXT NOT NULL,
    label        TEXT,
    icon         TEXT,               -- SVG shown for this value; see
                                     -- mpa_corpus.fields.values()
    UNIQUE (group_name, abbreviation)
);
-- Other spellings of a value are the search rings of a group since
-- 2026-12-04 (`mpa_corpus.vocabulary`); the table vocabulary_aliases
-- that held them is gone (`rings.move_vocabulary_aliases`).

-- What is KNOWN about a file, and which step claims to know it (stage 8).
-- The step-keyed key/value store behind `mpa_corpus.attributes`: a derived
-- fact used to be a column on `files`, which meant one value, no provenance
-- and a migration per idea. The columns are still there, but as a PROJECTION
-- the `store.attributes` node writes -- see that module's header.
CREATE TABLE IF NOT EXISTS file_attributes (
    file_id  INTEGER NOT NULL REFERENCES files(id),
    step_key TEXT NOT NULL,         -- the node that says so
    key      TEXT NOT NULL,         -- a field id (mpa_corpus.fields)
    value    TEXT NOT NULL,
    ordinal  INTEGER NOT NULL DEFAULT 0,   -- order within a multi-valued field
    UNIQUE (file_id, step_key, key, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_file_attributes_key
    ON file_attributes (key, value);

-- The live value of a field that has NO column on `files` (stage 8, extended
-- 2026-08-24). `store.attributes` writes a column for a built-in field and a
-- row here for a contributed one -- same writer, same "silence clears" rule,
-- and an index the query compiler can filter on without knowing what a
-- pipeline is. See `mpa_corpus.attributes.project`.
CREATE TABLE IF NOT EXISTS file_field_values (
    file_id  INTEGER NOT NULL REFERENCES files(id),
    field    TEXT NOT NULL,          -- a field id (mpa_corpus.fields)
    step_key TEXT NOT NULL DEFAULT '',   -- which projection said so
    value    TEXT NOT NULL,
    -- The same value on a NUMBER LINE, for the types that have one
    -- (`mpa_corpus.fields.numeric`): an int is itself, a date is YYYYMMDD.
    -- NULL for every other type, and for a value the rule got wrong. It is
    -- what makes a range and a sort read an index instead of casting every
    -- row -- `CAST(v.value AS INTEGER)` stood in seven places and spelled
    -- `year`, because the one comparable field the engine knew about was the
    -- year.
    num      REAL,
    ordinal  INTEGER NOT NULL DEFAULT 0,
    UNIQUE (file_id, field, step_key, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_file_field_values
    ON file_field_values (field, value);
CREATE INDEX IF NOT EXISTS idx_file_field_values_num
    ON file_field_values (field, step_key, num);

-- Query log: data basis for the retrieval evaluation
-- (docs/ARCHITEKTUR.md: judge BM25 quality only against real queries).
-- No user tracking -- no names, no IPs, only the query itself.
CREATE TABLE IF NOT EXISTS query_log (
    id         INTEGER PRIMARY KEY,
    ts         TEXT NOT NULL,       -- ISO-8601 UTC
    mode       TEXT NOT NULL,       -- search | ask | agent
    query      TEXT NOT NULL,
    filters    TEXT,                -- JSON; NULL when no filters active
    hits       INTEGER,             -- pages (search) resp. sources (ask/agent)
    empty      INTEGER NOT NULL DEFAULT 0,  -- 1 = no hit/empty answer
    hint       TEXT,                -- search ladder step, agent status, ...
    duration_s REAL
);

-- What a group uses (2026-12-16, `backend.data.usage`). Group 0 is no group
-- (the chat uploads, a call nobody's turn made); a project shared into another
-- group counts for the group that owns it. Model tokens per hour, group,
-- purpose and model, ADDED to by every process (`ON CONFLICT ... DO UPDATE`).
CREATE TABLE IF NOT EXISTS usage_tokens (
    hour              TEXT NOT NULL,      -- 'YYYY-MM-DDTHH:00:00Z'
    group_id          INTEGER NOT NULL,
    purpose           TEXT NOT NULL,      -- pipeline | demand | research | ...
    detail            TEXT NOT NULL DEFAULT '',   -- a step's node kind
    pipeline_id       INTEGER NOT NULL DEFAULT 0,
    model             TEXT NOT NULL,
    service           TEXT NOT NULL DEFAULT '',
    prompt_tokens     INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    calls             INTEGER NOT NULL DEFAULT 0,
    -- How many of the prompt/completion tokens above are an estimate, not a
    -- server's count (a model a plugin's service reached on its own).
    estimated_prompt_tokens     INTEGER NOT NULL DEFAULT 0,
    estimated_completion_tokens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, group_id, purpose, detail, pipeline_id, model)
);
-- The pipeline's slices per hour, group, pipeline and step kind: items, the
-- group's share of the slice time, and the wall and CPU milliseconds the
-- items' `step_results` hold (`ms_items`/`cpu_items`: how many had one).
CREATE TABLE IF NOT EXISTS usage_steps (
    hour        TEXT NOT NULL,
    group_id    INTEGER NOT NULL,
    pipeline_id INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    demand      INTEGER NOT NULL DEFAULT 0,   -- 1 = computed on request
    slices      INTEGER NOT NULL DEFAULT 0,
    slice_ms    INTEGER NOT NULL DEFAULT 0,
    items       INTEGER NOT NULL DEFAULT 0,
    item_ms     INTEGER NOT NULL DEFAULT 0,
    ms_items    INTEGER NOT NULL DEFAULT 0,
    cpu_ms      INTEGER NOT NULL DEFAULT 0,
    cpu_items   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, group_id, pipeline_id, kind, demand)
);
-- When the pipeline ran, as intervals in epoch seconds per pipeline and group
-- (a slice touches every group whose files it computed). Rows may overlap;
-- the reader takes their union, and the writer merges what it can.
CREATE TABLE IF NOT EXISTS usage_spans (
    id          INTEGER PRIMARY KEY,
    pipeline_id INTEGER NOT NULL,
    group_id    INTEGER NOT NULL,
    started_at  REAL NOT NULL,
    finished_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_spans
    ON usage_spans (group_id, pipeline_id, finished_at);
-- What a group holds, counted by a snapshot (daily, or on request): bytes and
-- rows per kind. Group -1 is the installation (shared indexes, the blob store
-- as a whole).
CREATE TABLE IF NOT EXISTS usage_storage (
    taken_at TEXT NOT NULL,
    group_id INTEGER NOT NULL,
    kind     TEXT NOT NULL,
    bytes    INTEGER NOT NULL DEFAULT 0,
    rows     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (taken_at, group_id, kind)
);

-- Accounts and server-side sessions. Since 2026-10-14 every corpus read needs
-- one (`backend.api.gate`).
-- See backend.services.auth: pw_hash is PBKDF2, sessions store only the SHA-256
-- of the cookie token.
CREATE TABLE IF NOT EXISTS users (
    id           TEXT PRIMARY KEY,      -- uuid4 hex
    username     TEXT NOT NULL UNIQUE,  -- as entered (display)
    username_key TEXT NOT NULL UNIQUE,  -- lowercased, case-insensitive login
    pw_hash      TEXT NOT NULL,         -- pbkdf2_sha256$rounds$salt$hash; '' = no local password
    is_admin     INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    -- Where the account comes from (2026-11-06): 'local', or 'directory' for
    -- one made at a directory sign-in (services.directory). A directory
    -- GROUP is an account too ('group'): it is added to a group like a
    -- person, and stands for everybody in it.
    source       TEXT NOT NULL DEFAULT 'local',
    kind         TEXT NOT NULL DEFAULT 'person',
    external_id  TEXT,                  -- the directory's stable id (objectGUID)
    display_name TEXT,
    last_seen    TEXT                   -- last sign-in (a group: of a member)
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,        -- sha256(cookie token); raw token only in the cookie
    user_id    TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL            -- ISO-8601 UTC; lexical compare = chronological
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions (user_id);

-- --- Access groups (2026-10-14) ----------------------------------------------
--
-- A group holds projects; who may see a project is who is a member of its
-- group or who it was shared with (`backend.data.access`). Memberships and
-- shares are keyed by user id and never by name, so an identity provider can
-- take them over later and a re-registered name inherits nothing. `role`:
-- member (reads and chats) | admin (changes the group's projects and members).
CREATE TABLE IF NOT EXISTS access_groups (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    description TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id INTEGER NOT NULL REFERENCES access_groups(id) ON DELETE CASCADE,
    user_id  TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role     TEXT NOT NULL DEFAULT 'member',   -- member | admin
    added_at TEXT NOT NULL,
    PRIMARY KEY (group_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_group_members_user ON group_members (user_id);

-- Which directory groups a person was in at their last sign-in (2026-11-06):
-- the directory is read as its person and only then, so this is what the
-- tool knows, replaced at every sign-in. A group's member through a
-- directory group is a member (`access`).
CREATE TABLE IF NOT EXISTS directory_members (
    group_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_id       TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    seen_at       TEXT NOT NULL,
    PRIMARY KEY (group_user_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_directory_members_user ON directory_members (user_id);

-- The group a person reads in (2026-10-15): the main page never reads across
-- groups, and most people are in one. No row = the first group they may enter.
CREATE TABLE IF NOT EXISTS group_context (
    user_id  TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES access_groups(id) ON DELETE CASCADE,
    set_at   TEXT NOT NULL
);

-- One project handed to one person or one group beyond its own group: the
-- department-crossing case, without a general ACL. Exactly one of user_id and
-- group_id is set. `role`: read | write (write = the project's files, not the
-- project itself).
CREATE TABLE IF NOT EXISTS project_shares (
    id         INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id    TEXT REFERENCES users(id) ON DELETE CASCADE,
    group_id   INTEGER REFERENCES access_groups(id) ON DELETE CASCADE,
    role       TEXT NOT NULL DEFAULT 'read',   -- read | write
    granted_by TEXT,
    granted_at TEXT NOT NULL,
    CHECK ((user_id IS NULL) <> (group_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_project_shares_user
    ON project_shares (project_id, user_id) WHERE user_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_project_shares_group
    ON project_shares (project_id, group_id) WHERE group_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_project_shares_user_id ON project_shares (user_id);
CREATE INDEX IF NOT EXISTS idx_project_shares_group_id ON project_shares (group_id);

-- --- Feedback (2026-11-24) ----------------------------------------------------
--
-- What a person tells the people who look after the tool, from the rail's
-- feedback button: their words and where they were when they wrote them
-- (`location`, JSON: the page, the open chat and document, the group). The
-- name is copied in, so a note outlives its account. Read and closed by the
-- global admin (`backend.data.feedback`).
-- Search rings (2026-11-30): the synonyms and material equivalences the
-- search ladder expands a query with, per group (`domain` = group id, NULL =
-- the installation's). Query-time only, no step key. Whether a scope has rings
-- of its own is the setting `search_rings[@<group>]`
-- (`backend.data.search.rings`). Saved whole: delete the scope, insert again.
CREATE TABLE IF NOT EXISTS search_rings (
    domain   INTEGER,                   -- group id; NULL = installation
    ring     INTEGER NOT NULL,          -- ordinal of the ring in its scope
    kind     TEXT NOT NULL,             -- synonym | material
    term     TEXT NOT NULL,
    role     TEXT NOT NULL DEFAULT 'both',  -- both | input | target
    position INTEGER NOT NULL           -- of the member in its ring
);
CREATE INDEX IF NOT EXISTS idx_search_rings_domain ON search_rings (domain, ring);

CREATE TABLE IF NOT EXISTS feedback (
    id         INTEGER PRIMARY KEY,
    user_id    TEXT,                    -- the account that wrote it
    username   TEXT NOT NULL,           -- its name when it wrote it
    text       TEXT NOT NULL,
    location   TEXT NOT NULL,           -- JSON, see backend.data.feedback
    created_at TEXT NOT NULL,           -- ISO-8601 UTC
    done_at    TEXT,                    -- closed by the global admin; NULL = open
    done_by    TEXT                     -- who closed it (username)
);
CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback (created_at);

-- --- Agent chat history (signed-in feature) ----------------------------------
--
-- A chat is a TREE, not a list: `chat_messages.parent_id` is the predecessor
-- and `active_child_id` the branch currently on the path, so an edited prompt
-- forks instead of overwriting. Node ids are made in the frontend and unique
-- per chat only.
CREATE TABLE IF NOT EXISTS chats (
    id              TEXT PRIMARY KEY,     -- uuid4 hex
    user_id         TEXT NOT NULL REFERENCES users(id),
    title           TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,        -- bumped per turn (list ordering)
    meta            TEXT,                 -- JSON {lang, model, filters} for resume
    active_child_id TEXT,                 -- active root node (start of the path)
    -- The group the chat reads in (2026-10-15): the one its person was in
    -- when it began. NULL only for a chat from before groups that no start
    -- has migrated yet (`access.ensure_groups`).
    group_id        INTEGER
);
CREATE INDEX IF NOT EXISTS idx_chats_user ON chats (user_id, updated_at);

CREATE TABLE IF NOT EXISTS chat_messages (
    id              TEXT NOT NULL,        -- node id (uuid, created in the frontend)
    chat_id         TEXT NOT NULL REFERENCES chats(id),
    parent_id       TEXT,                 -- predecessor node; NULL = root
    active_child_id TEXT,                 -- active child on the path; NULL = leaf
    role            TEXT NOT NULL,        -- user | agent
    content         TEXT NOT NULL,        -- prompt or agent answer (no reasoning)
    sources         TEXT,                 -- JSON citation list (agent turns)
    tool_calls      TEXT,                 -- JSON [{tool, args}] as a replay spec
    steps           TEXT,                 -- JSON display timeline (thinking + tools)
    ref_docs        TEXT,                 -- JSON reports attached to a prompt (`#`)
    created_at      TEXT NOT NULL,
    PRIMARY KEY (chat_id, id)
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_chat ON chat_messages (chat_id);
CREATE INDEX IF NOT EXISTS idx_chat_messages_parent
    ON chat_messages (chat_id, parent_id);

-- The same question asked of several columns at once -- another model, another
-- data state. No branching within a column: the point is the comparison across
-- them, so a turn has a position and not a parent.
CREATE TABLE IF NOT EXISTS comparisons (
    id         TEXT PRIMARY KEY,      -- uuid4 hex
    user_id    TEXT NOT NULL REFERENCES users(id),
    title      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,         -- bumped per turn (list ordering)
    meta       TEXT                   -- JSON {lang, filters} for resume
);
CREATE INDEX IF NOT EXISTS idx_comparisons_user ON comparisons (user_id, updated_at);

CREATE TABLE IF NOT EXISTS comparison_columns (
    id            TEXT NOT NULL,      -- column id (uuid, created in the frontend)
    comparison_id TEXT NOT NULL REFERENCES comparisons(id),
    position      INTEGER NOT NULL,   -- left-to-right order in the view
    model         TEXT NOT NULL,      -- the answering model of this column
    run_id        INTEGER,            -- data state (pipeline_runs.id); NULL = adopted
    run_label     TEXT,               -- that state's display name, frozen here
    aspects       TEXT,               -- JSON: levels it reads that state as if
                                      -- analysed for; NULL = as computed
    created_at    TEXT NOT NULL,
    PRIMARY KEY (comparison_id, id)
);
CREATE INDEX IF NOT EXISTS idx_comparison_columns_cmp
    ON comparison_columns (comparison_id, position);

CREATE TABLE IF NOT EXISTS comparison_messages (
    id            TEXT NOT NULL,      -- node id (uuid, created in the frontend)
    comparison_id TEXT NOT NULL REFERENCES comparisons(id),
    column_id     TEXT NOT NULL,      -- the column this turn belongs to
    position      INTEGER NOT NULL,   -- order within the column (no branching)
    role          TEXT NOT NULL,      -- user | agent
    content       TEXT NOT NULL,      -- prompt or agent answer (no reasoning)
    sources       TEXT,               -- JSON citation list (agent turns)
    tool_calls    TEXT,               -- JSON [{tool, args}] as a replay spec
    steps         TEXT,               -- JSON display timeline (thinking + tools)
    ref_docs      TEXT,               -- JSON reports attached to a prompt (`#`)
    elapsed_ms    INTEGER,            -- agent turns: how long the turn took
    created_at    TEXT NOT NULL,
    PRIMARY KEY (comparison_id, id)
);
CREATE INDEX IF NOT EXISTS idx_comparison_messages_column
    ON comparison_messages (comparison_id, column_id, position);


-- --- Retrieval evaluation ----------------------------------------------------
--
-- A catalog of questions, run against one or more configurations, judged by a
-- local model and reviewed blind by the domain engineer. See
-- backend.services.eval.
CREATE TABLE IF NOT EXISTS eval_catalogs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    filename   TEXT,                 -- upload name, kept for provenance
    created_by TEXT,                 -- user id (no FK, audit pattern)
    creator    TEXT,                 -- display name at creation time
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_questions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    catalog_id   INTEGER NOT NULL REFERENCES eval_catalogs(id),
    position     INTEGER NOT NULL,
    question     TEXT NOT NULL,
    ground_truth TEXT,               -- expected answer, when the catalog has one
    notes        TEXT                -- spare columns of the upload, JSON
);
CREATE INDEX IF NOT EXISTS idx_eval_questions_catalog ON eval_questions (catalog_id);

CREATE TABLE IF NOT EXISTS eval_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    catalog_id  INTEGER NOT NULL REFERENCES eval_catalogs(id),
    name        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'running',  -- running|paused|done|cancelled|error
    judge_model TEXT,                -- local model that judges; NULL = no judge
    judge_state TEXT NOT NULL DEFAULT 'off',      -- off|pending|running|done|error
    judge_error TEXT,
    options     TEXT,                -- JSON: lang, filters, item_budget_s
    created_by  TEXT,
    creator     TEXT,
    created_at  TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT,
    error       TEXT
);
CREATE INDEX IF NOT EXISTS idx_eval_runs_catalog ON eval_runs (catalog_id);

CREATE TABLE IF NOT EXISTS eval_run_configs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL REFERENCES eval_runs(id),
    position    INTEGER NOT NULL,
    label       TEXT NOT NULL,       -- display label ("qwen3:32b - Advanced")
    model       TEXT NOT NULL,       -- answering model
    provider    TEXT,                -- NULL = the local catalog
    config_id   INTEGER,             -- pipeline id (data state); NULL = primary
    config_name TEXT,                -- pipeline name frozen at creation
    effort      TEXT,
    think       INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_eval_run_configs_run ON eval_run_configs (run_id);

CREATE TABLE IF NOT EXISTS eval_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        INTEGER NOT NULL REFERENCES eval_runs(id),
    question_id   INTEGER NOT NULL REFERENCES eval_questions(id),
    run_config_id INTEGER NOT NULL REFERENCES eval_run_configs(id),
    status        TEXT NOT NULL DEFAULT 'pending', -- pending|running|done|error
    attempts      INTEGER NOT NULL DEFAULT 0,
    started_at    TEXT,
    finished_at   TEXT,
    duration_s    REAL,
    answer        TEXT,
    sources       TEXT,              -- JSON: the [Quelle N] registry of the run
    steps         TEXT,              -- JSON: compact step protocol
    stats         TEXT,              -- JSON: rounds, finalized/steered flags
    thread_id     TEXT,              -- LangGraph checkpoint thread of this answer
    error         TEXT,
    UNIQUE (run_id, question_id, run_config_id)
);
CREATE INDEX IF NOT EXISTS idx_eval_items_run_status ON eval_items (run_id, status);

CREATE TABLE IF NOT EXISTS eval_judgments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL REFERENCES eval_runs(id),
    question_id INTEGER NOT NULL REFERENCES eval_questions(id),
    item_id     INTEGER REFERENCES eval_items(id),
    kind        TEXT NOT NULL,       -- gt | rank | rank_note
    judge_model TEXT NOT NULL,
    verdict     TEXT,                -- gt: richtig|teilweise|falsch
    score       REAL,                -- gt: 0..100; rank: mean rank (1 = best)
    rationale   TEXT,
    detail      TEXT,                -- JSON (rank_note: pass orders, disagreement)
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_eval_judgments_run ON eval_judgments (run_id);

CREATE TABLE IF NOT EXISTS eval_reviews (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       INTEGER NOT NULL REFERENCES eval_runs(id),
    question_id  INTEGER NOT NULL REFERENCES eval_questions(id),
    user_id      TEXT NOT NULL,      -- no FK, audit pattern
    username     TEXT NOT NULL,
    best_item_id INTEGER REFERENCES eval_items(id),
    verdict      TEXT NOT NULL,      -- pick | tie | none
    notes        TEXT,
    revealed     INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    UNIQUE (run_id, question_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_eval_reviews_run ON eval_reviews (run_id);
"""

def _host_watches():
    """The engine's watched tables (`mpa_corpus.changes`) and the host's own:
    which projects a domain holds reads a project's group and the shares into
    a group (`access.domain_scope`)."""
    from mpa_corpus import changes
    return (
        *(w for w in changes.ENGINE if w.table != "projects"),
        changes.Watch("projects", changes.of_project(),
                      ("analysis_enabled", "group_id")),
        changes.Watch("project_shares", changes.of_project("project_id")),
    )


HOST_WATCHES = _host_watches()


def _feed_triggers() -> str:
    from mpa_corpus import changes
    return changes.sqlite_triggers(HOST_WATCHES)


SCHEMA += _feed_triggers()


# `FUEGE_VERFAHREN` stood here until 2026-08-29: 23 joining-process
# abbreviations of the MDB vocabulary, in the schema module of the store,
# handed to the engine so that `metadata.save_meta` could tell a process from a
# topic. One department's taxonomy, three layers below where anybody could see
# it. `process` and `topic` are two declared fields now, each naming the slice
# of `VerfahrenHauptgruppe` it may answer from (`fields.vocabulary_groups`),
# and the split is a cell in the pipeline's extraction step.

# The schema is applied once per process and DB file: `CREATE ... IF NOT
# EXISTS` still starts a write transaction, and doing it per request collided
# with the open read transactions of other processes -- "database is locked".
_initialized: set[str] = set()


# --- REGEXP (advanced search) -----------------------------------------------
#
# SQLite ships the `X REGEXP Y` syntax but no implementation; without one, every
# regular expression of the query language would be a syntax error. The pattern
# comes from the user, so it is compiled once per connection and cached -- a
# scan over the page text calls this for every row.
#
# Case is folded, like everywhere else in this index (FTS5 runs with
# `unicode61 remove_diacritics 2`); a case-sensitive regex would be the one
# search in the app that distinguishes it.
_REGEX_CACHE: dict[str, re.Pattern] = {}
_REGEX_CACHE_MAX = 64


def _regexp(pattern: str, value: str | None) -> int:
    if value is None:
        return 0
    compiled = _REGEX_CACHE.get(pattern)
    if compiled is None:
        compiled = re.compile(pattern, re.IGNORECASE)
        if len(_REGEX_CACHE) >= _REGEX_CACHE_MAX:
            _REGEX_CACHE.clear()
        _REGEX_CACHE[pattern] = compiled
    return 1 if compiled.search(value) else 0


def _register_regexp(conn: sqlite3.Connection) -> None:
    conn.create_function("regexp", 2, _regexp, deterministic=True)


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    _register_regexp(conn)
    # Ingest (writer) and API/logging share the file -- sit out short lock
    # collisions instead of raising "database is locked".
    conn.execute("PRAGMA busy_timeout = 5000")
    # WAL belongs with busy_timeout: readers no longer block the writer (the
    # mode is persistent in the file, setting it is idempotent).
    conn.execute("PRAGMA synchronous = NORMAL")
    if str(path) not in _initialized:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        add_missing_columns(conn)
        # What reads a column the start may only just have added.
        from mpa_corpus import result_files
        conn.executescript(result_files.sqlite_sql())
        conn.commit()
        _initialized.add(str(path))
        # The vocabulary aliases became search rings (2026-12-04): an
        # installation from before moves its rows once, then the
        # table goes.
        from backend.data.search import rings
        rings.move_vocabulary_aliases(conn)
    return conn
