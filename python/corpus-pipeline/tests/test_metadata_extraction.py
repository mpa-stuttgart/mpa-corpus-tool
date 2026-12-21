"""`llm.extract` actually runs (2026-08-25).

Written after a column rename broke this executor and 1142 green tests said
nothing. Every test that mentioned `llm.extract` BUILT a graph with one in it —
model lists, active-metadata views, fingerprints — and not one of them ever
dispatched the step, so `SELECT ... pages ... FROM files` stayed in the source
after `files.pages` became `files.parts` and the first real run would have
raised on every document.

The gap is the interesting part, not the typo: a step whose only coverage is
"a graph containing it validates" is a step nobody runs until a corpus does.
This test dispatches it with the model stubbed, which is the cheap half of the
work — what the model says is not what breaks.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import graph as pipelines, runner, testing, work

#: What the model answers, in the keys the prompt asks for — which are the
#: FIELD IDS the step declared (2026-08-29). They were German words
#: (`kunde`, `pruefdatum`, `werkstoffgruppen`) that `save_meta` then mapped
#: onto ten ids, and the mapping was a table nobody could reach; the
#: declaration is asked under its own id and stored under it, so there is
#: nothing left to map. The German is where it belongs — in the `describe`
#: cell that tells the model what to look for.
ANSWER = {
    "customer": "Musterwerk GmbH",
    "test_date": "2024-06-01",
    "test_object": "Schweissnaht T-Stoss",
    "summary": "Zugversuche an einer geschweissten Probe.",
    "material": ["S355"],
    "material_group": ["Stahl"],
    "process": ["WIG"],
    "standard": ["DIN EN ISO 6892-1"],
}


def _pipeline(conn):
    """source -> divide -> transcribe -> project -> meta.

    The metadata step reads the PROJECTED text of the file's parts, so the
    chain above it is not decoration: without a projection there is no input
    and the executor answers "no text yet" without ever reaching a model.
    """
    nodes, edges = pipelines._seed_graph("vlm", "meta-model", "embed")
    return pipelines.create(conn, "Meta", nodes, edges)


def _seed_text(conn, pipeline, node, doc_id):
    """Put a reading under the step the metadata node actually reads.

    Not `item_text`: an analysis step must see the text ITS OWN predecessor
    produced, not whatever is currently projected, so `select_input_pages`
    joins `item_statements` on a specific step key. Which key that is comes
    off the topology (`work.statement_step`), which is also the thing under
    test — a fixture that wrote to a hard-coded step would pass while the walk
    was broken.
    """
    from mpa_corpus import content, statements, work

    step = work.statement_step(pipeline, node["node_id"])
    assert step, "the metadata node has no text producer upstream"
    for item_id, in conn.execute(
            "SELECT id FROM items WHERE file_id = ? AND type = ?"
            " ORDER BY ordinal", (doc_id, content.PAGE)):
        statements.put_reading(conn, content.PAGE, item_id, step,
                               "Zugversuch an einer geschweissten Probe. "
                               "Werkstoff S355, Verfahren WIG.")
    conn.commit()
    return step


def _seed_vocabulary(conn):
    """The archive's own words. Without them `_map_abbreviations` drops every
    group and process the model named, which is correct behaviour and makes
    the tag half of this test assert nothing — the vocabulary is a deployment's
    to fill, so a fixture has to fill it."""
    conn.executemany(
        "INSERT OR IGNORE INTO vocabulary (group_name, abbreviation, label)"
        " VALUES (?,?,?)",
        [("Werkstoffgruppe", "Stahl", "Stahl"),
         ("VerfahrenHauptgruppe", "WIG", "Wolfram-Inertgas-Schweissen")])
    conn.commit()


def _attributes_node(conn, pipeline, meta_node):
    """The single `store.attributes` of the seeded graph. One per pipeline —
    it is a singleton — with one edge per branch coming into it."""
    del conn, meta_node
    return next(n for n in pipeline["nodes"]
                if n["kind"] == "store.attributes")


def _stub_model(monkeypatch, payload=None):
    from mpa_corpus.executors import metadata

    class _Result:
        """The shape the host's chat port returns — `ok`, `text`, and the
        duration the executor records."""
        ok = True
        error = None
        duration_s = 0.5
        text = json.dumps(payload if payload is not None else ANSWER,
                          ensure_ascii=False)

    monkeypatch.setattr(metadata, "ollama_chat",
                        lambda *a, **kw: _Result())


def test_the_step_runs_over_a_real_file(db, monkeypatch):
    """The assertion the rename needed: dispatch it, do not just draw it."""
    from mpa_corpus import attributes

    conn = db.connect()
    _stub_model(monkeypatch)
    testing.seed_document(conn, doc_id=1, pages=2)
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    _seed_text(conn, p, node, 1)

    assert runner.run(conn, p, node, [1]) == {1: "out"}

    said = attributes.read(conn, 1, [node["step_key"]])
    assert said["customer"] == ["Musterwerk GmbH"]
    assert said["test_date"] == ["2024-06-01"]
    conn.close()


def test_parallel_metadata_keeps_database_access_on_the_caller(db, monkeypatch):
    import threading
    from mpa_corpus import attributes
    from mpa_corpus.executors import metadata

    conn = db.connect()
    caller = threading.get_ident()
    barrier = threading.Barrier(2)
    _stub_model(monkeypatch)
    original_chat = metadata.ollama_chat
    original_save = metadata.save_meta
    original_select = metadata.select_input_pages

    def chat(*args, **kwargs):
        assert threading.get_ident() != caller
        barrier.wait(timeout=5)
        return original_chat(*args, **kwargs)

    def save(*args, **kwargs):
        assert threading.get_ident() == caller
        return original_save(*args, **kwargs)

    def select(*args, **kwargs):
        assert threading.get_ident() == caller
        return original_select(*args, **kwargs)

    monkeypatch.setattr(metadata, "ollama_chat", chat)
    monkeypatch.setattr(metadata, "save_meta", save)
    monkeypatch.setattr(metadata, "select_input_pages", select)
    monkeypatch.setattr(runner, "workers_for", lambda kind: 2)
    for doc_id in (1, 2):
        testing.seed_document(conn, doc_id=doc_id, pages=2)
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    for doc_id in (1, 2):
        _seed_text(conn, p, node, doc_id)
    assert runner.run(conn, p, node, [1, 2]) == {1: "out", 2: "out"}
    for doc_id in (1, 2):
        assert attributes.read(conn, doc_id, [node["step_key"]])["customer"] == ["Musterwerk GmbH"]
    conn.close()


def test_what_settles_the_file_is_the_record_of_the_call(db, monkeypatch):
    """This step completed into `doc_meta` until 2026-08-25 — a table of its
    own, which meant its arrival was a row only it could write and the
    scheduler had to know the name of. It settles through `step_results` now,
    like `attr.regex` beside it and like every contributed step.

    Which is also the right home for the two things `doc_meta` held that were
    never facts about the FILE: which parts went in, and what the model
    actually answered. Nothing can filter on either — that is why neither
    became a field — and a `step_results` row is the record of one call.
    """
    conn = db.connect()
    _stub_model(monkeypatch)
    testing.seed_document(conn, doc_id=1, pages=2)
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    _seed_text(conn, p, node, 1)
    runner.run(conn, p, node, [1])

    row = conn.execute(
        "SELECT outcome, detail FROM step_results WHERE step_key = ?"
        " AND target_kind = 'document' AND target_id = 1",
        (node["step_key"],)).fetchone()
    assert row["outcome"] == "out"
    note = json.loads(row["detail"])
    # The places the excerpts came from, in the words of the type that owns
    # them — not page numbers this module made up.
    assert note["parts"]
    assert note["raw"]["customer"] == "Musterwerk GmbH"

    # And that row is what the derivation reads: nothing is pending any more.
    assert work.pending_count(conn, p, node) == 0
    conn.close()


def test_it_reads_the_file_in_ITS_OWN_units(db, monkeypatch):
    """The column that broke. `files.parts` is how many parts the subdivision
    made — a page count for a report, a sheet count for a spreadsheet — and the
    executor uses it to decide which parts to send. Naming the old column here
    is an OperationalError on the first document of a real corpus and on no
    test."""
    conn = db.connect()
    _stub_model(monkeypatch)
    testing.seed_document(conn, doc_id=1, pages=3)
    row = conn.execute("SELECT parts, part_type FROM files WHERE id = 1"
                       ).fetchone()
    assert (row["parts"], row["part_type"]) == (3, "mpa/page")

    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    _seed_text(conn, p, node, 1)
    assert runner.run(conn, p, node, [1]) == {1: "out"}
    conn.close()


def test_the_categories_land_under_this_step_and_no_other(db, monkeypatch):
    """`file_attributes` is step-keyed so several pipelines can disagree. What
    the executor writes is its OWN statement, complete: a category the model
    stopped naming has to be able to disappear.

    Asserted over `doc_tags` until 2026-08-25, a table of this one step's, so
    the same property held for a plugin's extraction and nothing checked it."""
    from mpa_corpus import attributes

    conn = db.connect()
    _stub_model(monkeypatch)
    _seed_vocabulary(conn)
    testing.seed_document(conn, doc_id=1, pages=1)
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    _seed_text(conn, p, node, 1)
    runner.run(conn, p, node, [1])

    said = attributes.read(conn, 1, [node["step_key"]])
    assert said["material_group"] == ["Stahl"]
    assert said["standard"] == ["DIN EN ISO 6892-1"]

    # Run again with the model naming nothing: the previous statement goes
    # rather than standing beside the new one.
    _stub_model(monkeypatch, {**ANSWER, "standard": [], "material": []})
    runner.run(conn, p, node, [1])
    assert "standard" not in attributes.read(conn, 1, [node["step_key"]])
    conn.close()


