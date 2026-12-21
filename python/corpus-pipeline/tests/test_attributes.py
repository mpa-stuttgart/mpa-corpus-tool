"""What is known about a file — derived, not imported (2026-08-21).

Until this stage a document type was a table of German regexes compiled into
the import path, and an order number was matched against the register by a
function nobody could change without a deploy. Both ran once, before any
pipeline existed, and neither carried a step_key: two pipelines could not
disagree, an edit invalidated nothing, and the value in the column was as old
as the day the file arrived.

These tests hold the replacement to three promises:

  * a rule list is ORDERED and the first value for a field wins — that is what
    makes "Abschlussbericht before Bericht" a property of the list rather than
    a comment above a constant,
  * the projection writes what the LIVE steps say, and clears a column they
    have stopped saying anything about,
  * silence is not a statement: a file no step has spoken about keeps what it
    had. The holdings were labelled by the importer, and a pipeline whose rule
    list is still empty must not erase them on activation.
"""
from __future__ import annotations

from mpa_corpus import attributes, fields, graph as pipelines, runner, work
from mpa_corpus.executors import attributes as ops
from mpa_corpus.testing import seed_document as _doc

# The MPA's own vocabulary, as a PARAMETER — which is the whole point. Nothing
# in the engine knows these words; this test does, because it stands in for a
# deployment that configured them.
MPA_PATTERNS = [
    {"pattern": r"^(?P<mpa_no>\d{4,10}[A-Z]?)[_ ]"},
    {"pattern": r"(?i)abschlu[ßs]+bericht", "field": "doc_type",
     "value": "Abschlussbericht"},
    {"pattern": r"(?i)bericht|report", "field": "doc_type", "value": "Bericht"},
    {"pattern": r"(?<!\d)(?P<year>(?:19|20)\d{2})(?!\d)"},
    {"pattern": r"^\d+[_ ]+(?P<title_guess>.+)$"},
]
#: What the filename step says it can KNOW. `year` has no column, so without a
#: declaration it is a value nothing can name, type or show — a step states the
#: fields it declared and no others (`mpa_corpus.fields`, 2026-08-29). The four
#: with columns need none: they are built in because they ARE columns.
MPA_FIELDS = [
    {"id": "year", "type": "int", "name_de": "Jahr", "name_en": "Year",
     "facet": "yes"},
]
MPA_CLEANUP = [
    {"field": "title_guess", "pattern": r"(19|20)\d{2}([-_.]\d{2}){0,2}"},
    {"field": "title_guess", "pattern": r"abschlu[ßs]+bericht|bericht|report"},
    {"field": "title_guess", "pattern": r"\.pdf$"},
]


# --- The rules themselves ----------------------------------------------------

def test_the_first_row_that_matches_a_field_wins_it():
    """Order IS the precedence. A final report must not read as a report
    because the shorter pattern happens to match too."""
    found = ops.apply_patterns("881234_Abschlussbericht_Reibschweissen_1998.pdf",
                               MPA_PATTERNS, MPA_CLEANUP)
    assert found["doc_type"] == ["Abschlussbericht"]
    assert found["mpa_no"] == ["881234"]
    assert found["year"] == ["1998"]


def test_a_year_is_not_read_out_of_a_longer_number():
    """The AiF number 20477N must not become the year 2047 — the lookaround
    that used to sit in `parse_filename`, now in a row a person can see."""
    found = ops.apply_patterns("20477N_Bericht.pdf", MPA_PATTERNS, MPA_CLEANUP)
    assert "year" not in found
    assert found["doc_type"] == ["Bericht"]


def test_cleanup_subtracts_what_a_capture_group_cannot():
    """A title is what is LEFT once the type word and the date are gone."""
    found = ops.apply_patterns("881234_Bericht_Reibschweissen_1998.pdf",
                               MPA_PATTERNS, MPA_CLEANUP)
    assert found["title_guess"] == ["Reibschweissen"]


def test_a_broken_regex_costs_its_own_row_and_nothing_else():
    """A rule list is input a person typed, not code. One bad row must not
    take the step down — it would take every file with it."""
    found = ops.apply_patterns(
        "881234_Bericht.pdf",
        [{"pattern": "(unclosed"}, *MPA_PATTERNS], MPA_CLEANUP)
    assert found["doc_type"] == ["Bericht"]


def test_stop_after_match_stops_the_whole_list():
    found = ops.apply_patterns("881234_Bericht.pdf", MPA_PATTERNS,
                               stop_after_match=True)
    assert list(found) == ["mpa_no"]


# --- Looking a value up ------------------------------------------------------

def _register_rows():
    return [{"order_no": "890900/000", "nr_digits": "890900000",
             "project": "Vorhaben A"},
            {"order_no": "881234", "nr_digits": "881234",
             "project": "Vorhaben B"}]


