"""The document graph (2026-08-18): linking, assembly, and the derivation of
the new pipeline steps.

What must hold:

  * The semantic step can only CONNECT blocks that exist — hallucinated ids,
    unknown relation kinds and unreadable answers are dropped or refused, never
    stored (`parse_link_answer`).
  * The assembly is deterministic and keeps the two truths apart: a unit's
    `text` is the verbatim member-block text, the semantic enrichment lives in
    `context` — mixed once, a retrieval hit could no longer show which words
    are the source.
  * Units continue across a page break only when BOTH pages flag it and the
    sentence is really unfinished.
  * Table rows become units only from a trustworthy grid; a ragged one stays a
    single table unit.
  * The scheduler derivation routes pages through the layout gate, waits at
    the assembly until EVERY page has its semantics marker, and keeps a
    document without units out of the evidence-embedding scope.
"""
from __future__ import annotations

import json


from mpa_corpus import content, testing
from mpa_corpus import graph as pipelines
from mpa_corpus.executors import docgraph
from mpa_corpus import work

pytestmark = []


# --- parse_link_answer --------------------------------------------------------

def test_link_answer_is_validated_against_the_block_list():
    answer = json.dumps({
        "headings": [{"block": 1, "level": 2}, {"block": 99, "level": 1}],
        "kinds": [{"block": 2, "kind": "formula"},
                  {"block": 2, "kind": "spaceship"}],
        "links": [{"from": 3, "to": 1, "kind": "caption_of"},
                  {"from": 3, "to": 3, "kind": "caption_of"},
                  {"from": 99, "to": 1, "kind": "refers_to"},
                  {"from": 1, "to": 2, "kind": "explains"}],
        "units": [{"blocks": [1, 2, 2, 77], "label": "Zugversuch"}],
        "continues_next": True,
    })
    parsed = docgraph.parse_link_answer(answer, {1, 2, 3})
    assert parsed["headings"] == [{"block": 1, "level": 2}]
    assert parsed["kinds"] == [{"block": 2, "kind": "formula"}]
    # Self-link and unknown ids dropped; unknown kind mapped, not invented.
    assert parsed["links"] == [{"from": 3, "to": 1, "kind": "caption_of"},
                               {"from": 1, "to": 2, "kind": "same_context"}]
    assert parsed["units"] == [{"blocks": [1, 2], "label": "Zugversuch"}]
    assert parsed["continues_next"] is True
    assert parsed["continues_prev"] is False


def test_link_answer_tolerates_fences_and_refuses_garbage():
    fenced = "```json\n{\"links\": [], \"units\": []}\n```"
    assert docgraph.parse_link_answer(fenced, {1}) is not None
    prosa = "Ich sehe hier eine Seite mit drei Absätzen."
    assert docgraph.parse_link_answer(prosa, {1}) is None


# --- assemble_document --------------------------------------------------------

def _block(bid, kind, text, page=1, detail=None):
    return {"id": bid, "kind": kind, "text": text,
            "bbox": (0, bid * 10, 100, bid * 10 + 9), "detail": detail}


def test_assembly_builds_sections_units_and_keeps_text_verbatim():
    parts = [{
        "part": 400,
        "blocks": [
            _block(1, "heading", "3 Ergebnisse", detail={"level": 1}),
            _block(2, "text", "Die Härte wurde nach Vickers gemessen."),
            _block(3, "caption", "Bild 7: Härteverlauf"),
            _block(4, "figure", ""),
        ],
        "semantics": {
            "headings": [{"block": 1, "level": 1}],
            "kinds": [],
            "links": [{"from": 3, "to": 4, "kind": "caption_of"},
                      {"from": 2, "to": 4, "kind": "interprets"}],
            "units": [{"blocks": [2], "label": "Härtemessung"}],
            "continues_prev": False, "continues_next": False,
        },
    }]
    result = docgraph.assemble_document(parts, min_unit_chars=10)
    assert len(result["sections"]) == 1
    assert result["sections"][0]["title"] == "3 Ergebnisse"
    units = [u for u in result["units"] if u["kind"] == "unit"]
    assert len(units) == 1
    # Verbatim source text — nothing added, nothing paraphrased.
    assert units[0]["text"] == "Die Härte wurde nach Vickers gemessen."
    # The enrichment lives NEXT TO the text, not in it: section path + the
    # linked caption of the figure this passage interprets.
    assert "Abschnitt: 3 Ergebnisse" in units[0]["context"]
    assert "Bild 7" not in units[0]["text"]
    # WHICH part it begins on, as the item id it was handed — not a page
    # number the assembly counted for itself.
    assert units[0]["part_from"] == 400
    assert units[0]["blocks"] == [2]
    sections = [u for u in result["units"] if u["kind"] == "section"]
    assert len(sections) == 1
    assert sections[0]["title"] == "3 Ergebnisse"


