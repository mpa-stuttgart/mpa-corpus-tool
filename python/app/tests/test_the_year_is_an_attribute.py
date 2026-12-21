"""The year has no column (2026-08-25).

`files.year_guess` was a column, and the search ladder read it through a
hand-written expression:

    COALESCE(CAST(substr(m.test_date, 1, 4) AS INTEGER), d.year_guess)

Two things were wrong with that, and only the first was known.

It is a PRECEDENCE — what a model read out of the report beats a guess from the
file's name — expressed in SQL, in seven places on two dialects. Precedence has
belonged to the topology since stage 8: `work.attribute_steps` puts the later
step first, so the same rule falls out of the graph with nothing written down.

The second was found by measuring before moving. On a corpus with a complete
extraction, one file in five had a test-date year that disagreed with the column,
by up to 22 years — and the column was the wrong one every time it was checked.
It had also stopped being produced: the filename heuristic left with the
importer in stage 8 and no step replaced it, so `store.attributes`, which clears
a column no live step speaks to, had been emptying it ever since (14 of 205
files left on the development corpus).

So the year is a stated fact like `customer`: `llm.extract` says it from the
test date, `attr.regex` can say it from the filename once a deployment writes a
pattern, and one generic predicate filters it.
"""
from __future__ import annotations

from backend.data.search import lang
from mpa_corpus import fields as declarations
from mpa_corpus import graph as pipelines

#: The corpus the seed draws. Since 2026-08-29 the year is not a fact of the
#: ENGINE either — the ten the MPA reads out of a report are the extraction
#: step's declaration, so `jahr:` means something exactly where a graph said it
#: does. It is still the one comparable field and still has no column; what
#: changed is who says it exists.
CATALOG = declarations.json({
    "nodes": [{"node_id": "attributes", "kind": "store.attributes",
               "params": {"fields": [dict(f) for f in pipelines._SEED_FIELDS]}}],
    "edges": []})


def compile_ast(node, scope=None, **kw):
    return lang.compile_ast(node, {**(scope or {}), "fields": CATALOG}, **kw)


def _ast(node: dict) -> dict:
    return {"version": 1, "root": node, "diagnostics": []}


def _year(op: str, *values) -> dict:
    return {"kind": "filter", "field": "year", "op": op,
            "values": [{"raw": str(v), "value": v} for v in values]}


def _file(conn, file_id: int, name: str) -> None:
    conn.execute(
        "INSERT INTO projects (id, name, created_at, updated_at)"
        " VALUES (?,?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
        (file_id, name))
    conn.execute(
        "INSERT INTO files (id, project_id, name, path_in_project,"
        " content_type, storage_plugin, storage_ref, filename)"
        " VALUES (?,?,?,?, 'application/pdf', 'builtin', ?,?)",
        (file_id, file_id, name, name, name, name))


def _states(conn, file_id: int, year: str) -> None:
    """What `store.attributes` leaves behind — the live value as text, and
    since 2026-08-29 the same value on its NUMBER LINE beside it.

    `num` is what a range and a sort read, so a row written without it is a
    year nothing can compare. Built through the same function the projection
    uses (`fields.numeric`), because a test that spelled the number itself
    would be a second opinion about what a comparable value is."""
    conn.execute(
        "INSERT INTO file_field_values (file_id, field, value, num, ordinal)"
        " VALUES (?, 'year', ?, ?, 0)",
        (file_id, year,
         declarations.numeric(declarations.Field("year", type="int"), year)))


# --- the column is gone from all four maintenance points ---------------------

