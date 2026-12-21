-- The corpus schema, SQLite dialect — everything the engine writes and reads.
--
-- One file, CREATE ... IF NOT EXISTS throughout, applied by
-- `mpa_corpus.store.sql.SqlStore.ensure_schema()`. It is the schema a host
-- gets that brings none of its own (a test, a fresh installation, another
-- application). A host that already carries these tables — the research tool
-- does, through its own migration chain — keeps its own and this file changes
-- nothing when it runs.
--
-- Three groups:
--   * the corpus: projects, their file tree, their parts and the reference
--     tables
--     the ingest fills,
--   * the derived artefacts: page text, OCR, metadata, items, blocks,
--     sections, evidence units and the six vector families — every one of them
--     keyed by the step_key of the node that produced it,
--   * the graph: pipelines, their nodes and edges, their runs and the
--     per-item step results.
--
-- The FTS5 tables are part of it: the engine writes the index as it writes the
-- text, and a corpus whose full text is not searchable is half a corpus.

CREATE TABLE IF NOT EXISTS projects (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT,
    primary_file_id INTEGER,        -- the file that stands for the project: the
                                    -- one the surface opens and whose extracted
                                    -- metadata is the project's. NULL is allowed.
                                    -- No FK — projects and files reference each
                                    -- other and one direction has to stay loose.
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    -- Where this project comes FROM (stage 9). NULL for one that lives here:
    -- files uploaded into the corpus, held by the built-in store. Otherwise
    -- the plugin that owns the source, the instance of it that holds this one
    -- (`dir` is a kind of holder; the laptop and the file server are two), and
    -- the path inside that holder the project is bound to.
    -- The BASE set of aspects every file in this project is analysed for
    -- (`mpa_corpus.aspects`), as a JSON array. NULL means none were chosen.
    aspects         TEXT,
    -- Whether the regular pipeline runs pick this project up at all. 0 keeps
    -- the scheduler off every file in it (`aspects.paused_sql`).
    analysis_enabled INTEGER NOT NULL DEFAULT 1,
    source_plugin   TEXT,
    source_instance TEXT,
    source_path     TEXT
);