def test_units_stitch_across_a_part_boundary_only_when_flagged_and_unfinished():
    parts = [
        {"part": 11,
         "blocks": [_block(1, "text", "Der Riss verläuft entlang der")],
         "semantics": {"headings": [], "kinds": [], "links": [],
                       "units": [{"blocks": [1], "label": None}],
                       "continues_prev": False, "continues_next": True}},
        {"part": 12,
         "blocks": [_block(2, "text", "Schmelzlinie bis in den Grundwerkstoff "
                                      "und endet vor der Wurzel.")],
         "semantics": {"headings": [], "kinds": [], "links": [],
                       "units": [{"blocks": [2], "label": None}],
                       "continues_prev": True, "continues_next": False}},
    ]
    result = docgraph.assemble_document(parts, min_unit_chars=10)
    units = [u for u in result["units"] if u["kind"] == "unit"]
    assert len(units) == 1
    assert units[0]["blocks"] == [1, 2]
    assert units[0]["part_from"] == 11 and units[0]["part_to"] == 12

    # A finished sentence does NOT stitch, whatever the flags claim.
    parts[0]["blocks"][0]["text"] = "Der Riss endet an der Schmelzlinie."
    result = docgraph.assemble_document(parts, min_unit_chars=10)
    assert len([u for u in result["units"] if u["kind"] == "unit"]) == 2


def test_table_rows_only_from_a_trustworthy_grid():
    good = _block(1, "table", "Probe | HV10", detail={"cells": [
        ["Probe", "HV10"], ["A1", "245"], ["A2", "251"]]})
    ragged = _block(2, "table", "kaputt", detail={"cells": [
        ["a", "b", "c"], ["nur", "zwei"]]})
    parts = [{"part": 1, "blocks": [good, ragged], "semantics": None}]
    result = docgraph.assemble_document(parts, min_unit_chars=10)
    rows = [u for u in result["units"] if u["kind"] == "table_row"]
    assert [u["text"] for u in rows] == ["Probe: A1 | HV10: 245",
                                        "Probe: A2 | HV10: 251"]
    assert all(u["blocks"] == [1] for u in rows)


def test_relabelled_formula_becomes_an_equation_unit():
    parts = [{
        "part": 2,
        "blocks": [_block(1, "text", "sigma = F / A")],
        "semantics": {"headings": [], "kinds": [{"block": 1, "kind": "formula"}],
                      "links": [], "units": [], "continues_prev": False,
                      "continues_next": False},
    }]
    result = docgraph.assemble_document(parts)
    eq = [u for u in result["units"] if u["kind"] == "equation"]
    assert len(eq) == 1 and eq[0]["text"] == "sigma = F / A"


def test_parts_without_semantics_fall_back_to_contiguous_units():
    parts = [{
        "part": 1,
        "blocks": [
            _block(1, "heading", "1 Einleitung", detail={"level": 1}),
            _block(2, "text", "Erster Absatz der Einleitung mit etwas Text."),
            _block(3, "text", "Zweiter Absatz, gleicher Abschnitt und Kontext."),
            _block(4, "heading", "2 Versuch", detail={"level": 1}),
            _block(5, "text", "Der Versuchsaufbau besteht aus einer Zugprobe."),
        ],
        "semantics": None,
    }]
    result = docgraph.assemble_document(parts, min_unit_chars=10)
    units = [u for u in result["units"] if u["kind"] == "unit"]
    # One run per section — the heading closes the previous run.
    assert len(units) == 2
    assert units[0]["blocks"] == [2, 3]
    assert units[1]["blocks"] == [5]
    assert len(result["sections"]) == 2


