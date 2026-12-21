"""Example graphs and corpus seeding — for the package's own tests, and for a
host checking its wiring.

A host that has just implemented the ports wants to know whether the engine
actually works against its database before building an editor on top. Creating
one of these graphs, running `compute_keys` over it, seeding a document and
letting the derivation name the first open items is that check — and it needs
no models: only fingerprints and scopes are involved, never a call out.

Shipped rather than kept in the test folder because both suites need it: the
engine's own, and the host's, which tests what it puts ON TOP of the derivation
and would otherwise keep a second copy of the same seven inserts.
"""
from __future__ import annotations

import json

from mpa_corpus import graph


#: The type the stand-in plugin below contributes — a picture cut out of a
#: page. The engine has no picture type of its own since the detection became
#: the PDF plugin's (2026-08-24), so a test that wants one asks for this.
FIGURE = "pdf/figure"

#: The other type it contributes — a layout block, the level BELOW the passage.
#: Same reason as `FIGURE`: the engine declares no block type since the three
#: `layout.*` kinds became the PDF plugin's (2026-08-25), so a test that needs
#: one asks for this.
BLOCK = "pdf/block"

#: What the stand-in contributes, in the shape a real manifest has. It is not
#: the real PDF plugin: it declares the same node kinds and the same types and
#: runs nothing, which is all the derivation needs — fingerprints and scopes,
#: never a call out.
#:
#: It exists because the demo graph stopped being buildable out of the engine
#: alone. That is the point rather than an inconvenience: a graph over the
#: pages of a report is a graph over a plugin's work now, and a fixture that
#: could still build one without a plugin would be testing an arrangement the
#: platform no longer has.
PDF_MANIFEST = {
    "id": "pdf", "contract": "1.0", "version": "test",
    "presentation": {
        "content_types": [
            {"id": "figure", "parent": "mpa/page",
             "name": {"de": "Abbildung", "en-US": "Figure"},
             "locator": {"page_no": "int", "x0": "float", "y0": "float",
                         "x1": "float", "y1": "float"},
             "label": {"de": "S. {page_no}", "en-US": "p. {page_no}"},
             "visual": "drawn"},
        # A layout block: a rectangle on a page carrying a run of text, in
        # reading order. Not indexable and not citable — it is the level BELOW
        # the passage, what the document graph connects and an evidence unit
        # resolves to, and offering one as a search hit would answer with half
        # a sentence. It was `page_blocks` until 2026-08-25.
        {"id": "block", "parent": "mpa/page",
         "name": {"de": "Block", "en-US": "Block"},
         "locator": {"page_no": "int", "x0": "float", "y0": "float",
                     "x1": "float", "y1": "float", "kind": "string"},
         "label": {"de": "S. {page_no}", "en-US": "p. {page_no}"},
         "indexable": False, "citable": False},
        ],
        # Into PAGES, which is what a report is divided into — not into
        # figures. A figure hangs off a page and several sets of them stand
        # side by side; a subdivision is the one thing a file is cut into.
        "file_types": [{"content_type": "application/pdf",
                        "extensions": [".pdf"], "subdivides": "mpa/page"}],
    },
    "analysis": {"nodes": [
        {"kind": "extract", "input_type": "mpa/file", "output_type": "mpa/page",
         "group": "ingest", "outputs": ["out", "empty", "error"],
         "reads_source": True, "text": True},
        {"kind": "transcribe", "input_type": "mpa/page", "group": "model",
         "outputs": ["out", "error"], "reads_source": True, "text": True,
         "model_param": "model",
         # What the step is CALLED, per locale. The real plugin says this for
         # every node it contributes and the stand-in says it here, because a
         # contributed kind has no entry in the editor's own catalogue and
         # would otherwise be drawn as its raw id.
         "name": {"de": "Seite transkribieren", "en-US": "Transcribe page"},
         "description": {"de": "Ein Modell liest die Seite als Bild.",
                         "en-US": "A model reads the page as an image."},
         "params": {"model": {"type": "vision_model", "default": "vlm-test",
                              "affects_output": True},
                    "prompt": {"type": "prompt",
                               "default": "Lies die Seite als Markdown.",
                               "affects_output": True}}},
        {"kind": "gate", "input_type": "mpa/page", "group": "detect",
         "outputs": ["has_graphics", "text_only", "error"],
         "reads_source": True},
        {"kind": "figures", "input_type": "mpa/page", "output_type": "figure",
         "group": "detect", "outputs": ["out", "empty", "error"],
         "reads_source": True},
        # The pair the seed graph finds by DECLARATION rather than by name: a
        # router over the file with a `scan` port, and the step that turns what
        # leaves by it into a searchable copy. Both are here because the seed
        # draws the edge between them, and a stand-in missing one of them would
        # let a test pass on a graph the real plugin does not produce.
        {"kind": "route", "input_type": "mpa/file", "group": "flow",
         "outputs": ["text", "scan", "error"], "reads_source": True,
         "name": {"de": "Textebene oder Scan?", "en-US": "Text layer or scan?"}},
        # The block producers, and the gate that sends a page to one of them.
        # They were `layout.native`, `layout.paddle` and `layout.route` in the
        # engine until 2026-08-25 — the last three built-in kinds that opened a
        # PDF. Both producers also offer the page text they composed from the
        # blocks, which is what `W_TEXT` beside `W_BLOCKS` says.
        {"kind": "layout_route", "input_type": "mpa/page", "group": "flow",
         "outputs": ["native", "vlm", "error"], "reads_source": True,
         "params": {"min_chars": {"type": "int", "default": 32,
                                  "affects_output": True},
                    "max_garbled": {"type": "float", "default": 0.15,
                                    "affects_output": True}},
         "name": {"de": "Blockquelle", "en-US": "Block source"}},
        {"kind": "blocks", "input_type": "mpa/page", "output_type": "block",
         "group": "ingest", "outputs": ["out", "empty", "error"],
         "reads_source": True, "text": True,
         "params": {"heading_scale": {"type": "float", "default": 1.15,
                                      "affects_output": True},
                    "tables": {"type": "bool", "default": True,
                               "affects_output": True},
                    "max_blocks": {"type": "int", "default": 200,
                                   "affects_output": True}},
         "name": {"de": "Bloecke (Textlayer)", "en-US": "Blocks (text layer)"}},
        {"kind": "blocks_vlm", "input_type": "mpa/page", "output_type": "block",
         "group": "model", "outputs": ["out", "empty", "error"],
         "reads_source": True, "text": True, "model_param": "model",
         "params": {"model": {"type": "vision_model", "default": "paddleocr-vl",
                              "affects_output": True},
                    "engine": {"type": "string", "default": "full",
                               "affects_output": True},
                    "max_blocks": {"type": "int", "default": 200,
                                   "affects_output": True}},
         "name": {"de": "Bloecke (Scan-Weg)", "en-US": "Blocks (scan route)"}},
        {"kind": "searchable", "input_type": "mpa/file", "group": "ingest",
         "outputs": ["out", "skipped", "error"], "reads_source": True,
         "renditions": ["searchable"], "requires": "tesseract",
         "name": {"de": "Durchsuchbare Fassung (OCR)",
                  "en-US": "Searchable copy (OCR)"}},
    ]},
    # That this plugin answers when asked what it can do right now. Without it
    # the host never asks, so `pdf/tesseract` is never reported and the
    # `searchable` step above is never held back — which is the behaviour under
    # test in both directions.
    "readiness": True,
}


