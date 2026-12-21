"""The Postgres full-text index: pg_textsearch's BM25 index and the vocabulary
beside it, laid on every start (`db_postgres.connect`), as the schema is.

Three objects, all over `item_text`, the generic projection the search reads:

* `item_text_bm25` — a `pg_textsearch` index (Tiger Data, PostgreSQL License)
  over the rows with `indexed = 1`: the counterpart of FTS5's `items_fts`, which
  holds exactly those rows. It indexes `translate(text, '/', ' ')`: Postgres's
  parser reads `12.5/13.5` as a number and a file path `/13.5`, and FTS5
  splits at the slash, so the expression lets both find `13.5`.
* `item_terms` — every word the index holds, once (`COLLATE "C"` so a btree
  answers a LIKE prefix, a trigram index for typos and infix patterns): what
  FTS5's `fts5vocab` is to the SQLite search. A row trigger adds the words of
  every indexed row; it never takes one away — a word nothing contains any more
  is a correction or an expansion that finds nothing, not a wrong hit. It has
  no unique constraint on purpose: an insert that waits for nobody cannot
  deadlock against the pipeline's parallel writers, and the rare duplicate two
  of them race into is read with DISTINCT.
* the text search configuration `mpa_search`: Postgres's `simple` (every token
  as written, lowercased, no stemming, no stopwords — what pg_search's default
  tokenizer did) with contrib `unaccent` in front of it for the word tokens,
  so the index holds "schweissnahte" for "Schweißnähte" the way FTS5's
  unicode61 holds "schweißnahte": a prefix finds the inflected form with an
  umlaut, and `ts_headline` with the same configuration still marks the word
  as it is written. Unlike unicode61, unaccent also spells ß as ss, so the
  exact rung finds both spellings at once.
* the extensions `pg_textsearch` (it must be in `shared_preload_libraries`),
  contrib `pg_trgm` and contrib `unaccent`.

Every query names the configuration itself and filters with
`to_tsvector(...) @@ ...` (`search.adapters.postgres`), so nothing depends on
the session's `default_text_search_config`.

The switch from ParadeDB (`pg_search`, AGPL-3.0): an index whose access method
cannot be loaded makes its whole table unreadable — Postgres opens every index
of a table to plan a query on it. `drop_pg_search` therefore runs before
anything else and drops the extension with its index; where the library is gone
already (the image was switched first), it points the old access method at a
handler Postgres has built in, so the index can be opened once more to be
dropped. The BM25 index is then rebuilt from `item_text`.
"""
from __future__ import annotations

import logging
import threading
import time

_log = logging.getLogger(__name__)

BM25_INDEX = "item_text_bm25"
# Schema-qualified: CREATE INDEX runs with a search_path of pg_catalog only
# (Postgres 17 on), and pg_textsearch resolves the name there.
TEXT_CONFIG = "public.mpa_search"
# Bumped when the index definition changes: an index whose comment says
# anything else is dropped and built again.
_INDEX_VERSION = "mpa-bm25 1"
EXTENSIONS = ("pg_textsearch", "pg_trgm", "unaccent")
# How long a failed setup waits before a new connection tries again: the
# database image may be switched while the backend runs.
RETRY_S = 60.0


def search_text(alias: str = "") -> str:
    """The indexed expression. A query has to repeat it for the planner to
    use the index."""
    column = f"{alias}.text" if alias else "text"
    return f"translate({column}, '/', ' ')"


_CONFIG_SQL = f"""
DO $cfg$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_ts_config c
                   JOIN pg_namespace n ON n.oid = c.cfgnamespace
                   WHERE n.nspname || '.' || c.cfgname = '{TEXT_CONFIG}') THEN
        CREATE TEXT SEARCH CONFIGURATION {TEXT_CONFIG} (COPY = pg_catalog.simple);
        ALTER TEXT SEARCH CONFIGURATION {TEXT_CONFIG}
            ALTER MAPPING FOR asciiword, asciihword, hword_asciipart, word,
                              hword, hword_part, numword, numhword,
                              hword_numpart
            WITH unaccent, simple;
    END IF;
END
$cfg$;
"""


_INDEX_SQL = (
    f"CREATE INDEX {BM25_INDEX} ON item_text USING bm25 (({search_text()}))"
    f" WITH (text_config='{TEXT_CONFIG}') WHERE indexed = 1;"
    f" COMMENT ON INDEX {BM25_INDEX} IS '{_INDEX_VERSION}';")

