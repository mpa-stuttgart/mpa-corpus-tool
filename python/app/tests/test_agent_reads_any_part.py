"""Reading a passage the model just cited, whatever kind of thing it is.

The retrieval side was generalised at stage 7: `passage_types()` asks the
registry, so a sheet of a spreadsheet and a page of a report are both found and
both come back with an address. The one tool that reads a passage back was not.
It joined `pages`, which meant the assistant could produce a citation it could
not follow up — the model quotes a hit, asks to read around it, and gets
"Seite nicht gefunden" for every kind of part the host does not make itself.

So `read_page` reads `item_text`, the projection every part type writes into.
Two ways of meaning "page N", in order: the locator, because that is the
address the type declared, and the position, because a person counting units
counts from one.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, projection, tree
from backend.services.agentgraph import sources
from backend.services.agentgraph.tools import tool_page


SHEET = "sheet/tab"


@pytest.fixture(autouse=True)
def _a_plugin_type():
    """A part type a plugin contributed: named units, no page numbers at all."""
    content.register(content.ContentType(
        id=SHEET, parent=content.FILE, locator={"sheet": "str"},
        name={"de": "Tabellenblatt"}, label={"de": "Blatt {sheet}"},
        indexable=True))
    try:
        yield
    finally:
        content.reset()


def _file(conn, name, media):
    project_id = tree.create_project(conn, "Vorhaben A")
    return tree.add_file(conn, project_id, name, media,
                         tree.BUILTIN_STORAGE, f"p/{name}")


def _part(conn, file_id, type_id, item_id, ordinal, locator, text):
    projection.put_item_text(conn, type_id, item_id, file_id, text,
                             ordinal=ordinal, locator=locator, file_version=1)
    conn.commit()


def test_a_part_no_host_made_can_be_read_back(db):
    """The gap this closes: the search offers a sheet, the model asks for it,
    and until now the answer was that there is no such page."""
    conn = db.connect()
    file_id = _file(conn, "messreihe.xlsx",
                    "application/vnd.openxmlformats-officedocument"
                    ".spreadsheetml.sheet")
    _part(conn, file_id, SHEET, 1, 0, {"sheet": "Kosten"}, "Summe 12,40 EUR")
    _part(conn, file_id, SHEET, 2, 1, {"sheet": "Messwerte"},
          "Zugfestigkeit 480 MPa")

    reg = sources.new()
    text, count, rows = tool_page(
        conn, reg, {"file": "messreihe.xlsx", "page": 2}, "de")
    conn.close()

    assert count == 1
    assert "Zugfestigkeit 480 MPa" in text
    # Named the way its own type names it, not as a page number the file has
    # no notion of.
    assert "Blatt Messwerte" in text
    info = sources.items(reg)[0]
    assert (info["item_type"], info["item_id"]) == (SHEET, 2)
    assert info["locator"] == {"sheet": "Messwerte"}
    # And the citation reads the way its type says, not as a page number.
    assert info["place"] == "Blatt Messwerte"
    assert rows[0]["item_type"] == SHEET


def test_a_report_page_is_still_read_by_its_page_number(db):
    conn = db.connect()
    file_id = _file(conn, "1998-0421.pdf", "application/pdf")
    _part(conn, file_id, content.PAGE, 11, 0, {"page_no": 1}, "Deckblatt")
    _part(conn, file_id, content.PAGE, 12, 1, {"page_no": 2}, "Zugversuch")

    reg = sources.new()
    text, count, _ = tool_page(
        conn, reg, {"file": "1998-0421.pdf", "page": 2}, "de")
    conn.close()

    assert count == 1 and "Zugversuch" in text
    info = sources.items(reg)[0]
    assert (info["item_type"], info["item_id"]) == (content.PAGE, 12)
    assert (info["place"], info["locator"]) == ("S. 2", {"page_no": 2})


def test_the_locator_wins_over_the_position(db):
    """A file whose parts do not start at one — an extract, a split report. The
    person means the page that is PRINTED there, and the locator is the only
    thing that knows it."""
    conn = db.connect()
    file_id = _file(conn, "anhang.pdf", "application/pdf")
    _part(conn, file_id, content.PAGE, 21, 0, {"page_no": 7}, "Siebte Seite")
    _part(conn, file_id, content.PAGE, 22, 1, {"page_no": 8}, "Achte Seite")

    reg = sources.new()
    text, count, _ = tool_page(conn, reg, {"file": "anhang.pdf", "page": 7}, "de")
    conn.close()

    assert count == 1 and "Siebte Seite" in text
    assert sources.items(reg)[0]["item_id"] == 21


def test_a_page_beyond_the_file_is_not_found(db):
    conn = db.connect()
    file_id = _file(conn, "kurz.pdf", "application/pdf")
    _part(conn, file_id, content.PAGE, 31, 0, {"page_no": 1}, "Nur eine Seite")

    reg = sources.new()
    text, count, rows = tool_page(conn, reg, {"file": "kurz.pdf", "page": 4}, "de")
    conn.close()

    assert (count, rows) == (0, [])
    assert "nicht gefunden" in text.lower()


def test_a_partly_read_file_counts_its_own_parts(db):
    """A scan read one page at a time (a demand for page 3) has one part with
    text and sixteen parts. "von N" is the file's count, not how many have
    been read — the agent quoted "S. 3 von 1" (2026-10-06)."""
    conn = db.connect()
    file_id = _file(conn, "scan.pdf", "application/pdf")
    conn.execute("UPDATE files SET parts = 16 WHERE id = ?", (file_id,))
    _part(conn, file_id, content.PAGE, 41, 2, {"page_no": 3}, "Titelblatt")

    text, count, _ = tool_page(conn, sources.new(),
                               {"file": "scan.pdf", "page": 3}, "de")
    conn.close()

    assert count == 1 and "Titelblatt" in text
    assert "S. 3 von 16" in text


def test_a_position_is_the_parts_own_not_its_place_among_the_read(db):
    """Parts without a page number are meant by position. Where the second
    has no text yet, the third row with text is the FOURTH part — asking for
    the third must not hand it over."""
    conn = db.connect()
    file_id = _file(conn, "messreihe.xlsx",
                    "application/vnd.openxmlformats-officedocument"
                    ".spreadsheetml.sheet")
    _part(conn, file_id, SHEET, 1, 0, {"sheet": "Kosten"}, "Summe 12,40 EUR")
    _part(conn, file_id, SHEET, 3, 2, {"sheet": "Proben"}, "Probe 7")
    _part(conn, file_id, SHEET, 4, 3, {"sheet": "Messwerte"}, "480 MPa")

    reg = sources.new()
    text, count, _ = tool_page(conn, reg, {"file": "messreihe.xlsx", "page": 3}, "de")
    missing, none, _ = tool_page(conn, sources.new(),
                                 {"file": "messreihe.xlsx", "page": 2}, "de")
    conn.close()

    assert count == 1 and "Probe 7" in text
    assert sources.items(reg)[0]["item_id"] == 3
    assert none == 0 and "nicht gefunden" in missing.lower()


# --- and the same gap on the picture side -------------------------------------

PHOTO = "cam/photo"


@pytest.fixture()
def _a_picture_type():
    """A picture type a plugin contributed: the file IS the picture, so it sits
    on no page and has no rectangle."""
    from mpa_corpus import nodes as node_types

    content.register(content.ContentType(
        id=PHOTO, parent=content.FILE, locator={},
        name={"de": "Aufnahme"}, visual=content.VISUAL_FILE))
    nt = node_types.NodeType(
        kind="cam:extract", group="ingest", input_type=content.FILE,
        output_type=PHOTO, completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt
    try:
        yield
    finally:
        node_types.NODE_TYPES.pop("cam:extract", None)
        content.reset()


def _picture_graph(conn):
    from mpa_corpus import graph as pipelines

    nodes = [{"node_id": "src", "kind": "source.documents", "params": {}},
             {"node_id": "make", "kind": "cam:extract", "params": {}}]
    edges = [{"from_node": "src", "from_port": "out",
              "to_node": "make", "to_port": "in"}]
    p = pipelines.create(conn, "Bilder", nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def test_a_report_whose_pictures_come_from_a_plugin_has_some(db, _a_picture_type):
    """The browse behind "show me the graphics from report X" asked `figures`
    and nothing else. A corpus whose pictures come from a plugin answered with
    none — while the same pictures were described, embedded and findable as
    passages."""
    from mpa_corpus import graph as pipelines
    from backend.data import configs
    from backend.services.agentgraph.tools import tool_find_figures

    conn = db.connect()
    p, by_id = _picture_graph(conn)
    file_id = _file(conn, "bruch.png", "image/png")
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, ordinal, locator,"
        " step_key, meta_json, created_at) VALUES"
        " (1,?,1,?,0,'{}',?,'{\"caption\": \"Bruchfläche\"}','2026-08-24T00:00:00Z')",
        (file_id, PHOTO, by_id["make"]["step_key"]))
    conn.commit()

    config = configs._as_config(pipelines.get_pipeline(conn, p["id"]))
    assert [s["item_type"] for s in config["picture_sources"]] == [PHOTO]

    reg = sources.new()
    text, count, rows = tool_find_figures(
        conn, reg, {"file": "bruch.png"}, None, "de", config)
    conn.close()

    assert count == 1, text
    assert "Bruchfläche" in text
    # No page and no rectangle are invented for a picture that IS its file.
    assert "S.None" not in text
    assert rows[0]["item_type"] == PHOTO
    assert "bbox" not in rows[0]
    info = sources.items(reg)[0]
    assert (info["item_type"], info["item_id"]) == (PHOTO, 1)
    assert info["place"] is None
    # And it is a full address: the generation is what tells a citation into
    # this report from one into the report as it was.
    assert (info["file_id"], info["file_version"]) == (file_id, 1)
    # The clickable row carries the address the citation does: the browser
    # opens a row with a type through `openItem`, and a row without the item
    # opened the report at no place in particular.
    assert _row_address(rows[0]) == _row_address(info)


def test_a_browse_that_stops_says_how_many_there_are(db, _a_picture_type,
                                                     monkeypatch):
    """The browse lists at most FIGURE_BROWSE_LIMIT pictures, and a stop
    nobody mentions reads as the whole: a leaflet with 29 pictures was
    reported as having 12 (2026-10-06)."""
    from mpa_corpus import graph as pipelines
    from backend.data import configs
    from backend.services.agentgraph import tools as T

    monkeypatch.setattr(T, "FIGURE_BROWSE_LIMIT", 2)
    conn = db.connect()
    p, by_id = _picture_graph(conn)
    file_id = _file(conn, "serie.png", "image/png")
    for n in range(1, 4):
        conn.execute(
            "INSERT INTO items (id, file_id, file_version, type, ordinal,"
            " locator, step_key, meta_json, created_at) VALUES"
            " (?,?,1,?,?,'{}',?,'{}','2026-08-24T00:00:00Z')",
            (n, file_id, PHOTO, n - 1, by_id["make"]["step_key"]))
    conn.commit()
    config = configs._as_config(pipelines.get_pipeline(conn, p["id"]))

    text, count, rows = T.tool_find_figures(
        conn, sources.new(), {"file": "serie.png"}, None, "de", config)
    monkeypatch.setattr(T, "FIGURE_BROWSE_LIMIT", 3)
    whole, all_count, _ = T.tool_find_figures(
        conn, sources.new(), {"file": "serie.png"}, None, "de", config)
    conn.close()

    assert count == 2 and len(rows) == 2
    assert "2 von 3" in text and "NICHT die Gesamtzahl" in text
    assert all_count == 3 and "von 3" not in whole, "a whole list says nothing"


def _row_address(d: dict) -> dict:
    return {k: d.get(k) for k in
            ("file_id", "file_version", "item_type", "item_id", "locator")}


def test_a_plugins_picture_is_found_by_a_word_and_not_only_browsed(db, _a_picture_type):
    """The half of the same tool that had not been generalised.

    Without a `file` there is no browse, only a search — and the search ran the
    three narrow arms of `mpa/figure` and nothing else. So a corpus whose
    pictures come from a plugin answered "keine Treffer" to a word that is in
    the description of one of them, while the browse of the same report showed
    it, `search` found it as a passage, and the vision steps had described it.
    """
    from mpa_corpus import graph as pipelines
    from backend.data import configs
    from backend.services.agentgraph.tools import tool_find_figures

    conn = db.connect()
    p, by_id = _picture_graph(conn)
    file_id = _file(conn, "bruch.png", "image/png")
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, ordinal, locator,"
        " step_key, meta_json, created_at) VALUES"
        " (1,?,1,?,0,'{}',?,'{\"caption\": \"Bruchfläche\"}','2026-08-24T00:00:00Z')",
        (file_id, PHOTO, by_id["make"]["step_key"]))
    # What a vision step said about it, projected into the passage index — the
    # one place a keyword arm can find a picture by what it SHOWS being said.
    projection.put_item_text(conn, PHOTO, 1, file_id,
                             "Wabenbruch mit ausgeprägter Einschnürung",
                             ordinal=0, locator={}, file_version=1)
    conn.commit()

    config = configs._as_config(pipelines.get_pipeline(conn, p["id"]))
    reg = sources.new()
    text, count, rows = tool_find_figures(
        conn, reg, {"query": "Wabenbruch"}, None, "de", config)
    conn.close()

    assert count == 1, text
    assert rows[0]["item_type"] == PHOTO and rows[0]["figure_id"] == 1
    assert _row_address(rows[0]) == _row_address(sources.items(reg)[0])
    assert (rows[0]["item_id"], rows[0]["file_id"]) == (1, file_id)
    # Labelled the way the browse labels it: one report goes by one name.
    assert "bruch.png" in text