def enable_pdf_plugin():
    """Register the stand-in, unless something already claims `pdf`.

    Idempotent on purpose: a test that enables the real manifest first keeps
    it, and `demo_graph` below does not overwrite it."""
    from mpa_corpus import plugins

    if "pdf" in plugins.enabled():
        return
    plugins.enable(plugins.parse(PDF_MANIFEST))


def demo_graph() -> tuple[list[dict], list[dict]]:
    """A small but complete graph: text -> projection -> description, with a
    detection branch that does not depend on the text.

    Small enough to read in one go, complete enough to exercise what the graph
    rests on: a unit change (page -> document at the metadata step), a
    conditional port (`has_graphics`), and a step with two predecessors whose
    fingerprint therefore moves when either of them does.

    ENABLES the stand-in PDF plugin as a side effect, because two of its nodes
    are that plugin's and a graph naming a kind nobody registered does not
    validate. Undone by the `plugins.reset()` every suite already does."""
    enable_pdf_plugin()
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "transcribe", "kind": "pdf:transcribe",
         "params": {"model": "qwen3.6:35b-a3b"}, "pos_x": 100, "pos_y": 0},
        {"node_id": "project", "kind": "store.item",
         "params": {"embed": False},
         "pos_x": 200, "pos_y": 0},
        {"node_id": "gate", "kind": "pdf:gate", "params": {},
         "pos_x": 100, "pos_y": 100},
        {"node_id": "detect", "kind": "pdf:figures", "params": {},
         "pos_x": 200, "pos_y": 100},
        {"node_id": "describe", "kind": "vision.describe",
         "params": {"model": "qwen3.6:35b-a3b"}, "pos_x": 300, "pos_y": 100},
        {"node_id": "meta", "kind": "llm.extract",
         "params": {"model": "qwen3:32b"}, "pos_x": 300, "pos_y": 0},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "transcribe",
         "to_port": "in"},
        {"from_node": "transcribe", "from_port": "out", "to_node": "project",
         "to_port": "text"},
        {"from_node": "project", "from_port": "out", "to_node": "meta",
         "to_port": "in"},
        {"from_node": "source", "from_port": "out", "to_node": "gate",
         "to_port": "in"},
        {"from_node": "gate", "from_port": "has_graphics", "to_node": "detect",
         "to_port": "in"},
        {"from_node": "detect", "from_port": "out", "to_node": "describe",
         "to_port": "in"},
        {"from_node": "project", "from_port": "out", "to_node": "describe",
         "to_port": "in"},
    ]
    return nodes, edges