_VOCABULARY_SQL = f"""
CREATE TABLE IF NOT EXISTS item_terms (term TEXT COLLATE "C" NOT NULL);
CREATE INDEX IF NOT EXISTS idx_item_terms_term ON item_terms (term);
CREATE INDEX IF NOT EXISTS idx_item_terms_trgm
    ON item_terms USING gin (term gin_trgm_ops);
CREATE OR REPLACE FUNCTION mpa_note_terms() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    IF NEW.indexed IS DISTINCT FROM 1 OR NEW.text = '' THEN
        RETURN NULL;
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.text IS NOT DISTINCT FROM NEW.text
       AND OLD.indexed IS NOT DISTINCT FROM NEW.indexed THEN
        RETURN NULL;
    END IF;
    INSERT INTO item_terms (term)
    SELECT w FROM unnest(tsvector_to_array(
        to_tsvector('{TEXT_CONFIG}', {search_text('NEW')}))) AS w
    WHERE NOT EXISTS (SELECT 1 FROM item_terms t WHERE t.term = w);
    RETURN NULL;
END
$fn$;
CREATE OR REPLACE TRIGGER item_text_terms
    AFTER INSERT OR UPDATE OF text, indexed ON item_text
    FOR EACH ROW EXECUTE FUNCTION mpa_note_terms();
"""

_BACKFILL_SQL = f"""
INSERT INTO item_terms (term)
SELECT DISTINCT w FROM item_text it,
     unnest(tsvector_to_array(to_tsvector('{TEXT_CONFIG}',
                                          {search_text('it')}))) AS w
WHERE it.indexed = 1
"""


def _has_extension(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM pg_extension WHERE extname = ?",
                        (name,)).fetchone() is not None


_PG_SEARCH_HANDLER_SQL = """
SELECT quote_ident(n.nspname) || '.' || quote_ident(p.proname)
FROM pg_am a
JOIN pg_proc p ON p.oid = a.amhandler
JOIN pg_namespace n ON n.oid = p.pronamespace
JOIN pg_depend dep ON dep.classid = 'pg_proc'::regclass AND dep.objid = p.oid
                  AND dep.deptype = 'e'
JOIN pg_extension e ON e.oid = dep.refobjid AND e.extname = 'pg_search'
"""


def _drop_without_library(conn) -> None:
    """Drop pg_search where its library is gone: its access method's handler
    becomes Postgres's built-in BRIN handler — enough for the relation cache to
    open the index, which DROP needs and which reads none of its pages — and
    the extension goes with its index in the same transaction. Event triggers
    of the missing library do not fire under `session_replication_role =
    replica`. Both need a superuser, which the image's POSTGRES_USER is."""
    if not conn.execute("SELECT rolsuper FROM pg_roles"
                        " WHERE rolname = current_user").fetchone()[0]:
        raise PermissionError("the database user is not a superuser")
    handlers = [r[0] for r in conn.execute(_PG_SEARCH_HANDLER_SQL).fetchall()]
    script = ["SET LOCAL session_replication_role = replica"]
    script += [f"CREATE OR REPLACE FUNCTION {h}(internal)"
               " RETURNS index_am_handler LANGUAGE internal AS 'brinhandler'"
               for h in handlers]
    script.append("DROP EXTENSION pg_search CASCADE")
    conn.executescript(";\n".join(script))
    conn.commit()


def drop_pg_search(conn) -> bool:
    """Take ParadeDB's pg_search out of a database that comes from the
    ParadeDB image. True when none is left."""
    if not _has_extension(conn, "pg_search"):
        return True
    try:
        conn.executescript("DROP EXTENSION pg_search CASCADE")
        conn.commit()
        _log.warning("Dropped ParadeDB's pg_search and its index; the BM25 "
                     "index is rebuilt with pg_textsearch.")
        return True
    except Exception as exc:   # noqa: BLE001 -- the library may be gone
        conn.rollback()
        _log.warning("DROP EXTENSION pg_search failed (%s); dropping it "
                     "without its library.", exc)
    try:
        _drop_without_library(conn)
    except Exception as exc:   # noqa: BLE001 -- say what to do instead
        conn.rollback()
        _log.error(
            "The database still holds ParadeDB's pg_search (%s). Its index on "
            "item_text cannot be opened without the library, so item_text "
            "cannot be read. Run `DROP EXTENSION pg_search CASCADE;` as a "
            "superuser on the ParadeDB image, then switch to the MPA-Corpus "
            "postgres image (docs/develop/deployment.md).", exc)
        return False
    _log.warning("Dropped ParadeDB's pg_search without its library; the BM25 "
                 "index is rebuilt with pg_textsearch.")
    return True


