"""A ring spells a value (2026-12-04; the vocabulary aliases until then).

Which spellings mean the same vocabulary value is said in one place, the
search rings of a group (`backend.data.search.rings`). A ring with a member
that equals a value of a vocabulary group (compared by `wnorm`) makes every
member a spelling of that value, at query time only (`mpa_corpus.vocabulary`):

  * a filter — the bar's badge and the query language alike — on a ring
    member finds files stored under the value, and the value finds files
    stored under a member;
  * facet counts group stored spellings under their value;
  * two groups with different rings get different results for one filter;
  * a ring with two values of one vocabulary group is not used for it, and
    the ring editor is told so;
  * `llm.extract` lists a value's ring beside it only when asked, read at run
    time, and off it keeps the step key every pipeline already has;
  * the table `vocabulary_aliases` is gone: its rows move into the
    installation's rings once, merged with what is there, on SQLite and on
    Postgres (the same pass, run in its Postgres form on PGlite); a
    reference file that still carries `aliases` loads without them, with a
    warning.
"""
from __future__ import annotations

import json
import logging

from mpa_corpus import fields, nodes, vocabulary
from mpa_corpus.executors import ingest

FIELD = {"id": "material_group", "type": "enum", "vocabulary": "Werkstoffgruppe",
         "facet": True, "name": {"de": "Werkstoffgruppe"}}
STEEL = {"kind": "material", "members": [
    {"term": "1.4301", "role": "both"}, {"term": "x5crni18-10", "role": "both"},
    {"term": "aisi 304", "role": "target"}]}


#: The table of the vocabulary aliases as it was (2026-11-30), and rows an
#: installation may have had in it.
OLD_TABLE = ("CREATE TABLE vocabulary_aliases (group_name TEXT NOT NULL,"
             " abbreviation TEXT NOT NULL, alias TEXT NOT NULL,"
             " UNIQUE (group_name, abbreviation, alias))")
OLD_ROWS = [("Werkstoffgruppe", "1.4301", "AISI 304"),
            ("Werkstoffgruppe", "1.4301", "X5CrNi18-10"),
            ("Werkstoffgruppe", "Kupfer", "Cu"),
            ("Werkstoffgruppe", "Holz", "Timber")]


def _load(tmp_path, rows):
    (tmp_path / "mdb_Werkstoffgruppe.json").write_text(json.dumps(rows), encoding="utf-8")
    return tmp_path


def _group(conn, name: str) -> int:
    cur = conn.execute("INSERT INTO access_groups (name, created_at)"
                       " VALUES (?, 'x')", (name,))
    conn.commit()
    return int(cur.lastrowid)


def _world(db, tmp_path, rings_of_installation=(STEEL,)):
    from mpa_corpus import testing

    from backend.data.search import rings
    conn = db.connect()
    assert ingest.load_vokabular(conn, _load(tmp_path, [
        {"Werkstoffgruppe": "1.4301", "Bezeichnung": "Edelstahl"},
        {"Werkstoffgruppe": "1.4404", "Bezeichnung": "Edelstahl, Mo"},
        {"Werkstoffgruppe": "Holz", "Bezeichnung": "Holz"},
    ])) == 3
    for doc_id, value in ((1, "1.4301"), (2, "AISI 304"), (3, "Holz"),
                          (4, "X5CrNi18-10"), (5, "1.4404")):
        testing.seed_document(conn, doc_id=doc_id, name=f"r{doc_id}.pdf")
        conn.execute("INSERT INTO file_field_values (file_id, field, value)"
                     " VALUES (?, 'material_group', ?)", (doc_id, value))
    conn.commit()
    rings.write(conn, None, rings.check(list(rings_of_installation)))
    return conn


def _filtered(conn, values, group=None) -> set[int]:
    from backend.data.search import shared
    clause, params = shared._field_clause(FIELD, "", values, None, group=group)
    return {r[0] for r in conn.execute(f"SELECT d.id FROM files d WHERE 1=1{clause}", params)}


def test_a_ring_member_finds_the_value_and_the_value_its_members(db, tmp_path):
    conn = _world(db, tmp_path)
    assert vocabulary.canonical(conn, "Werkstoffgruppe", "AISI-304") == "1.4301"
    assert vocabulary.aliases(conn, "Werkstoffgruppe", "x5crni18 10") == [
        "x5crni18-10", "aisi 304"]
    # A role says nothing here: "aisi 304" is only a target for the ladder.
    assert _filtered(conn, ["aisi 304"]) == {1, 2, 4}
    assert _filtered(conn, ["1.4301"]) == {1, 2, 4}
    assert _filtered(conn, ["Holz"]) == {3}
    # The query language compiles the same way.
    from backend.data.search.lang import compile_ast
    c = compile_ast({"kind": "filter", "field": "material_group", "op": ":",
                     "values": [{"value": "X5CrNi18-10"}]},
                    {"fields": [FIELD], "group": None})
    found = {r[0] for r in conn.execute(f"SELECT d.id FROM files d WHERE 1=1{c.sql}", c.params)}
    assert found == {1, 2, 4}
    conn.close()