def test_a_short_number_finds_the_long_register_entry():
    """`8909` on the file, `890900/000` in the register: either may be the
    prefix of the other, which is why the mode exists at all."""
    hit = ops.lookup("8909", _register_rows(), "register",
                     match="longest_prefix", how="digits", min_length=4)
    assert hit["project"] == "Vorhaben A"


def test_a_number_shorter_than_the_minimum_matches_nothing():
    assert ops.lookup("88", _register_rows(), "register",
                      match="longest_prefix", how="digits", min_length=4) is None


def test_exact_is_exact():
    assert ops.lookup("881234", _register_rows(), "register",
                      match="exact", how="digits") is not None
    assert ops.lookup("8812", _register_rows(), "register",
                      match="exact", how="digits") is None


def test_the_catalogue_offers_what_the_executor_knows():
    """The node's `select` options are a second copy of these lists — the
    inspector needs them without importing an executor. This is the seam where
    they would drift apart."""
    from mpa_corpus import nodes as node_types

    lookup = node_types.get("attr.lookup")
    assert set(lookup.params["reference"].options) == set(ops.REFERENCES)
    assert set(lookup.params["match"].options) == set(ops.MATCH_MODES)
    assert set(lookup.params["normalize"].options) == set(ops.NORMALIZE)


# --- End to end through the graph --------------------------------------------