# --- layout helpers -----------------------------------------------------------
# Three tests stood here — the text health heuristics, the parser response
# mapping and the table-cell reader. They test `executors/layout.py`, which is
# the PDF plugin's since 2026-08-25, and they moved with it unchanged:
# `python/pdf-plugin/tests/test_layout_helpers.py`. Unchanged on purpose — the
# point of a port is that the answers do not move, and a rewritten test cannot
# bear witness to that.

def test_paddle_engine_is_part_of_the_fingerprint():
    nodes, edges = _docgraph_graph()
    before = pipelines.compute_keys(nodes, edges)
    paddle = next(n for n in nodes if n["node_id"] == "lay_paddle")
    paddle["params"]["engine"] = "tesseract_regions"
    after = pipelines.compute_keys(nodes, edges)
    assert after["lay_paddle"] != before["lay_paddle"]
    assert after["compose"] != before["compose"]
    assert after["lay_native"] == before["lay_native"]


# --- derivation of the new steps ---------------------------------------------

def _docgraph_graph():
    """The block/graph half of Advanced 2 in miniature: route -> two block
    producers -> compose -> link -> assemble -> embed.evidence.

    The three producers are the PDF plugin's since 2026-08-25; the stand-in
    manifest (`testing.PDF_MANIFEST`) contributes them, which is the point —
    everything below this line is the ENGINE's half of the document graph, and
    it has to work over blocks whose maker it cannot name."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "route", "kind": "pdf:layout_route", "params": {},
         "pos_x": 100, "pos_y": 0},
        {"node_id": "lay_native", "kind": "pdf:blocks", "params": {},
         "pos_x": 200, "pos_y": 0},
        {"node_id": "lay_paddle", "kind": "pdf:blocks_vlm",
         "params": {"model": "paddleocr-vl"}, "pos_x": 200, "pos_y": 100},
        {"node_id": "compose", "kind": "text.compose", "params": {},
         "pos_x": 300, "pos_y": 0},
        {"node_id": "project", "kind": "store.item", "params": {},
         "pos_x": 400, "pos_y": 0},
        {"node_id": "link", "kind": "docgraph.link",
         "params": {"model": "qwen3.8-unsloth:27b-q8_0"},
         "pos_x": 400, "pos_y": 100},
        {"node_id": "assemble", "kind": "docgraph.assemble", "params": {},
         "pos_x": 500, "pos_y": 100},
        {"node_id": "embed_evidence", "kind": "embed.evidence",
         "params": {"model": "nemotron-3-embed:8b"},
         "pos_x": 600, "pos_y": 100},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "route",
         "to_port": "in"},
        {"from_node": "route", "from_port": "native", "to_node": "lay_native",
         "to_port": "in"},
        {"from_node": "route", "from_port": "vlm", "to_node": "lay_paddle",
         "to_port": "in"},
        {"from_node": "lay_native", "from_port": "out", "to_node": "compose",
         "to_port": "in"},
        {"from_node": "lay_paddle", "from_port": "out", "to_node": "compose",
         "to_port": "in"},
        {"from_node": "compose", "from_port": "out", "to_node": "project",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": "link",
         "to_port": "in"},
        {"from_node": "link", "from_port": "out", "to_node": "assemble",
         "to_port": "in"},
        {"from_node": "assemble", "from_port": "out",
         "to_node": "embed_evidence", "to_port": "in"},
    ]
    return nodes, edges


def _pipeline(conn):
    nodes, edges = _docgraph_graph()
    p = pipelines.create(conn, "Docgraph", nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def _doc(conn, doc_id=1, pages=2):
    conn.execute(
        "INSERT INTO projects (id, name, primary_file_id, created_at,"
        " updated_at) VALUES (?, 'MPA_903_4711.pdf', ?,"
        " '2026-08-21T00:00:00Z', '2026-08-21T00:00:00Z')", (doc_id, doc_id))
    conn.execute(
        "INSERT INTO files (id, project_id, name, path_in_project,"
        " content_type, storage_plugin, storage_ref, filename, mpa_no,"
        " doc_type, parts) VALUES (?, ?, 'MPA_903_4711.pdf',"
        " 'MPA_903_4711.pdf', 'application/pdf', 'builtin',"
        " 'MPA_903_4711.pdf', 'MPA_903_4711.pdf', '903 4711', 'Bericht',"
        " ?)", (doc_id, doc_id, pages))
    page_ids = []
    for no in range(1, pages + 1):
        page_ids.append(testing.seed_part(
            conn, doc_id * 100 + no, doc_id, ordinal=no - 1,
            locator={"page_no": no}, text="Seitentext"))
    conn.commit()
    return page_ids


def _settled(conn, key, page_id, outcome="out"):
    """One step's result for one page — a routing decision, or simply that the
    step is done with it. The general completion, which is what a contributed
    step has: the three block producers report here and not in a table of
    their own, so a branch downstream of them sees an arrival only once this
    row exists."""
    return _route(conn, key, page_id, outcome)


def _route(conn, key, page_id, outcome):
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind, target_id,"
        " outcome, created_at) VALUES (?, ?, ?, ?, '2026-08-18T00:00:00Z')",
        (key, content.PAGE, page_id, outcome))
    conn.commit()


def _page_text(conn, page_id, step_key, text="Blocktext"):
    conn.execute(
        "INSERT OR REPLACE INTO item_statements (item_type, item_id,"
        " step_key, role, text, created_at)"
        " VALUES (?,?,?,'read',?, '2026-08-18T00:00:00Z')",
        (content.PAGE, page_id, step_key, text))
    conn.commit()


def _semantics(conn, page_id, step_key):
    """What the link step said about a page. `page_semantics` until
    2026-08-25; a statement with a role since, in the one table every other
    thing a step says about an item already went to."""
    from mpa_corpus import statements

    statements.put(conn, content.PAGE, page_id, step_key, "structure",
                   detail={"blocks": 0})
    conn.commit()


def _pending(conn, pipeline, node):
    return work.pending_count(conn, pipeline, node)


def test_layout_gate_routes_pages_to_exactly_one_producer(db):  # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline(conn)
    a, b = _doc(conn)
    # Nothing routed yet: neither producer has arrivals.
    assert _pending(conn, p, nodes["lay_native"]) == 0
    assert _pending(conn, p, nodes["lay_paddle"]) == 0
    _route(conn, nodes["route"]["step_key"], a, "native")
    _route(conn, nodes["route"]["step_key"], b, "vlm")
    assert _pending(conn, p, nodes["lay_native"]) == 1
    assert _pending(conn, p, nodes["lay_paddle"]) == 1
    # The producer finishing its page settles it. A contributed step reports
    # through the general completion (`step_results`) — it has no narrow table
    # of its own, which is exactly what it cost the three built-in kinds that
    # used to stand here.
    _route(conn, nodes["lay_native"]["step_key"], a, "out")
    assert _pending(conn, p, nodes["lay_native"]) == 0
    conn.close()


def test_compose_sees_the_union_of_both_branches(db):  # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline(conn)
    a, b = _doc(conn)
    _route(conn, nodes["route"]["step_key"], a, "native")
    _route(conn, nodes["route"]["step_key"], b, "vlm")
    assert _pending(conn, p, nodes["compose"]) == 0
    _page_text(conn, a, nodes["lay_native"]["step_key"], "nativer Text")
    _settled(conn, nodes["lay_native"]["step_key"], a)
    _page_text(conn, b, nodes["lay_paddle"]["step_key"], "paddle Text")
    _settled(conn, nodes["lay_paddle"]["step_key"], b)
    assert _pending(conn, p, nodes["compose"]) == 2


def test_text_pick_prefers_the_nearest_branch_that_has_something(db):  # noqa: F811
    """Nearest first, and an empty answer falls through.

    It used to pick by ROW EXISTENCE — the nearest branch that had a row won
    even with an empty text, on the argument that a blank page is a result.
    Since the readings and the descriptions are one table (2026-08-24) there is
    one rule for both, and it has to be the descriptions' one: a rejected human
    decision stores a verdict and no text, and the description under it must
    still show. Routed branches cover disjoint pages, so the two rules differ
    only here — where two branches read the same page and the nearer one came
    back empty — and there the text is the better answer.
    """
    from mpa_corpus import statements

    conn = db.connect()
    p, nodes = _pipeline(conn)
    a, b = _doc(conn)
    _page_text(conn, a, nodes["lay_native"]["step_key"], "nativer Text")
    _page_text(conn, b, nodes["lay_native"]["step_key"], "")
    _page_text(conn, b, nodes["lay_paddle"]["step_key"], "paddle Text")
    steps = work.statement_steps(p, "compose")
    joins, picked, params = statements.pick_sql(content.PAGE, steps, alias="u")
    rows = {r["id"]: r["picked"] for r in conn.execute(
        f"SELECT u.id AS id, {picked} AS picked FROM items u{joins}"
        f" WHERE u.id IN (?,?)", (*params, a, b))}
    assert rows[a] == "nativer Text"
    assert rows[b] == "paddle Text"
    conn.close()


def test_assembly_waits_for_every_page_of_the_report(db):  # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline(conn)
    a, b = _doc(conn)
    _semantics(conn, a, nodes["link"]["step_key"])
    # One page linked, one still open: the document has NOT arrived — an
    # assembly over half a report would store a half document graph as final.
    assert _pending(conn, p, nodes["assemble"]) == 0
    _semantics(conn, b, nodes["link"]["step_key"])
    assert _pending(conn, p, nodes["assemble"]) == 1
    conn.close()


def test_evidence_embedding_skips_documents_without_units(db):  # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline(conn)
    a, b = _doc(conn)
    _semantics(conn, a, nodes["link"]["step_key"])
    _semantics(conn, b, nodes["link"]["step_key"])
    conn.execute(
        "INSERT INTO doc_graphs (file_id, step_key, sections, units, links,"
        " created_at) VALUES (1, ?, 0, 0, 0, '2026-08-18T00:00:00Z')",
        (nodes["assemble"]["step_key"],))
    conn.commit()
    # Arrived, but nothing to embed: out of scope, not eternally pending.
    assert _pending(conn, p, nodes["embed_evidence"]) == 0
    # A unit is an ITEM (2026-08-25), so what makes a document pending here is
    # a row in `items` of the assembly's type and step — not a row in a table
    # of its own.
    conn.execute(
        "INSERT INTO items (file_id, file_version, type, ordinal, step_key,"
        " created_at) VALUES (1, 1, ?, 0, ?, '2026-08-18T00:00:00Z')",
        (content.EVIDENCE, nodes["assemble"]["step_key"]))
    conn.commit()
    assert _pending(conn, p, nodes["embed_evidence"]) == 1
    # The marker settles it.
    conn.execute(
        "INSERT INTO doc_evidence_vectors (file_id, step_key, created_at)"
        " VALUES (1, ?, '2026-08-18T00:00:00Z')",
        (nodes["embed_evidence"]["step_key"],))
    conn.commit()
    assert _pending(conn, p, nodes["embed_evidence"]) == 0
    conn.close()


def test_layout_params_fingerprint_but_batching_does_not(db):  # noqa: F811
    nodes, edges = _docgraph_graph()
    before = pipelines.compute_keys(nodes, edges)
    lay = next(n for n in nodes if n["node_id"] == "lay_native")
    lay["params"]["batch_size"] = 512
    assert pipelines.compute_keys(nodes, edges) == before
    lay["params"]["heading_scale"] = 1.4
    after = pipelines.compute_keys(nodes, edges)
    assert after["lay_native"] != before["lay_native"]
    # The change ripples through compose/link/assemble — their input moved.
    assert after["assemble"] != before["assemble"]
    # The figure-free source stays untouched.
    assert after["source"] == before["source"]


def test_evidence_embed_text_keeps_source_and_context_separate():
    from mpa_corpus import embed as embeddings
    row = {"text": "Die Probe versagte bei 412 MPa.",
           "context": "Abschnitt: 4 Ergebnisse > Zugversuch"}
    with_ctx = embeddings.evidence_embed_text(row, include_context=True)
    without = embeddings.evidence_embed_text(row, include_context=False)
    assert without == "Die Probe versagte bei 412 MPa."
    assert with_ctx.startswith("Die Probe versagte bei 412 MPa.")
    assert "Abschnitt: 4 Ergebnisse" in with_ctx
