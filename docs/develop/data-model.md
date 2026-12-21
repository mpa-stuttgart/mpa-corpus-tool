# Data model

At the centre of the data model is the content model, and it has one idea: **everything is an
item**. A file, a page, a slide, a cropped figure, a layout block, a passage, an evidence unit,
a deep reading of a page — each is a row in `items` with a type, a parent and an address. Text,
vectors, statements and links hang off items in tables of their own, each keyed by the step that
wrote them.

## The content model: items and content types {#items-and-content-types}

A **content type** (`mpa_corpus.content`) declares what kind of item exists: its id, its
parent type, whether it is citable, whether it is indexable, and the shape of its locator
(its address inside the file). Plugins contribute content types (`pdf/figure`,
`office/section`, `image/picture`, …); the engine brings a few of its own:

| Type | Parent | Citable | Indexable | What it is |
|---|---|---|---|---|
| `mpa/file` | — | yes | yes | the file itself |
| `mpa/page` | file | yes | yes | a page of a divided document |
| `mpa/passage` | any part (`*part`) | no | yes | an overlapping text window, carries the vector in a text-RAG pipeline |
| `mpa/evidence` | any part | no | no | an evidence unit assembled by the document graph |
| `mpa/analysis` | any part | no | yes | a deep reading of a page by a vision model |

Two derived notions matter for search:

- **Where an item sits is said by its type.** The locator (`place`) is typed; there is no
  generic `page_no` and no `#page=` URL fragment. A file is not measured in pages: its parts
  (`files.parts`, `part_type`, `native_chars`) are whatever its plugin divides it into.
- **The hit level is derived.** `content.is_passage(type)` says whether an item is offered as
  a hit in its own right: the shallowest indexable level of a file, nothing below it. A page
  is one; a crop on that page is not, so the same statement is not offered twice.

### One door: `items.make`

Items are created only through `items.make`. A set of parts is replaced as a whole; an existing
division is adopted by address, so item ids (to which citations point) survive a re-run. A
step that adopts a division still writes its own reading under its own key (`items._adopt`) —
otherwise readers would silently compose an empty string.

## Tables

```text
 files ──< items ──< item_text          (text of an item, per step)
   │        │  ├──< item_statements     (what a step says about an item)
   │        │  ├──< item_vectors        (text embedding, per step)
   │        │  ├──< item_visual_vectors (image embedding, per step)
   │        │  └──< item_links          (caption_of, refers_to, interprets)
   │        └── parent_id -> items
   ├──< file_text           (assembled full text, per projection)
   ├──< file_renditions     (the whole file in another form)
   ├──< file_attributes     (facts a step derived)
   ├──< file_field_values   (searchable field values, per projection)
   └──< file_aspects        (which aspects are wanted)
```