def test_facet_counts_merge_a_value_s_spellings(db, tmp_path):
    from backend.api.routes.search import _facet_values
    conn = _world(db, tmp_path)
    counted = {v["value"]: v["docs"] for v in _facet_values(conn, FIELD, None, group=None)}
    assert counted == {"1.4301": 3, "1.4404": 1, "Holz": 1}
    conn.close()


def test_two_groups_with_different_rings_filter_differently(db, tmp_path):
    from backend.data.search import rings
    conn = _world(db, tmp_path)
    plain, own = _group(conn, "Plain"), _group(conn, "Own")
    # "Own" says AISI 304 is another steel; "Plain" reads the installation's.
    rings.write(conn, own, rings.check([{"kind": "synonym", "members": [
        "1.4404", "aisi 304"]}]))
    assert _filtered(conn, ["aisi 304"], group=plain) == {1, 2, 4}
    assert _filtered(conn, ["aisi 304"], group=own) == {2, 5}
    assert _filtered(conn, ["1.4301"], group=own) == {1}
    conn.close()


def test_a_ring_with_two_values_of_one_vocabulary_is_not_used_for_it(db, tmp_path):
    from backend.data.search import rings
    both = {"kind": "synonym", "members": ["1.4301", "1.4404", "edelstahl"]}
    conn = _world(db, tmp_path, rings_of_installation=(both,))
    assert _filtered(conn, ["1.4301"]) == {1}
    assert vocabulary.canonical(conn, "Werkstoffgruppe", "edelstahl") == "edelstahl"
    # The editor is told, and the save is not refused.
    assert rings.clashes(conn, rings.read(conn, None)["rings"]) == [
        {"terms": ["1.4301", "1.4404", "edelstahl"], "group": "Werkstoffgruppe",
         "values": ["1.4301", "1.4404"]}]
    # ... in what the ring editor's routes answer (`GET/PUT .../search-rings`).
    assert rings.page(conn, None)["warnings"] == rings.clashes(
        conn, rings.read(conn, None)["rings"])
    conn.close()


def test_extraction_lists_the_ring_only_when_asked(db, tmp_path):
    from mpa_corpus.executors import metadata
    from backend.data.search import rings
    conn = _world(db, tmp_path)
    asked = fields.asked([{"field": "material_group", "type": "enum",
                           "vocabulary": "Werkstoffgruppe"}])
    plain = metadata.load_vocab(conn, asked)
    shown = metadata.load_vocab(conn, asked, show_aliases=True)
    assert plain["material_group"]["1.4301"] == "Edelstahl"
    assert shown["material_group"]["1.4301"] == "Edelstahl (auch: x5crni18-10, aisi 304)"
    # The pipeline's group reads its own rings, at run time.
    own = _group(conn, "Own")
    rings.write(conn, own, rings.check([{"kind": "synonym", "members": [
        "1.4404", "v4a"]}]))
    shown = metadata.load_vocab(conn, asked, show_aliases=True, domain=own)
    assert shown["material_group"]["1.4404"] == "Edelstahl, Mo (auch: v4a)"
    assert shown["material_group"]["1.4301"] == "Edelstahl"
    # Off, it is not in the fingerprint: no existing pipeline re-keys.
    assert "show_aliases" not in nodes.fingerprint_params("llm.extract", {})
    assert "show_aliases" not in nodes.fingerprint_params("llm.extract", {"show_aliases": False})
    assert nodes.fingerprint_params("llm.extract", {"show_aliases": True})["show_aliases"] is True
    conn.close()


def test_a_reference_file_with_aliases_loads_without_them(db, tmp_path, caplog):
    conn = db.connect()
    with caplog.at_level(logging.WARNING):
        assert ingest.load_vokabular(conn, _load(tmp_path, [
            {"Werkstoffgruppe": "1.4301", "Bezeichnung": "Edelstahl",
             "aliases": ["AISI 304"]}])) == 1
    assert "aliases" in caplog.text
    assert ingest.export_vokabular(conn, "Werkstoffgruppe") == [
        {"Werkstoffgruppe": "1.4301", "label": "Edelstahl"}]
    conn.close()