def advanced_graph() -> tuple[list[dict], list[dict]]:
    """The Advanced wiring in miniature: describe -> presort -> classify ->
    review -> crosscheck -> (conflict) human / (consistent) store -> embed."""
    nodes, edges = demo_graph()
    nodes += [
        {"node_id": "presort", "kind": "route.rule",
         "params": {"rules": [{"id": "zahlenkritisch", "field": "has_table",
                               "op": "==", "value": 1}]},
         "pos_x": 400, "pos_y": 100},
        {"node_id": "classify", "kind": "llm.classify",
         "params": {"model": "qwen3.6:35b-a3b",
                    "outcomes": [{"id": "einfach", "description": "klar"},
                                 {"id": "schwierig", "description": "unklar"}]},
         "pos_x": 500, "pos_y": 100},
        {"node_id": "review", "kind": "llm.review",
         "params": {"model": "qwen3.8-unsloth:27b-q8_0"},
         "pos_x": 600, "pos_y": 100},
        {"node_id": "crosscheck", "kind": "llm.crosscheck",
         "params": {"model": "phi4-reasoning-vision"},
         "pos_x": 700, "pos_y": 100},
        {"node_id": "human", "kind": "human.review", "params": {},
         "pos_x": 800, "pos_y": 200},
        # The text half only. What the merged step's vector half does is a
        # test of its own (`test_every_executor_runs`); a shared fixture that
        # embedded would put a model call under every test that runs a
        # projection.
        {"node_id": "figure_store", "kind": "store.item",
         "params": {"embed": False},
         "pos_x": 800, "pos_y": 100},
    ]
    edges += [
        {"from_node": "describe", "from_port": "out", "to_node": "presort",
         "to_port": "in"},
        {"from_node": "presort", "from_port": "other", "to_node": "classify",
         "to_port": "in"},
        {"from_node": "presort", "from_port": "zahlenkritisch",
         "to_node": "review", "to_port": "in"},
        {"from_node": "classify", "from_port": "einfach",
         "to_node": "figure_store", "to_port": "text"},
        {"from_node": "classify", "from_port": "schwierig",
         "to_node": "review", "to_port": "in"},
        {"from_node": "review", "from_port": "out", "to_node": "crosscheck",
         "to_port": "in"},
        {"from_node": "crosscheck", "from_port": "consistent",
         "to_node": "figure_store", "to_port": "text"},
        {"from_node": "crosscheck", "from_port": "conflict",
         "to_node": "human", "to_port": "in"},
        {"from_node": "human", "from_port": "accepted",
         "to_node": "figure_store", "to_port": "text"},
        {"from_node": "human", "from_port": "corrected",
         "to_node": "figure_store", "to_port": "text"},
    ]
    return nodes, edges