# --- the same facts as ATTRIBUTES (2026-08-25) --------------------------------

def test_the_extraction_states_its_facts_as_attributes(db, monkeypatch):
    """The half `llm.extract` was missing.

    It wrote `doc_meta` and `doc_tags` — two tables of its own, older than the
    field registry, that no other step could write and no general reader could
    see. So a contributed extraction step wrote rows nobody looked at, and the
    five facets these feed could take a value from exactly one node kind.

    Now the same facts go where every other derived fact goes, under the field
    ids `mpa_corpus.fields` declares. Both stores are written while the ~20
    readers still name the twins; a reader moved before its source exists
    reads short.
    """
    from mpa_corpus import attributes

    conn = db.connect()
    _stub_model(monkeypatch)
    _seed_vocabulary(conn)
    testing.seed_document(conn, doc_id=1, pages=1)
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    _seed_text(conn, p, node, 1)
    runner.run(conn, p, node, [1])

    said = attributes.read(conn, 1, [node["step_key"]])
    assert said["customer"] == ["Musterwerk GmbH"]
    assert said["test_date"] == ["2024-06-01"]
    assert said["material_group"] == ["Stahl"]
    assert said["standard"] == ["DIN EN ISO 6892-1"]
    # `process` and `topic` are two DECLARED fields (2026-08-29), each naming
    # the slice of the MDB's one process group it may answer from
    # (`fields.vocabulary_groups`). The split was a frozen set of 23
    # abbreviations in `db_sqlite.py`, handed to the engine so `save_meta`
    # could sort one answered list into two — one department's taxonomy, three
    # layers below anywhere it could be seen. The seed declares WIG a joining
    # process, so that is where it lands, and the model was told as much rather
    # than being sorted afterwards.
    assert said["process"] == ["WIG"]
    assert not said.get("topic")
    conn.close()