CREATE TABLE IF NOT EXISTS files (
    id              INTEGER PRIMARY KEY,
    project_id      INTEGER NOT NULL REFERENCES projects(id),
    parent_id       INTEGER REFERENCES files(id),  -- NULL = at the project root
    name            TEXT NOT NULL,      -- leaf name in the tree, renameable
    path_in_project TEXT NOT NULL,      -- '/'-joined ancestors + name, the
                                        -- flattened key the host keeps in step
                                        -- with parent_id
    content_type    TEXT NOT NULL,      -- 'inode/directory' marks a folder: a
                                        -- folder is a file row without storage,
                                        -- so the tree has one kind of node

    storage_plugin  TEXT,               -- who holds the bytes; NULL for folders
    storage_ref     TEXT,               -- that holder's own key; NULL for folders
    content_version INTEGER NOT NULL DEFAULT 1,   -- rises when the bytes change
    content_revision   TEXT,          -- the holder's own revision for those bytes
                                      -- (ETag, content hash); opaque to the host
    content_checked_at TEXT,          -- when reconciliation last asked
    content_changed_at TEXT,          -- when the bytes last moved under us — what
                                      -- dates a citation stored before that
    state           TEXT NOT NULL DEFAULT 'ready',  -- ready | pending | missing
    -- What this row ADDS to its project's base set, as a JSON array. Set on a
    -- directory row too: a folder hands its aspects to everything beneath it.
    -- On a file whose source set its scope it REPLACES that scope instead:
    -- NULL follows the source, '[]' is analysed for nothing.
    aspects     TEXT,
    -- The file's default scope as a rule of its source set it, a JSON array;
    -- NULL = no rule did and the project's base applies. Only the mirror
    -- writes it (`mpa_corpus.mirror`, `aspects.base_of`).
    source_aspects TEXT,
    sort_index      INTEGER NOT NULL DEFAULT 0,  -- placement among siblings;
                                    -- 0 = nobody placed it, natural order wins

    filename    TEXT,               -- the name the file arrived under, and what
                                    -- the report number is parsed from — NOT the
                                    -- same fact as `name`, which a user may change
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
                                    -- the register's word, unrelated to project_id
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
CREATE INDEX IF NOT EXISTS idx_files_sibling_order
    ON files (project_id, parent_id, sort_index);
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

-- The RESOLVED aspect set per file -- project base, every folder above, the
-- file's own. Denormalised because the gating clause runs per node per tick.
CREATE TABLE IF NOT EXISTS file_aspects (
    file_id    INTEGER NOT NULL REFERENCES files(id),
    aspect     TEXT NOT NULL,
    source     TEXT NOT NULL,      -- project | source | folder | file
    granted_at TEXT NOT NULL,
    PRIMARY KEY (file_id, aspect, source)
);
CREATE INDEX IF NOT EXISTS idx_file_aspects_aspect
    ON file_aspects (aspect, file_id);




-- Every addressable part of a file: a report's pages, a crop out of one,
-- whatever a plugin divides a file into. One type is not in here — `mpa/file`,
-- because a file IS its row in `files` and there is nothing to enumerate it
-- from. A content type declares which table its items come from
-- (mpa_corpus.content.ItemStorage).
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

-- The generic projection: one row per item whatever kind it is, one BM25
-- index over all of them, and the ordered whole-file text beside it. Items
-- are addressed by (item_type, item_id) — the composite step_results has
-- always used, and what lets the built-ins keep the ids they have.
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
CREATE INDEX IF NOT EXISTS idx_item_text_step ON item_text (step_key);
CREATE INDEX IF NOT EXISTS idx_item_text_type ON item_text (item_type);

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
    role       TEXT NOT NULL,       -- interpret | structure | review | crosscheck | human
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

-- The plugin inventory, cached. A plugin being down is not the corpus
-- being down: a pipeline stays openable and fingerprintable from what was
-- cached, and only running a step of that plugin fails. `digest` is what
-- makes a manifest changed under an unchanged version detectable — and
-- since the version enters every step fingerprint, that is a lie worth
-- refusing rather than believing.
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

CREATE TABLE IF NOT EXISTS pipelines (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    description TEXT,
    retrieval   TEXT NOT NULL DEFAULT 'hybrid',   -- hybrid | bm25 | dense
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
, paused INTEGER NOT NULL DEFAULT 0, retrieval_params TEXT,
    domain INTEGER,
    holdings TEXT);                                   -- see mpa_corpus.holdings

CREATE TABLE IF NOT EXISTS pipeline_nodes (
    pipeline_id INTEGER NOT NULL REFERENCES pipelines(id),
    node_id     TEXT NOT NULL,      -- stable across edits
    kind        TEXT NOT NULL,      -- node type, see the registry
    label       TEXT,               -- free caption by the user
    params      TEXT NOT NULL DEFAULT '{}',
    pos_x       REAL NOT NULL DEFAULT 0,
    pos_y       REAL NOT NULL DEFAULT 0,
    step_key    TEXT NOT NULL,      -- fingerprint, see the header
    -- Which ASPECTS this node serves (`mpa_corpus.aspects`): JSON array, or an
    -- object keyed by channel. NULL/empty = the kind's default. Not in
    -- step_key, in runs.graph_key.
    aspects     TEXT,
    PRIMARY KEY (pipeline_id, node_id)
);

CREATE TABLE IF NOT EXISTS pipeline_edges (
    pipeline_id INTEGER NOT NULL REFERENCES pipelines(id),
    from_node   TEXT NOT NULL,
    from_port   TEXT NOT NULL DEFAULT 'out',   -- outcome label | out | sonst | fehler
    to_node     TEXT NOT NULL,
    to_port     TEXT NOT NULL DEFAULT 'in', waypoints TEXT,
    precedence  INTEGER NOT NULL DEFAULT 0,  -- higher wins among equally near readings
    PRIMARY KEY (pipeline_id, from_node, from_port, to_node, to_port)
);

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
    target_kind TEXT NOT NULL,      -- document | page | a content type id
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



-- A derived whole-file representation: the searchable variant of a scan, a
-- preview of a format the browser cannot draw. Generalises `doc_ocr` plus
-- `files.ocr_relpath`, which were this shape spelled for one format. `live`
-- carries the rule the column did: only a step of the ACTIVE pipeline moves
-- it, so a second pipeline's run keeps its variant under its own step.
CREATE TABLE IF NOT EXISTS file_renditions (
    file_id      INTEGER NOT NULL REFERENCES files(id),
    file_version INTEGER NOT NULL DEFAULT 1,
    kind         TEXT NOT NULL,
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

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_id INTEGER NOT NULL REFERENCES pipelines(id),
    status      TEXT NOT NULL DEFAULT 'running',  -- running | done | superseded
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    summary     TEXT                              -- JSON: per-node done/total at close
, config TEXT
, graph      TEXT                              -- JSON: the graph THIS run computes
, graph_key  TEXT);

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

-- `evidence_units`, `evidence_unit_blocks` and `evidence_vectors` stood here.
-- An evidence unit is an ITEM since 2026-08-25 (`mpa/evidence`): the rows are
-- in `items`, its text in `item_text`, its vectors in `item_vectors` and its
-- block membership in `item_links` — see `mpa_corpus.content.EVIDENCE`.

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

CREATE INDEX IF NOT EXISTS idx_pipeline_nodes_step ON pipeline_nodes (step_key);

CREATE INDEX IF NOT EXISTS idx_pipeline_nodes_kind ON pipeline_nodes (kind);


CREATE INDEX IF NOT EXISTS idx_item_statements_step ON item_statements (step_key);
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
    num      REAL,
    ordinal  INTEGER NOT NULL DEFAULT 0,
    UNIQUE (file_id, field, step_key, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_file_field_values
    ON file_field_values (field, value);
CREATE INDEX IF NOT EXISTS idx_file_field_values_num
    ON file_field_values (field, step_key, num);

CREATE INDEX IF NOT EXISTS idx_pipeline_runs_pipeline ON pipeline_runs (pipeline_id);





CREATE INDEX IF NOT EXISTS idx_doc_sections_doc ON doc_sections (file_id, step_key);