def test_the_migration_moves_existing_aliases_into_the_installation_s_rings(db, caplog):
    from backend.data.search import rings
    conn = db.connect()
    # An installation from before: the table and two values with aliases.
    conn.execute(OLD_TABLE)
    conn.executemany("INSERT INTO vocabulary_aliases VALUES (?, ?, ?)", OLD_ROWS)
    conn.commit()
    shipped = rings.read(conn, None)
    assert shipped["own"] is False
    with caplog.at_level(logging.WARNING, logger=rings.__name__):
        assert rings.move_vocabulary_aliases(conn) == 4
    assert "moved 4 vocabulary aliases of 3 values" in caplog.text
    now = rings.read(conn, None)
    assert now["own"] is True
    # Merged with what was there: the shipped steel ring had every spelling
    # already, the shipped "kupfer, copper" ring took "cu", and wood came in
    # as a synonym ring of its own; nothing went.
    steel = next(r for r in shipped["rings"]
                 if {"term": "aisi 304", "role": "both"} in r["members"])
    assert steel in now["rings"]
    copper = next(r for r in now["rings"] if {"term": "copper", "role": "both"} in r["members"])
    assert {"term": "cu", "role": "both"} in copper["members"]
    assert {"kind": "synonym", "members": [
        {"term": "holz", "role": "both"}, {"term": "timber", "role": "both"}]} in now["rings"]
    assert len(now["rings"]) == len(shipped["rings"]) + 1
    # The table is gone, and a second start has nothing to do.
    assert rings.move_vocabulary_aliases(conn) == 0
    try:
        conn.execute("SELECT 1 FROM vocabulary_aliases")
        gone = False
    except Exception:   # noqa: BLE001 -- sqlite3.OperationalError
        gone = True
    assert gone
    conn.close()


class _Recorded:
    """A connection that answers from SQLite and writes down every statement
    in the form the Postgres backend sends (`db_postgres._prepare`), its
    parameters inlined, so the same pass can be run on a real Postgres."""

    def __init__(self, conn) -> None:
        self.conn, self.sql = conn, []

    def execute(self, sql, params=()):
        from backend.data.store import db_postgres as pg
        pg_sql, _ = pg._prepare(sql, allow_returning=False)
        self.sql.append(_inlined(pg_sql, params))
        if "information_schema.tables" in sql:
            # SQLite has no such catalogue: answer from its own.
            return self.conn.execute("SELECT 1 FROM sqlite_master WHERE"
                                     " type = 'table' AND name = ?", (params[-1],))
        return self.conn.execute(sql, params)

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()


def _inlined(sql: str, params) -> str:
    def literal(v) -> str:
        if v is None:
            return "NULL"
        if isinstance(v, (int, float)):
            return str(v)
        return "'" + str(v).replace("'", "''") + "'"
    parts = sql.split("%s")
    assert len(parts) == len(params) + 1, sql
    out = parts[0]
    for value, rest in zip(params, parts[1:]):
        out += literal(value) + rest
    return out.replace("%%", "%") + ";"




def test_the_migration_runs_on_postgres(db):
    """The same pass on the other backend: recorded on SQLite, run in its
    Postgres form against a real Postgres (PGlite, `js/pgcheck`) whose
    schema is `PG_SCHEMA` and which still has the old table and its rows."""
    import pytest
    from test_the_postgres_schema_runs import _run

    from backend.data.search import rings
    from backend.data.store import db_postgres as pg
    from backend.data.store import backend_name
    if backend_name() != "sqlite":
        pytest.skip("the pass is recorded on SQLite")
    conn = db.connect()
    conn.execute(OLD_TABLE)
    conn.executemany("INSERT INTO vocabulary_aliases VALUES (?, ?, ?)", OLD_ROWS)
    conn.commit()
    recorded = _Recorded(conn)
    assert rings.move_vocabulary_aliases(recorded) == 4
    assert any(s.startswith("DROP TABLE vocabulary_aliases") for s in recorded.sql)
    conn.close()
    rows = ", ".join(f"('{g}', '{a}', '{x}')" for g, a, x in OLD_ROWS)
    result = _run([
        {"id": "PG_SCHEMA", "sql": pg.PG_SCHEMA},
        {"id": "old", "sql": OLD_TABLE + f"; INSERT INTO vocabulary_aliases VALUES {rows};"},
        *({"id": f"move:{n}", "sql": s} for n, s in enumerate(recorded.sql)),
        {"id": "check", "sql": """
        DO $$ BEGIN
          IF to_regclass('vocabulary_aliases') IS NOT NULL THEN
            RAISE EXCEPTION 'the old table stays';
          END IF;
          IF (SELECT count(*) FROM search_rings
              WHERE domain IS NULL AND term IN ('cu', 'timber')) <> 2 THEN
            RAISE EXCEPTION 'the aliases did not move';
          END IF;
          IF (SELECT value FROM app_settings WHERE key = 'search_rings') <> '1' THEN
            RAISE EXCEPTION 'the installation does not read its own rings';
          END IF;
        END $$;"""}])
    assert result == {"ok": True}, result


def test_a_decomposed_umlaut_spells_the_same_value():
    # `u` + U+0308 is how a PDF text layer or a Mac may hand over `ü`; folded
    # one code point at a time it kept its mark and compared unequal.
    assert vocabulary.wnorm("Pru\u0308fdatum") == vocabulary.wnorm("Prüfdatum")
    assert vocabulary.fold("GRO\u0308SSE") == "grosse"