def test_a_fact_the_model_stopped_saying_disappears(db, monkeypatch):
    """`attributes.put` replaces this step's whole statement, so silence is a
    statement. Anything else and the last answer of a model that has since
    been re-prompted would stand for ever, and somebody would filter on it."""
    from mpa_corpus import attributes

    conn = db.connect()
    _stub_model(monkeypatch)
    _seed_vocabulary(conn)
    testing.seed_document(conn, doc_id=1, pages=1)
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    _seed_text(conn, p, node, 1)
    runner.run(conn, p, node, [1])
    assert attributes.read(conn, 1, [node["step_key"]])["customer"]

    _stub_model(monkeypatch, payload=dict(ANSWER, customer="", standard=[]))
    conn.execute("DELETE FROM step_results WHERE step_key = ?",
                 (node["step_key"],))
    conn.commit()
    runner.run(conn, p, node, [1])

    said = attributes.read(conn, 1, [node["step_key"]])
    assert "customer" not in said and "standard" not in said
    assert said["material_group"] == ["Stahl"]
    conn.close()


def test_the_projection_can_now_see_what_the_model_read(db, monkeypatch):
    """The point of the whole exercise, in one assertion: the extraction is in
    `work.attribute_steps`, so `store.attributes` projects its facts and the
    query compiler can filter on them. Before this, a model that read the
    report and a regex over its filename wrote into two stores that never met,
    so neither could beat the other."""
    from mpa_corpus import work

    conn = db.connect()
    _stub_model(monkeypatch)
    _seed_vocabulary(conn)
    testing.seed_document(conn, doc_id=1, pages=1)
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    _seed_text(conn, p, node, 1)
    runner.run(conn, p, node, [1])

    store = _attributes_node(conn, p, node)
    assert node["step_key"] in work.attribute_steps(p, store["node_id"])
    runner.run(conn, p, store, [1])
    rows = {r["field"]: r["value"] for r in conn.execute(
        "SELECT field, value FROM file_field_values WHERE file_id = 1")}
    assert rows["customer"] == "Musterwerk GmbH"
    assert rows["test_object"] == "Schweissnaht T-Stoss"
    conn.close()