def _build_index(conn) -> None:
    """Build the BM25 index unless the current definition is there."""
    row = conn.execute(
        "SELECT obj_description(c.oid, 'pg_class') FROM pg_class c"
        " WHERE c.relname = ? AND c.relkind = 'i'", (BM25_INDEX,)).fetchone()
    if row is not None and row[0] == _INDEX_VERSION:
        return
    if row is not None:
        conn.executescript(f"DROP INDEX {BM25_INDEX}")
    t0 = time.monotonic()
    _log.warning("Building the BM25 index %s over item_text …", BM25_INDEX)
    conn.executescript(_INDEX_SQL)
    _log.warning("BM25 index %s built in %.1f s.", BM25_INDEX,
                 time.monotonic() - t0)


def _backfill_vocabulary(conn) -> None:
    """Fill an empty vocabulary from what is indexed already — the first start
    on a database that has rows, which the trigger never saw."""
    if conn.execute("SELECT 1 FROM item_terms LIMIT 1").fetchone():
        return
    if not conn.execute("SELECT 1 FROM item_text WHERE indexed = 1"
                        " LIMIT 1").fetchone():
        return
    t0 = time.monotonic()
    n = conn.execute(_BACKFILL_SQL).rowcount
    conn.commit()
    _log.warning("Search vocabulary filled with %s words in %.1f s.", n,
                 time.monotonic() - t0)


def _warn_orphans(conn) -> None:
    """Name the extensions this image cannot load — the rest of what the
    ParadeDB image put into every database (pgvector, PostGIS, pg_ivm). The
    tool uses none of them, but a dump of the database would name them and
    its restore fail; the runbook drops them (docs/develop/deployment.md)."""
    rows = conn.execute(
        "SELECT extname FROM pg_extension WHERE extname NOT IN"
        " (SELECT name FROM pg_available_extensions)").fetchall()
    if rows:
        _log.warning("Extensions without their files in this image: %s. "
                     "Nothing here uses them; drop them as "
                     "docs/develop/deployment.md describes.",
                     ", ".join(sorted(r[0] for r in rows)))


def ensure(conn) -> bool:
    """Lay the full-text index. Without pg_textsearch (an image that lacks it,
    or does not preload it) the search stays inactive and everything else runs;
    the transaction is rolled back cleanly. True when the search is ready."""
    if not drop_pg_search(conn):
        return False
    try:
        for name in EXTENSIONS:
            conn.executescript(f"CREATE EXTENSION IF NOT EXISTS {name}")
        conn.executescript(_CONFIG_SQL)
        _build_index(conn)
        conn.executescript(_VOCABULARY_SQL)
        conn.commit()
    except Exception as exc:   # noqa: BLE001 -- deliberately broad: deploy should run
        conn.rollback()
        _log.warning(
            "pg_textsearch/BM25 index unavailable (%s) — full-text search "
            "inactive. Use the MPA-Corpus postgres image "
            "(deploy/Dockerfile.postgres): it ships pg_textsearch beside the "
            "contrib modules pg_trgm and unaccent and preloads it "
            "(shared_preload_libraries).", exc)
        return False
    _backfill_vocabulary(conn)
    _warn_orphans(conn)
    return True


_ready: set[str] = set()
_attempted: dict[str, float] = {}
_lock = threading.Lock()


def ensure_once(conn, key: str) -> None:
    """`ensure` once per process and database while it succeeds, and again at
    most every RETRY_S while it does not."""
    if key in _ready or time.monotonic() - _attempted.get(key, -RETRY_S) < RETRY_S:
        return
    with _lock:
        if key in _ready or (time.monotonic() - _attempted.get(key, -RETRY_S)
                             < RETRY_S):
            return
        _attempted[key] = time.monotonic()
        if ensure(conn):
            _ready.add(key)