| Table | Key | Purpose |
|---|---|---|
| `files` | `id` | one row per file (or folder) in a project: `project_id`, `parent_id`, `path_in_project`, `content_type`, `content_revision`, `aspects`, `source_aspects` (the scope a rule of its source set, see [Pipeline engine](./pipeline-engine#a-source-sets-the-scope-of-its-files)), `parts`, `part_type`, `native_chars`, `file_size` |
| `items` | `id` | type, `file_id`, `file_version`, `parent_id`, `ordinal`, `locator` (JSON), producing `step_key` (NULL = structural), `blob_ref` |
| `item_text` | `(item_type, item_id, step_key)` | the text of an item as a step published it; `label` (what its maker knew, e.g. a context line), `indexed` (is the row in the FTS), `source_step` (whose reading it is), `text_key` |
| `item_statements` | `(item_type, item_id, step_key)` | readings, descriptions, structured extractions, review verdicts; `role`, `verdict`, `detail` |
| `item_vectors` | `(item_type, item_id, step_key)` | text embedding with `model` and `dim` |
| `item_visual_vectors` | `(item_type, item_id, step_key)` | image embedding |
| `item_links` | `(step_key, from, to, kind)` | relations between items: `caption_of`, `refers_to`, `interprets` |
| `file_text` | `(file_id, file_version, step_key)` | the assembled text of a whole file |
| `file_renditions` | `(file_id, file_version, kind, step_key)` | e.g. a searchable PDF copy or a `.docx` made from a `.doc`; `live` marks the one the viewer gets |
| `file_digests` | `(file_id, file_version)` | the blake2b of a file's bytes, hashed once per generation and only for a file that has a candidate copy: what proves two files copies (see [Pipeline engine](./pipeline-engine#a-copy-is-analysed-once-within-its-group)) |
| `file_attributes` | `(file_id, step_key, key, ordinal)` | facts a step derived about a file (customer, date, year …) |
| `file_field_values` | `(file_id, field, step_key, ordinal)` | the projected, filterable values; `num` for numeric sort and range |
| `step_results` | `(step_key, target_kind, target_id)` | one row per item a step finished, with the `outcome` port it left through; `ms` its wall clock, `cpu_ms` the CPU it cost (what a plugin reported plus what the core spent, NULL where nothing was measured; never part of a key); `file_id` the file the row is about, filled by the database (see below) |
| `pipelines`, `pipeline_nodes`, `pipeline_edges`, `pipeline_runs` | | the graphs and their versions, see [Pipeline engine](./pipeline-engine) |
| `file_changes` | `id` | change feed for the backlog, forgotten once applied |
| `backlog_clean` | `(run_id, node_id)` | a step of a finished run swept to nothing: the digest of its statement and when; a restart restores it instead of sweeping |
| `item_exclusions` | | an item's `text`, `vector` or `visual` channel switched off |
| `demands`, `item_demands` | | requests for analysis and the rows they marked |

`retention.sweep` keeps two generations of everything around an item; older generations are
dropped by file. The previous generation stays readable at its address, so a citation pinned
to it still resolves, but search answers only from the file's current generation: when the
bytes on the share change, the file has no hits until its new version has been divided.

### Comparing texts by key

`item_text` and `item_statements` carry a generated column `text_key` (Postgres: `md5` of the
text; SQLite: the text; empty = NULL). "Is this merge still current?" is answered by comparing
keys, never by reading texts (`pick_sql(keyed=True)`); a count never reads text.

### A step result knows its file {#result-file}

Every page that shows a pipeline's results keeps to the files of its group's domain, and a
`step_results` row names an item, not a file. Until December 2026 the file was looked up per
row, a correlated subquery into `items` for every row a count touched. The edge counts of an
open editor run one count per outcome port every five seconds, and on a production corpus
(3.7 million results, 4.7 million items) that one statement was 70 % of all the time the
database spent over 52 days.

The file is now a column, `step_results.file_id`, behind the index `(step_key, outcome,
file_id)`. An item never changes its file and a result is deleted with its item, so the answer
is fixed when the row is written. **The database writes it, not the writers**: a trigger fills
it on every insert that leaves it empty (`mpa_corpus.result_files`; Postgres before the row is
written, also on an upsert over an older row, SQLite right after), the same way the change feed
names a row's file. The core has many writers, and one that forgot the column would make its
results silently disappear from every page. The change feed's trigger on `step_results` lists
the columns it fires on and leaves `file_id` out, so filling it names no file to the backlog.

Rows from before the column are filled once, in the background, by the process that
schedules: in batches along the primary key, each committed on its own, and on Postgres
skipping rows a slice has locked (`SKIP LOCKED`), so the backfill never waits on a slice.
A row whose item is gone keeps NULL, which no scope holds, as before.

The index loop asks a similar question of every blob key it lists: is it claimed by a file,
a rendition or an item? It used to read all three columns whole each pass (5.1 million rows
every twenty seconds); it now asks per key, through partial indexes on `files.storage_ref`,
`file_renditions.blob_ref` and `items.blob_ref`, and only about keys it has not seen claimed
within the last hour (`mpa_corpus.blob_refs`).

### One spelling for every text {#one-spelling}

The same character reaches the store in several shapes, and a keyword search
finds only the shape it is given. Measured on a production corpus in December
2026, there are five classes; the umlaut problem that was reported is one of
them:

| Class | As it arrives | Stored as |
| --- | --- | --- |
| Symbol fonts (Word, many PDF producers) | `U+F073`, `U+F065`, `U+F044` | σ, ε, Δ |
| Ligatures | `Einﬂuss`, `Oberﬂäche` | Einfluss, Oberfläche |
| pdfTeX's spacing accents | `K¨uhl` | Kühl |
| Lookalikes | `∆K`, `µm`, `ϕ`, `℃`, `𝜎` | ΔK, μm, φ, °C, σ |
| Damage | `PrÃ¼fung`, C1 controls, soft hyphens, a workbook read as Shift-JIS (`ｵm`) | Prüfung, removed, μm |

`mpa_corpus.spelling.spell` repairs all five: ftfy for the encoding damage,
explicit tables for the rest, NFC at the end. It is idempotent.

**A workbook read as Shift-JIS.** Some workbooks hold cells a program wrote in
Windows-1252 and something read as Shift-JIS, next to cells typed correctly.
A single byte became a halfwidth katakana (µ→ｵ, °→ｰ, Ä→ﾄ, ß→ﾟ); a lowercase
accented letter joined the byte after it into a kanji or a private-use code
(`ä`+`n`→舅). Both are undone, but only in a text that has a halfwidth katakana
and whose every kana and kanji undoes to an accented letter and the character
after it. Real Japanese fails that: kana and the common kanji start with other
bytes. A ü began a pair Shift-JIS does not know and was lost as U+FFFD; that
cannot be undone.

**Where text is spelled.** Where a step's own words come in: `items.make` (the
text and label of every item made), a plugin's reading of an existing item
(`executors/remote.py`), and a model's statement (the vision steps, the deep
reading). A copy is never spelled again. A merge and a projection are done when
their `text_key` equals their input's, so a copy spelled differently from its
source would never be done. For the same reason, text stored before the
spelling existed stays as it is until its step computes again. The PDF and
Office plugins moved their versions with this change, so their pages, sections,
slides and sheets are computed again.