def test_the_year_is_derived_and_not_computed_in_the_ladder(db, monkeypatch):
    """The year of the test date, as a plain fact (2026-08-25) DERIVED BY A
    STEP (2026-08-31).

    It used to be a COALESCE in the search ladder — the year of
    `doc_meta.test_date` over `files.year_guess` — which is a PRECEDENCE
    written in SQL, in seven places on two dialects. Stated as an attribute it
    is the topology that decides: `work.attribute_steps` puts the later step
    first, so a model that read the report beats a pattern over its name and
    nothing in the ladder has an opinion.

    Then it was a `from` cell on the field declaration, resolved inside THIS
    executor — which meant the one step that spends a model derived a year and
    a filename rule that read a perfectly good date derived nothing. It is a
    rule on `attr.derive` now, downstream of whoever states the date: the
    extraction says the date and only the date, and the derivation says the
    year.
    """
    from mpa_corpus import attributes

    conn = db.connect()
    _stub_model(monkeypatch)
    _seed_vocabulary(conn)
    testing.seed_document(conn, doc_id=1, pages=1)
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    _seed_text(conn, p, node, 1)
    runner.run(conn, p, node, [1])

    said = attributes.read(conn, 1, [node["step_key"]])
    assert said["test_date"] == ["2024-06-01"]
    assert "year" not in said, "the extraction states the date, not the year"

    derive = next(n for n in p["nodes"] if n["kind"] == "attr.derive")
    runner.run(conn, p, derive, [1])
    assert attributes.read(conn, 1, [derive["step_key"]])["year"] == ["2024"]

    # Projected like every other field without a column, by the projection —
    # which reaches the extraction THROUGH the derivation, because the walk
    # over the attribute steps is transitive.
    store = _attributes_node(conn, p, node)
    runner.run(conn, p, store, [1])
    projected = attributes.projected(conn, 1)
    assert projected["year"] == ["2024"]
    assert projected["test_date"] == ["2024-06-01"]
    conn.close()