def create_pipeline(conn, name="Test", advanced=False):
    nodes, edges = advanced_graph() if advanced else demo_graph()
    p = graph.create(conn, name, nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def seed_document(conn, doc_id=1, pages=2, name="MPA_903_4711.pdf",
                  project_id=None, aspects=()):
    """One project holding one PDF — the shape a report has, seeded directly.

    `project_id` defaults to the document id, so a test that seeds documents 1
    and 2 gets projects 1 and 2 and can name either without a lookup.

    `aspects` is the project's BASE set and defaults to EMPTY — "asked, and chose
    nothing" — rather than to NULL, the way a project made through the API
    is always asked. A test that wants a gated step to run says which aspect
    it is running for.
    """
    import json

    from mpa_corpus import content

    project_id = doc_id if project_id is None else project_id
    conn.execute(
        "INSERT INTO projects (id, name, primary_file_id, created_at,"
        " updated_at, aspects) VALUES (?,?,?, '2026-08-21T00:00:00Z',"
        " '2026-08-21T00:00:00Z', ?)",
        (project_id, name, doc_id,
         json.dumps(sorted(aspects), ensure_ascii=False) if aspects else "[]"))
    conn.execute(
        "INSERT INTO files (id, project_id, parent_id, name, path_in_project,"
        " content_type, storage_plugin, storage_ref, filename, mpa_no,"
        " doc_type, parts, part_type) VALUES (?,?,NULL,?,?,"
        " 'application/pdf', 'builtin', ?,?, '903 4711', 'Bericht', ?,?)",
        (doc_id, project_id, name, name, name, name, pages, content.PAGE))
    page_ids = []
    for no in range(1, pages + 1):
        page_ids.append(seed_part(conn, doc_id * 100 + no, doc_id, ordinal=no - 1,
                                  locator={"page_no": no},
                                  text="Projizierter Text der Seite"))
    # This fixture writes the `files` row itself rather than going through
    # `tree`, which is what normally resolves the wanted set. Without this the
    # row exists and `file_aspects` is empty, so every gated step reads as "no
    # work here" — a fixture that quietly tests nothing.
    from mpa_corpus import aspects as aspect_gates
    aspect_gates.resolve_file(conn, doc_id)
    conn.commit()
    return page_ids


def seed_part(conn, item_id, file_id, ordinal, locator, text,
              type_id=None, step_key="fixture", file_version=1):
    """One part of a file with a chosen id — what `items.make` would write, at
    an address a test can name.

    `items.make` is the door and hands out rowids; a fixture that needs to know
    the id in advance writes the same row itself. The PROJECTION goes with it,
    because `items_fts` is external-content over `item_text`: a part whose text
    is set without an index entry cannot later be updated (the delete finds
    nothing, and SQLite reports "database disk image is malformed" from an
    unrelated statement much later). Writing one and not the other is a state
    the system never produces."""
    from mpa_corpus import content, projection

    type_id = type_id or content.PAGE
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, parent_id,"
        " ordinal, locator, step_key, created_at)"
        " VALUES (?,?,?,?,NULL,?,?,?, '2026-08-17T00:00:00Z')",
        (item_id, file_id, file_version, type_id, ordinal,
         json.dumps(locator, sort_keys=True), step_key))
    projection.put_item_text(conn, type_id, item_id, file_id, text,
                             ordinal=ordinal, locator=locator,
                             file_version=file_version)
    return item_id


def seed_page_text(conn, page_id, step_key, text="Transkribierter Text",
                   type_id=None, settled=True):
    """One step's reading of one part, as that step leaves it.

    BOTH rows, because a step that ran leaves both: the reading in
    `item_statements` and the `step_results` row that says it is done with this
    item. They used to be the same thing for the built-in transcription — its
    completion was a narrow lookup in the reading's own table — and they came
    apart when that step became a plugin's (2026-08-24): a contributed step has
    the GENERAL completion, which is the `step_results` row and nothing else. A
    fixture that wrote only the text left every downstream step waiting for a
    page that had, in every visible respect, been read.

    `settled=False` writes only the text, for a test that wants exactly that
    disagreement.
    """
    from mpa_corpus import content

    type_id = type_id or content.PAGE
    from mpa_corpus import statements
    statements.put(conn, type_id, page_id, step_key, statements.ROLE_READ,
                   text=text)
    if settled:
        conn.execute(
            "INSERT OR REPLACE INTO step_results (step_key, target_kind,"
            " target_id, outcome, created_at)"
            " VALUES (?,?,?, 'out', '2026-08-17T00:00:00Z')",
            (step_key, type_id, page_id))
    conn.commit()