def _chain(conn, name="Attribute"):
    """source -> attr.regex -> attr.lookup -> store.attributes, with the
    filename step also feeding the projection: a file whose number the register
    does not know still has a document type worth showing."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "name", "kind": "attr.regex",
         "params": {"patterns": MPA_PATTERNS, "cleanup": MPA_CLEANUP},
         "pos_x": 100, "pos_y": 0},
        {"node_id": "register", "kind": "attr.lookup", "params": {},
         "pos_x": 200, "pos_y": 0},
        # The declaration sits on the projection since 2026-08-31 — one owner
        # per pipeline, so a second way of extracting `year` costs no second
        # copy of what `year` IS.
        {"node_id": "store", "kind": "store.attributes",
         "params": {"fields": MPA_FIELDS}, "pos_x": 300, "pos_y": 0},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "name",
         "to_port": "in"},
        {"from_node": "name", "from_port": "out", "to_node": "register",
         "to_port": "in"},
        {"from_node": "register", "from_port": "out", "to_node": "store",
         "to_port": "in"},
        {"from_node": "name", "from_port": "out", "to_node": "store",
         "to_port": "in"},
    ]
    p = pipelines.create(conn, name, nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def _seed_register(conn):
    conn.executemany(
        "INSERT INTO register (order_no, nr_digits, project) VALUES (?,?,?)",
        [(r["order_no"], r["nr_digits"], r["project"]) for r in _register_rows()])
    conn.commit()


def _blank_file(conn, doc_id, name):
    """A file as the importer leaves it now: bytes, pages, and nothing that
    was read out of its name."""
    _doc(conn, doc_id=doc_id, name=name)
    conn.execute("UPDATE files SET mpa_no = NULL, doc_type = NULL"
                 " WHERE id = ?", (doc_id,))
    conn.commit()


def test_the_chain_derives_and_projects(db):     # noqa: F811
    conn = db.connect()
    _seed_register(conn)
    _blank_file(conn, 1, "881234_Abschlussbericht_Reibschweissen_1998.pdf")
    p, by_id = _chain(conn)

    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["register"], [1])

    # Derived, and still nowhere near the columns the search reads.
    row = conn.execute("SELECT doc_type, project FROM files WHERE id = 1").fetchone()
    assert row["doc_type"] is None and row["project"] is None

    runner.run(conn, p, by_id["store"], [1])
    row = conn.execute(
        "SELECT mpa_no, doc_type, title_guess, order_no, project"
        " FROM files WHERE id = 1").fetchone()
    assert row["doc_type"] == "Abschlussbericht"
    assert row["mpa_no"] == "881234"
    assert row["title_guess"] == "Reibschweissen"
    assert row["order_no"] == "881234"
    assert row["project"] == "Vorhaben B"
    # The year has no column since 2026-08-25 — it is a stated fact like a
    # plugin's field, so the same step projects it into `file_field_values`.
    # Read back as TEXT, because that table holds one shape for every type and
    # the CAST is the reader's (`lang._attribute_predicate`).
    assert attributes.projected(conn, 1)["year"] == ["1998"]
    conn.close()


def test_the_nearer_step_wins_a_field(db):     # noqa: F811
    """A lookup refines what the filename guessed. Neither node names the
    other — the precedence is distance in the graph."""
    conn = db.connect()
    _seed_register(conn)
    _blank_file(conn, 1, "881234_Bericht.pdf")
    p, by_id = _chain(conn)
    # The filename step claims a project of its own, one edge further away.
    attributes.put(conn, by_id["name"]["step_key"], 1,
                   {"mpa_no": ["881234"], "project": ["aus dem Dateinamen"]})
    runner.run(conn, p, by_id["register"], [1])
    runner.run(conn, p, by_id["store"], [1])
    assert conn.execute("SELECT project FROM files WHERE id = 1").fetchone()[0] \
        == "Vorhaben B"
    conn.close()


def test_a_column_no_live_step_states_any_more_is_cleared(db):     # noqa: F811
    """The projection is a statement about what is known NOW. A value that no
    rule produces any more is exactly the kind of thing that gets filtered on
    and believed."""
    conn = db.connect()
    _blank_file(conn, 1, "881234_Bericht.pdf")
    p, by_id = _chain(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["store"], [1])
    assert conn.execute("SELECT doc_type FROM files WHERE id = 1").fetchone()[0] \
        == "Bericht"

    attributes.put(conn, by_id["name"]["step_key"], 1, {"mpa_no": ["881234"]})
    conn.commit()
    runner.run(conn, p, by_id["store"], [1])
    assert conn.execute("SELECT doc_type FROM files WHERE id = 1").fetchone()[0] \
        is None
    conn.close()


def test_silence_is_not_a_statement(db):     # noqa: F811
    """A file NO step has spoken about keeps its columns. Otherwise activating
    a pipeline whose rule list is still empty would wipe the facets of a whole
    corpus that the importer labelled years ago."""
    conn = db.connect()
    _doc(conn, doc_id=1, name="881234_Bericht.pdf")      # seeded WITH a doc_type
    p, by_id = _chain(conn)
    runner.run(conn, p, by_id["store"], [1])
    assert conn.execute("SELECT doc_type FROM files WHERE id = 1").fetchone()[0] \
        == "Bericht"
    conn.close()


def test_the_projection_is_pending_only_while_it_differs(db):     # noqa: F811
    """Derived like every other step's work.

    Every pipeline projects since 2026-08-26 — into its own step-keyed rows in
    `file_field_values`. `active` no longer decides WHETHER, only whether the
    legacy columns on `files` are this pipeline's to keep, and those are one
    per corpus."""
    conn = db.connect()
    _blank_file(conn, 1, "881234_Bericht.pdf")
    p, by_id = _chain(conn)
    runner.run(conn, p, by_id["name"], [1])

    assert work.next_items(conn, p, by_id["store"], 10, active=True) == [1]
    assert work.next_items(conn, p, by_id["store"], 10) == [1]

    runner.run(conn, p, by_id["store"], [1])
    assert work.next_items(conn, p, by_id["store"], 10, active=True) == []
    assert work.next_items(conn, p, by_id["store"], 10) == []
    conn.close()


def test_a_folder_is_not_a_document(db):     # noqa: F811
    """`files` holds folders too. Without the scope they would be worked and
    recorded forever, for a name that means nothing."""
    conn = db.connect()
    _blank_file(conn, 1, "881234_Bericht.pdf")
    conn.execute(
        "INSERT INTO files (id, project_id, parent_id, name, path_in_project,"
        " content_type) VALUES (9, 1, NULL, 'anhang', 'anhang',"
        " 'inode/directory')")
    conn.commit()
    p, by_id = _chain(conn)
    assert 9 not in work.next_items(conn, p, by_id["name"], 10)
    conn.close()


def test_every_projected_field_names_a_column_that_exists(db):     # noqa: F811
    """The registry's columns are written into `files` by name. A field naming
    a column that is not there fails at the first projection, on data."""
    conn = db.connect()
    present = {r[1] for r in conn.execute("PRAGMA table_info(files)")}
    assert set(fields.columns().values()) <= present
    conn.close()


def test_the_project_takes_the_title_its_file_turned_out_to_have(db):     # noqa: F811
    """A bulk-imported PDF becomes a project named after the file, because at
    import time the name is all anybody has read. Once a rule has read a title
    out of it, the project carries that instead."""
    conn = db.connect()
    _blank_file(conn, 1, "881234_Bericht_Reibschweissen_1998.pdf")
    conn.execute("UPDATE projects SET name = ? WHERE id = 1",
                 ("881234_Bericht_Reibschweissen_1998.pdf",))
    conn.commit()
    p, by_id = _chain(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["store"], [1])
    assert conn.execute("SELECT name FROM projects WHERE id = 1").fetchone()[0] \
        == "Reibschweissen"
    conn.close()


def test_a_project_somebody_has_named_keeps_its_name(db):     # noqa: F811
    """A derivation may fill a blank; it may not overwrite a decision."""
    conn = db.connect()
    _blank_file(conn, 1, "881234_Bericht_Reibschweissen_1998.pdf")
    conn.execute("UPDATE projects SET name = ? WHERE id = 1", ("Kunde Müller",))
    conn.commit()
    p, by_id = _chain(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["store"], [1])
    assert conn.execute("SELECT name FROM projects WHERE id = 1").fetchone()[0] \
        == "Kunde Müller"
    conn.close()