def test_a_date_the_model_did_not_read_states_no_year(db, monkeypatch):
    """Silence about the date is silence about the year — not a zero and not
    the year the file happens to have been imported in. A step that invents a
    plausible value is worse than one that says nothing, because the invention
    is what somebody then filters on."""
    from mpa_corpus import attributes

    conn = db.connect()
    payload = dict(ANSWER)
    payload["test_date"] = None
    _stub_model(monkeypatch, payload)
    _seed_vocabulary(conn)
    testing.seed_document(conn, doc_id=1, pages=1)
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    _seed_text(conn, p, node, 1)
    runner.run(conn, p, node, [1])

    said = attributes.read(conn, 1, [node["step_key"]])
    assert "year" not in said and "test_date" not in said
    conn.close()


# --- A report whose text is not published yet ---------------------------------
#
# `work.pending` settles a report when its parts have settled, and a part
# settles at the step that transcribes it — while the text this step reads is
# published a step further along the branch. So this step IS offered reports it
# cannot read yet. It always said so ("no text yet"); what it said it to was a
# `RuntimeError`, which the slice guard counted and which the scheduler read as
# a failing step, walking it up the failure ladder to half an hour.
#
# On the deployed instance (2026-09-08) that meant six hours of retrying every
# thirty minutes against a text layer that was never coming, because the OCR
# step upstream was aborting on a thread race.

def test_a_report_with_no_text_yet_is_not_charged_an_attempt(db, monkeypatch):
    """No row at all: an attempt row would put the report at the back of the
    queue for a stumble it never had, and three of them would settle it as an
    error — a report given up on for arriving early."""
    conn = db.connect()
    _stub_model(monkeypatch)
    testing.seed_document(conn, doc_id=1, pages=2)
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    # Deliberately no `_seed_text`: nothing upstream has published anything.

    with pytest.raises(runner.NotReady):
        runner.run(conn, p, node, [1])

    rows = conn.execute(
        "SELECT outcome FROM step_results WHERE step_key = ?",
        (node["step_key"],)).fetchall()
    assert rows == []
    conn.close()


def test_a_slice_that_read_something_does_not_raise_for_the_rest(db,
                                                                 monkeypatch):
    """The wait is only the answer when there was nothing else to do. One
    report ready and one early is a slice that did its job."""
    conn = db.connect()
    _stub_model(monkeypatch)
    testing.seed_document(conn, doc_id=1, pages=1)
    testing.seed_document(conn, doc_id=2, pages=1, name="MPA_904_0002.pdf")
    p = _pipeline(conn)
    node = next(n for n in p["nodes"] if n["kind"] == "llm.extract")
    _seed_text(conn, p, node, 1)

    assert runner.run(conn, p, node, [1, 2]) == {1: "out"}

    # And the one that was early is untouched — still pending, not stumbling.
    rows = conn.execute(
        "SELECT target_id, outcome FROM step_results WHERE step_key = ?",
        (node["step_key"],)).fetchall()
    assert [(r["target_id"], r["outcome"]) for r in rows] == [(1, "out")]
    conn.close()


def test_the_scheduler_reads_that_as_a_wait():
    """The two halves meet here: what the executor raises is what the
    scheduler holds briefly and blames nobody for."""
    from mpa_corpus import scheduler

    exc = runner.NotReady("2 report(s) have no text published yet")
    assert scheduler._is_a_wait(exc)
    assert not scheduler._is_the_steps_fault(exc)