def seed_figure(conn, fig_id, page_id, detect_key, caption="Bild 1", index=None):
    """One crop, as the PDF plugin's `figures` step writes it: an item of
    `pdf/figure` under its page, with the caption in the projection's `label`.

    The file comes out of the page rather than out of a parameter, so the
    signature is the one every test already calls: a crop knows which page it
    was cut from, and the page knows its file."""
    from mpa_corpus import projection

    row = conn.execute("SELECT file_id, locator FROM items WHERE id = ?",
                       (page_id,)).fetchone()
    file_id = int(row["file_id"]) if row else 1
    page_no = projection.decode_locator(row["locator"]).get("page_no") if row else 1
    ordinal = index if index is not None else fig_id
    # The address is the PAGE's number, not the crop's position on it: a crop
    # sits where the page sits, and the two are different facts.
    locator = {"page_no": int(page_no or 1),
               "x0": 0.0, "y0": 0.0, "x1": 10.0, "y1": 10.0}
    # No `blob_ref`: a crop is drawn from the report on demand and nothing
    # holds its bytes.
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, parent_id,"
        " ordinal, locator, step_key, meta_json, created_at)"
        " VALUES (?,?,1,?,?,?,?,?,?, '2026-08-17T00:00:00Z')",
        (fig_id, file_id, FIGURE, page_id, ordinal,
         json.dumps(locator, sort_keys=True), detect_key,
         json.dumps({"kind": "figure", "caption": caption}, sort_keys=True)))
    projection.put_item_text(conn, FIGURE, fig_id, file_id, "",
                             ordinal=ordinal, locator=locator, label=caption)
    conn.commit()


def seed_statement(conn, fig_id, step_key, role, text):
    from mpa_corpus import content
    table, id_col = content.derived(FIGURE).statements
    conn.execute(
        f"INSERT OR REPLACE INTO {table} (item_type, {id_col}, step_key, role,"
        " text, created_at) VALUES (?,?,?,?,?, '2026-08-17T00:00:00Z')",
        (FIGURE, fig_id, step_key, role, text))
    conn.commit()


def seed_extraction(conn, file_id, step_key, customer="Musterwerk GmbH",
                    material="1.4301"):
    """What a metadata step said about a file, and the row that settles it.

    Two rows in `doc_meta` and `doc_tags` until 2026-08-25 — one step's own
    tables, so a fixture written this way could only ever stand for
    `llm.extract`. Both halves are general now: the statement goes to
    `file_attributes` like every other attribute step's, and the arrival to
    `step_results` like every other C_GENERIC step's.
    """
    from mpa_corpus import attributes

    attributes.put(conn, step_key, file_id,
                   {"customer": [customer], "material": [material]})
    seed_outcome(conn, step_key, "document", file_id, "out")


def seed_outcome(conn, step_key, kind, target_id, outcome, detail=None):
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind, target_id,"
        " outcome, detail, created_at) VALUES (?,?,?,?,?,"
        " '2026-08-17T00:00:00Z')",
        (step_key, kind, target_id, outcome,
         json.dumps(detail) if detail else None))
    conn.commit()


def divide_into_pages(conn, file_id: int, texts: list[str],
                      step_key: str = "fixture",
                      file_version: int = 1) -> list[int]:
    """Give a file the pages a divider would have given it.

    Through `items.make`, deliberately: since the engine stopped opening PDFs
    (2026-08-24) there is exactly one way a file comes to be divided, and a
    fixture that wrote the rows directly would be testing against a state the
    system can no longer produce.

    Empty texts are skipped, the way a PDF divider skips a page with no text
    layer, so `page_no` is an address and not a count.
    """
    from mpa_corpus import content, items

    entries = [{"text": text, "ordinal": no, "locator": {"page_no": no}}
               for no, text in enumerate(texts, start=1) if text]
    made = items.make(conn, type_id=content.PAGE, file_id=file_id,
                      file_version=file_version, step_key=step_key,
                      entries=entries)
    conn.commit()
    return made
