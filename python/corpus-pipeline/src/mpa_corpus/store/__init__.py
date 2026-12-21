"""The database side of the engine.

`sql.SqlStore` is the adapter the package ships for the `Store` port: it hands
out connections and owns the schema in `schema_sqlite.sql`. A host that already
has the corpus tables — because it migrates them itself — passes its own
connection factory and skips the schema; a host that has nothing lets the store
create it.
"""
from mpa_corpus.store.sql import SqliteStore, SqlStore

__all__ = ["SqlStore", "SqliteStore"]