**What the text alone cannot decide.** A ´ before a letter is as often an
apostrophe (`t´s`) or a prime (`γ´`) as an accent. A `£` is a pound sign unless
its font is Symbol, where it is ≤. Those cases are decided by the plugin that
sees the glyphs ([PDF plugin](../plugins/reference-plugins.md#pdf-plugin),
[Office plugin](../plugins/reference-plugins.md#office-plugin)). The core's own
rules are only the ones no other reading contradicts: a spacing ¨ before a vowel,
and private-use codes in the Symbol range (U+F0A7 being the Wingdings bullet
Word draws its lists with).

**The query side.** A query is spelled by the same function before it meets the
store ([Search and retrieval](retrieval.md#the-keyword-ladder)). The readers'
loose match folds the same lookalikes, and the PDF reader also folds Symbol's
private-use codes. `test_text_is_spelled_one_way.py` holds the tables equal
across the engine, the plugin SDK and the reader.

## Readings, element texts and projections

A step that reads an item writes a **reading** (element text) under its own `step_key`. A
merge (`text.compose`) chooses among readings; among equally near readings the one whose edge
has the higher `pipeline_edges.precedence` wins. A merge is current when it matches its inputs
(`C_COMPOSED`, compared via `text_key`).

A **projection** is the end of a branch: `store.item` publishes the text and vector of one item
type for one pipeline. Every pipeline holds its own projection — `step_key` is part of the key
of `item_text`, `file_text` and `file_field_values` (`work.projection_step`) — so two pipelines
can be compared side by side on the same files. Publishing text **is** the full-text index;
there is no separate passage index step.

The **live** projection (rows with an empty `step_key`, `live` renditions, columns on `files`)
is written only by the adopted run of the file's own group. A read that names no data state
reads the live projection.

## What is known about a file

Facts about a file are derived, not stored by hand: steps write `file_attributes`;
`store.attributes` projects them into `file_field_values` and columns. A field is declared
three ways — a declaration (`declares_fields`), a question (`ask`), a derivation
(`attr.derive`) — and fields belong to the data state (`fields.catalog(pipeline)`, types
`string | text | int | date | enum | multi`, plugin fields namespaced). `/api/filters` is the
registry the browser reads; sorting uses `name`, `length` or `field:<id>`.

### Vocabulary values and their spellings

A closed list of values lives in the `vocabulary` table (`group_name`, `abbreviation` = the
value, `label`, `icon`); a field names the groups it takes values from (`vocabulary` cell,
`fields.vocabulary_groups`). The value is the canonical spelling.

The reference files load the values: `PUT /api/import/reference/mdb_<group>.json`, then `POST
/api/import/reference-reload`. A row is the value and its label by position.
`GET /api/import/reference/mdb_<group>.json` exports a group in the same shape, so the list
round-trips through a file edited outside the tool.

Other spellings of a value (a material number beside its short name, a trade name) are said in
one place, the [search rings](./retrieval#search-rings) of the group in whose context a query
runs (since 2026-12-04): a ring with a member that equals a value of a vocabulary group makes
every member of that ring a spelling of that value. Roles do not matter for this exact
comparison; they keep their meaning for the search ladder. One resolver reads them,
`mpa_corpus.vocabulary` (`canonical`, `aliases`, `spellings`), comparing spellings folded and
without separators (`wnorm`, the same key as the material rings) and caching per group and
vocabulary group until a ring is saved or the vocabulary reloaded. The engine gets the rings
from the host (`runtime.Runtime.rings`): the group's own, else the installation's, else the
shipped ones. Spellings act at query time only, so no step key moves:

- a filter (the bar's badge and the query language) expands a requested value to all its
  spellings, so a ring member finds files stored under the value and the reverse
  (`shared.spelled`, which also takes the stored spellings of the same key, since ring members
  are lowercased);
- facet counts group stored spellings under their value, one entry per value;
- `llm.extract` lists the other members of a value's ring beside it only when its node
  parameter `show_aliases` is on, from the rings of the pipeline's group. Turning it on changes
  the prompt and therefore the step key; off (the default), the parameter stays out of the
  fingerprint (`Param.keyed_when_set`). The members are read at run time and are not keyed:
  editing a ring recomputes no extraction.

A ring that holds two values of the same vocabulary group is not used for that group, since its
counts would merge two values. The ring editor marks such a ring when it is saved
(`rings.clashes`, `warnings` of `GET/PUT .../search-rings`); the save is not refused.

From 2026-11-30 to 2026-12-04 the spellings were vocabulary aliases, a table
`vocabulary_aliases` loaded from an `aliases` list in the reference files. The table is gone: on
the first start after the change each database moves its rows into the installation's rings
(each value with its aliases one `synonym` ring, every member `both`, joined to a ring there
that shares a term), logs how many it moved and drops the table
(`rings.move_vocabulary_aliases`, SQLite and Postgres). A reference file that still has an
`aliases` key loads without it and logs a warning.

The vocabulary values themselves are installation-wide.

## The three schema places

The schema is maintained in three places, deliberately:

| File | Role |
|---|---|
| `python/app/backend/data/store/db_sqlite.py` (`SCHEMA`) | the core's full SQLite schema, including access tables and `HOST_WATCHES` |
| `python/app/backend/data/store/db_postgres.py` (`PG_SCHEMA`) | the same for Postgres; every `INSERT OR REPLACE` table needs an entry in `_UPSERT_PK`; columns holding bytes or file ids are `BIGINT` (`WIDENED_COLUMNS`) |
| `python/corpus-pipeline/src/mpa_corpus/store/schema_sqlite.sql` | the engine's schema: a true subset of the core's, for a core without a schema of its own |

The access tables (`access_groups`, `group_members`, `project_shares`, `projects.group_id`)
exist only in the core schemas; the engine knows nothing about people.

There is **no migration chain**. `ensure_schema()` runs at every start and creates what is
missing; it is idempotent. An existing Postgres database is widened at start according to the
catalogue. If a migration chain ever comes back, a new column needs a `PRAGMA table_info`
guard.

::: warning
When you add a table that the derivation of open work reads, add a `Watch` for it
(`mpa_corpus.changes`, `db_sqlite.HOST_WATCHES` for core tables). Otherwise changes to it do not
reach the backlog and work stays invisible until the daily audit.
:::

## Data files in development

| Path | Content |
|---|---|
| `data/mpa.db` | the SQLite index; generated and reproducible (`python tools/corpus_cli.py ingest`) |
| `data/agent_checkpoints.db` | LangGraph checkpoints, separate from the index |
| `.env` | secrets such as `MPA_AUTH_PEPPER` (gitignored) |