def test_no_schema_still_carries_the_column():
    """The rule `CLAUDE.md` states: a table change belongs in all four places,
    or the next start lays the old table beside the new one. Here it is the
    other way round — a column that survives in one of them is a column a fresh
    database gets back, and then the ladder reads two sources again."""
    from pathlib import Path

    from backend.data.store import db_postgres, db_sqlite

    package = (Path(__file__).resolve().parents[3] / "python" /
               "corpus-pipeline" / "src" / "mpa_corpus" / "store" /
               "schema_sqlite.sql").read_text(encoding="utf-8")
    for name, sql in (("db_sqlite.SCHEMA", db_sqlite.SCHEMA),
                      ("PG_SCHEMA", db_postgres.PG_SCHEMA),
                      ("schema_sqlite.sql", package)):
        assert "year_guess" not in sql, name


def test_the_field_has_no_column_and_is_offered_as_a_facet():
    graph = {"nodes": [{"node_id": "attributes", "kind": "store.attributes",
                        "params": {"fields": [dict(f)
                                              for f in pipelines._SEED_FIELDS]}}],
             "edges": []}
    year = declarations.get("year", graph)
    assert year is not None and not year.column and year.type == "int"
    assert year.facet
    assert "year" in {f.id for f in declarations.contributed(graph)}
    # And it is DERIVED rather than asked for. That was a `from` cell on the
    # declaration until 2026-08-31, resolved inside the model executor — so the
    # one step that spends a model derived a year and a filename rule that read
    # a perfectly good date derived nothing. It is a rule on `attr.derive` now,
    # and the seeded extraction does not ask for it.
    assert {"to": "year", "op": "year", "from": "test_date"} \
        in [dict(r) for r in pipelines._SEED_DERIVATIONS]
    assert "year" not in {row["field"] for row in pipelines._SEED_ASK}
    # An engine that was never told about this archive knows no year at all —
    # which is the change. It was a registration in `mpa_corpus.fields`.
    assert declarations.get("year") is None


# --- the predicate finds real rows -------------------------------------------

def test_a_year_only_in_the_projection_is_found(db):
    """End to end against a real database: nothing writes a column, and the
    compiled clause still selects the file."""
    conn = db.connect()
    _file(conn, 1, "alt.pdf")
    _file(conn, 2, "neu.pdf")
    _states(conn, 1, "1998")
    _states(conn, 2, "2024")
    conn.commit()

    compiled = compile_ast(_ast(_year(":", 2024)))
    rows = conn.execute(
        f"SELECT d.id FROM files d WHERE 1=1{compiled.sql}",
        compiled.params).fetchall()
    assert [r[0] for r in rows] == [2]

    compiled = compile_ast(_ast(_year(":<", 2000)))
    rows = conn.execute(
        f"SELECT d.id FROM files d WHERE 1=1{compiled.sql}",
        compiled.params).fetchall()
    assert [r[0] for r in rows] == [1]
    conn.close()


def test_a_range_is_arithmetic_and_not_lexical(db):
    """The values are TEXT in `file_field_values` — one shape for every type —
    so the predicate CASTs. Without it `999` would sort above `1998` and a
    range would answer nonsense that looks like an answer."""
    conn = db.connect()
    _file(conn, 1, "a.pdf")
    _states(conn, 1, "1998")
    conn.commit()

    compiled = compile_ast(_ast(_year("..", 2010, 1990)))
    assert conn.execute(f"SELECT COUNT(*) FROM files d WHERE 1=1{compiled.sql}",
                        compiled.params).fetchone()[0] == 1
    conn.close()


def test_negation_keeps_the_files_without_a_year(db):
    """An EXISTS is true or false and never NULL, so `NOT jahr:2024` means
    "everything else, the files that have no year included" — which is what a
    person reads into it. The column form needed an explicit `IS NOT NULL` in
    front of it to promise the same thing."""
    conn = db.connect()
    _file(conn, 1, "mit.pdf")
    _file(conn, 2, "ohne.pdf")
    _states(conn, 1, "2024")
    conn.commit()

    compiled = compile_ast(_ast({"kind": "not", "child": _year(":", 2024)}))
    rows = conn.execute(
        f"SELECT d.id FROM files d WHERE 1=1{compiled.sql}",
        compiled.params).fetchall()
    assert [r[0] for r in rows] == [2]
    conn.close()
