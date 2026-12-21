"""Running a step whose code lives in another process.

Almost everything here is about what the host REFUSES to write. A plugin is
trusted enough to be in the deployment and not trusted enough to put whatever
it likes into the corpus, and every check below corresponds to a way a corpus
could be quietly corrupted by a well-meaning third party.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import content, plugins, projection, runner, runtime, tree
from mpa_corpus import nodes as node_types
from mpa_corpus.executors import remote

MANIFEST = {
    "id": "sheets",
    "contract": "1.0",
    "version": "2026-08-21.1",
    "presentation": {"content_types": [
        {"id": "sheet", "parent": "mpa/file",
         "locator": {"sheet": "string", "range": "string"}},
        {"id": "cell", "parent": "sheet", "locator": {"row": "int", "col": "int"}},
    ]},
    "analysis": {
        "nodes": [
            {"kind": "read", "input_type": "mpa/file", "output_type": "sheet",
             "outputs": ["out", "error"]},
            {"kind": "summarise", "input_type": "sheet",
             "outputs": ["out", "error"]},
            {"kind": "properties", "input_type": "mpa/file",
             "outputs": ["out", "error"], "attributes": True},
        ],
        "fields": [{"id": "author", "type": "string"},
                   {"id": "sheet_names", "type": "multi"}],
    },
}


class Transport:
    def __init__(self, response=None):
        self.response = response or {"results": []}
        self.requests: list[dict] = []
        self.down = False

    def manifest(self, plugin_id):
        return MANIFEST

    def invoke(self, plugin_id, path, payload, timeout=None, on_progress=None):
        if self.down:
            raise OSError("connection refused")
        self.requests.append({"plugin": plugin_id, "path": path,
                              "payload": payload, "timeout": timeout})
        return self.response

    def available(self, plugin_id):
        return not self.down


@pytest.fixture()
def wired(db):
    """The plugin enabled, a file in the corpus, and a transport to fake."""
    plugins.enable(plugins.parse(MANIFEST))
    transport = Transport()
    runtime.configure(runtime.Runtime(
        store=db, blobs=runtime.current().blobs, chat=runtime.current().chat,
        embed=runtime.current().embed, settings=runtime.current().settings,
        plugin_transport=transport))
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "messreihen.xlsx",
                            "application/vnd.ms-excel", tree.BUILTIN_STORAGE,
                            "p1/messreihen.xlsx")
    conn.commit()
    yield conn, transport, file_id
    plugins.reset()
    content.reset()


def _node(kind: str) -> dict:
    return {"node_id": "n", "kind": kind, "params": {}, "step_key": "deadbeef"}


def _run(conn, kind, item_ids):
    node = _node(kind)
    return runner.run(conn, {"nodes": [node], "edges": []}, node, item_ids)


# --- what goes out ------------------------------------------------------------

def test_the_request_carries_addresses_and_never_bytes(wired):
    conn, transport, file_id = wired
    _run(conn, "sheets:read", [file_id])

    [call] = transport.requests
    assert call["plugin"] == "sheets" and call["path"] == "/run"
    payload = call["payload"]
    # The plugin is told the name IT chose, not the one the host prefixed.
    assert payload["kind"] == "read"
    assert payload["output_type"] == "sheets/sheet"
    [item] = payload["items"]
    assert item["id"] == file_id
    # Bytes are fetched through the host, with the plugin's own credential —
    # one door, one audit point, and the corpus never travels in a JSON body.
    # The URL pins the GENERATION too: bytes that have since been replaced
    # answer 409 rather than quietly being something else.
    assert item["content_url"] == f"/api/content/{file_id}?version=1"
    assert item["file_version"] == 1
    assert "bytes" not in item and "data" not in item


# --- what comes back ----------------------------------------------------------

def test_produced_items_are_stored_under_the_declared_type(wired):
    conn, transport, file_id = wired
    transport.response = {"results": [{
        "item_id": file_id, "outcome": "out",
        "items": [
            {"ordinal": 0, "locator": {"sheet": "Messwerte"},
             "text": "Zugversuch 1..40", "meta": {"rows": 40}},
            {"ordinal": 1, "locator": {"sheet": "Kerbschlag"},
             "text": "Kerbschlag 1..12"},
        ]}]}

    out = _run(conn, "sheets:read", [file_id])

    assert out == {file_id: "out"}
    rows = [dict(r) for r in conn.execute(
        "SELECT type, ordinal, locator, step_key, meta_json FROM items"
        " ORDER BY ordinal")]
    assert [r["type"] for r in rows] == ["sheets/sheet", "sheets/sheet"]
    assert json.loads(rows[0]["locator"]) == {"sheet": "Messwerte"}
    assert json.loads(rows[0]["meta_json"]) == {"rows": 40}
    # Step-keyed: two detection steps with different parameters must not tread
    # on each other's items.
    assert rows[0]["step_key"] == "deadbeef"
    # And the text is projected, addressable, and in the whole-file text.
    parts = projection.parts_of(conn, file_id, "sheets/sheet")
    assert [p["text"] for p in parts] == ["Zugversuch 1..40", "Kerbschlag 1..12"]
    assert projection.file_text(conn, file_id) == \
        "Zugversuch 1..40\n\nKerbschlag 1..12"


def test_an_undeclared_outcome_is_refused(wired):
    """Items would leave through a branch the graph does not draw, and vanish."""
    conn, transport, file_id = wired
    transport.response = {"results": [{"item_id": file_id, "outcome": "sideways"}]}

    _run(conn, "sheets:read", [file_id])

    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
    failure = conn.execute(
        "SELECT outcome, detail FROM step_results WHERE target_id = ?",
        (file_id,)).fetchone()
    assert failure["outcome"] in ("attempt", "error")
    assert "not a declared port" in failure["detail"]


def test_a_locator_the_content_type_did_not_declare_is_refused(wired):
    """The host never PARSES a locator — that belongs to the viewer that
    declared the shape. This is the check that keeps the viewer from being
    handed an address it cannot read."""
    conn, transport, file_id = wired
    transport.response = {"results": [{
        "item_id": file_id, "outcome": "out",
        "items": [{"locator": {"sheet": "M", "cell": "A1"}, "text": "x"}]}]}

    _run(conn, "sheets:read", [file_id])

    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
    detail = conn.execute("SELECT detail FROM step_results WHERE target_id = ?",
                          (file_id,)).fetchone()["detail"]
    assert "locator carries" in detail


def test_a_step_that_declares_no_output_type_may_not_make_items(wired):
    conn, transport, file_id = wired
    conn.execute("INSERT INTO items (id, file_id, type, ordinal)"
                 " VALUES (900, ?, 'sheets/sheet', 0)", (file_id,))
    conn.commit()
    transport.response = {"results": [{
        "item_id": 900, "outcome": "out",
        "items": [{"locator": {"row": 1, "col": 1}}]}]}

    _run(conn, "sheets:summarise", [900])

    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
    detail = conn.execute("SELECT detail FROM step_results WHERE target_id = 900"
                          ).fetchone()["detail"]
    assert "has to say what it makes" in detail


def test_silence_about_an_item_leaves_it_pending(wired):
    """Not a result. Inventing 'out' would settle an item nothing was done to."""
    conn, transport, file_id = wired
    transport.response = {"results": []}

    out = _run(conn, "sheets:read", [file_id])

    assert out == {}
    # Pending: the row is an `attempt`, which is the outcome that does not
    # settle an item, and it spends nothing of the item's budget.
    (row,) = conn.execute(
        "SELECT outcome, detail FROM step_results").fetchall()
    assert row["outcome"] == "attempt"
    assert json.loads(row["detail"])["attempts"] == 0


def test_silence_about_an_item_is_still_written_down(wired):
    """Pending is the honest state; pending with nothing said is not.

    A plugin that drops one item of every slice left it pending for ever with
    no message anywhere and — keeping the id it had — at the head of the next
    slice, since `work.next_items` reads "has stumbled" off this very row.
    Noted rather than charged: the host cannot tell a bad item from a plugin
    having a bad minute, which is the same judgement the guard makes about a
    model."""
    conn, transport, file_id = wired
    transport.response = {"results": []}

    _run(conn, "sheets:read", [file_id])

    (row,) = conn.execute("SELECT detail FROM step_results").fetchall()
    assert "no result for this item" in json.loads(row["detail"])["error"]


def test_an_unreachable_plugin_is_not_the_items_fault(wired):
    """Charging the items an attempt would eventually mark perfectly good pages
    as permanently failed because a service was restarting."""
    conn, transport, file_id = wired
    transport.down = True

    with pytest.raises(remote.PluginUnreachable, match="sheets"):
        _run(conn, "sheets:read", [file_id])

    assert conn.execute("SELECT COUNT(*) FROM step_results").fetchone()[0] == 0


def test_a_deployment_without_the_plugin_says_so_rather_than_guessing(wired, db):
    conn, _, file_id = wired
    runtime.configure(runtime.Runtime(
        store=db, blobs=runtime.current().blobs, chat=runtime.current().chat,
        embed=runtime.current().embed, plugin_transport=None))
    with pytest.raises(remote.PluginUnreachable, match="not reachable"):
        _run(conn, "sheets:read", [file_id])


def test_the_text_of_the_item_itself_is_projected_under_its_own_type(wired):
    conn, transport, file_id = wired
    conn.execute("INSERT INTO items (id, file_id, type, ordinal, locator)"
                 " VALUES (900, ?, 'sheets/sheet', 3, ?)",
                 (file_id, json.dumps({"sheet": "Messwerte"})))
    conn.commit()
    transport.response = {"results": [{
        "item_id": 900, "outcome": "out", "text": "40 Zugversuche, R_m 520 MPa",
        "ordinal": 3, "locator": {"sheet": "Messwerte"}}]}

    _run(conn, "sheets:summarise", [900])

    [part] = projection.parts_of(conn, file_id, "sheets/sheet")
    assert part["item_id"] == 900
    assert part["text"] == "40 Zugversuche, R_m 520 MPa"
    assert part["locator"] == {"sheet": "Messwerte"}


def test_the_node_kind_is_the_plugins_but_the_prefix_is_the_hosts(wired):
    assert remote.is_remote("sheets:read")
    assert not remote.is_remote("vision.describe")
    assert remote.plugin_of("sheets:read") == "sheets"
    assert remote.declared_kind("sheets:read") == "read"
    assert node_types.get("sheets:read").plugin == "sheets@2026-08-21.1"


# --- what a plugin may say ABOUT a file ---------------------------------------
#
# Before this, a plugin could produce parts, text and a rendition, and could say
# nothing about the file itself. For a PDF that was survivable: what is known
# about a report is read off its NAME, by `attr.regex` and `attr.lookup`, and
# the engine ships both. For a format whose facts are inside the file — a
# document's author, a workbook's sheet names, a revision — only the plugin can
# read them, and there was no way to hand them over.

def test_a_plugin_states_facts_about_a_file_under_its_own_namespace(wired):
    conn, transport, file_id = wired
    transport.response = {"results": [{
        "item_id": file_id, "outcome": "out",
        "attributes": {"author": "M. Muster",
                       "sheet_names": ["Messwerte", "Auswertung"]}}]}

    _run(conn, "sheets:properties", [file_id])

    rows = conn.execute(
        "SELECT key, value, ordinal FROM file_attributes WHERE file_id = ?"
        " ORDER BY key, ordinal", (file_id,)).fetchall()
    # The plugin said `author`; what is stored is `sheets/author`. The host
    # prefixes the namespace here for the reason it does everywhere else — so
    # two plugins cannot claim one fact, and no plugin can claim `doc_type`,
    # which is a column the search ladder filters on in SQL.
    assert [(r["key"], r["value"], r["ordinal"]) for r in rows] == [
        ("sheets/author", "M. Muster", 0),
        ("sheets/sheet_names", "Messwerte", 0),
        ("sheets/sheet_names", "Auswertung", 1),
    ]


def test_a_later_statement_replaces_the_earlier_one_rather_than_adding_to_it(wired):
    conn, transport, file_id = wired
    transport.response = {"results": [{
        "item_id": file_id, "outcome": "out",
        "attributes": {"author": "M. Muster", "sheet_names": ["Messwerte"]}}]}
    _run(conn, "sheets:properties", [file_id])

    # The file was re-read and the author is gone from its properties. A merge
    # could only ever ADD, so the old value would stand for ever — and it is a
    # value somebody then filters on and believes.
    transport.response = {"results": [{
        "item_id": file_id, "outcome": "out",
        "attributes": {"sheet_names": ["Messwerte", "Deckblatt"]}}]}
    _run(conn, "sheets:properties", [file_id])

    keys = [r["key"] for r in conn.execute(
        "SELECT key FROM file_attributes WHERE file_id = ?", (file_id,))]
    assert "sheets/author" not in keys
    assert keys.count("sheets/sheet_names") == 2


def test_a_fact_no_field_declares_is_refused(wired):
    """A fact nothing declared has no name in any language, no type an
    inspector can render, and nowhere to be shown. The item fails with the
    reason on the step result, the way every other refusal here does."""
    conn, transport, file_id = wired
    transport.response = {"results": [{
        "item_id": file_id, "outcome": "out",
        "attributes": {"customer": "Muster GmbH"}}]}

    _run(conn, "sheets:properties", [file_id])

    assert conn.execute("SELECT COUNT(*) FROM file_attributes").fetchone()[0] == 0
    detail = conn.execute("SELECT detail FROM step_results WHERE target_id = ?",
                          (file_id,)).fetchone()["detail"]
    assert "sheets/customer" in detail


def test_a_step_that_did_not_declare_it_may_not_state_facts(wired):
    """`read` produces sheets and says nothing about the file.

    Which step's word beats which is read off the node TYPE by
    `work.attribute_steps`, before anything has run — so a writer the graph
    cannot see writes rows that nothing reads and nothing ever clears."""
    conn, transport, file_id = wired
    transport.response = {"results": [{
        "item_id": file_id, "outcome": "out",
        "attributes": {"author": "M. Muster"}}]}

    _run(conn, "sheets:read", [file_id])

    assert conn.execute("SELECT COUNT(*) FROM file_attributes").fetchone()[0] == 0
    detail = conn.execute("SELECT detail FROM step_results WHERE target_id = ?",
                          (file_id,)).fetchone()["detail"]
    assert "does not declare" in detail


def test_a_plugin_may_not_reach_into_the_hosts_own_fields(wired):
    """`doc_type` and `mpa_no` are COLUMNS on `files` that the search ladder
    filters on in SQL, on two dialects. A plugin writing into one would be
    reaching into the search. (`year_guess` stood here until 2026-08-25; the
    year is a plain attribute now, and a plugin may state it like any other.)"""
    conn, transport, file_id = wired
    transport.response = {"results": [{
        "item_id": file_id, "outcome": "out",
        "attributes": {"mpa/doc_type": "Abschlussbericht"}}]}

    _run(conn, "sheets:properties", [file_id])

    assert conn.execute("SELECT COUNT(*) FROM file_attributes").fetchone()[0] == 0
    detail = conn.execute("SELECT detail FROM step_results WHERE target_id = ?",
                          (file_id,)).fetchone()["detail"]
    assert "bare name" in detail


def test_a_step_over_the_parts_of_a_file_may_not_state_facts_about_it():
    """Each part would call `attributes.put` for the same (file, step) and
    erase what the part before it said, leaving a seven-page report described
    by whatever page seven happened to know. Refused where it is a sentence
    about the manifest rather than at run time, where it is a mystery."""
    bad = json.loads(json.dumps(MANIFEST))
    bad["analysis"]["nodes"].append(
        {"kind": "per_sheet", "input_type": "sheet", "outputs": ["out"],
         "attributes": True})

    try:
        with pytest.raises(plugins.ManifestError,
                           match="each part overwrite the others"):
            plugins.enable(plugins.parse(bad))
    finally:
        plugins.reset()
        content.reset()


# --- where a read item sits ---------------------------------------------------
#
# Promise 2 of `items.make`: the ordinal is a position and the host assigns it.
# The projection took it from the plugin's result instead — a field the SDK
# offered, no plugin ever set, and whose default is 0. Every reading a plugin
# published therefore landed at position 0, and the pages nobody had read yet
# were the only ones still in order.
#
# Seen on the first Postgres deployment (2026-08-25): a 103-page report whose
# scanned half `pdf:transcribe` had read sat at ordinal 0 in `item_text`, in a
# corpus where that number is the order `rebuild_file_text` assembles a file
# in, the tie-break under every search order, and how a hit is judged to be at
# the START of a document.

def _sheet(conn, file_id, item_id, position, name):
    conn.execute("INSERT INTO items (id, file_id, type, ordinal, locator)"
                 " VALUES (?, ?, 'sheets/sheet', ?, ?)",
                 (item_id, file_id, position, json.dumps({"sheet": name})))


def test_a_reader_does_not_move_the_item_it_read(wired):
    conn, transport, file_id = wired
    for position, item_id in enumerate((900, 901, 902), start=0):
        _sheet(conn, file_id, item_id, position, f"Blatt {position}")
    conn.commit()
    transport.response = {"results": [
        {"item_id": 901, "outcome": "out", "text": "40 Zugversuche",
         "locator": {"sheet": "Blatt 1"}}]}

    _run(conn, "sheets:summarise", [901])

    ordinal = conn.execute(
        "SELECT ordinal FROM item_text WHERE item_type = 'sheets/sheet'"
        " AND item_id = 901").fetchone()["ordinal"]
    assert ordinal == 1, ("the reading was published at the plugin's idea of a"
                          " position rather than the item's own")


def test_the_order_of_a_file_survives_being_read(wired):
    """The consequence, in the form the corpus actually shows it: the parts of
    a file come back in the order they sit in, whether or not a plugin has
    read them."""
    conn, transport, file_id = wired
    # Ids that run the other way, so falling back to the id cannot pass for
    # order: the file's first sheet is 902 and its last is 900.
    for position, item_id in enumerate((902, 901, 900), start=0):
        _sheet(conn, file_id, item_id, position, f"Blatt {position}")
    conn.commit()
    transport.response = {"results": [
        {"item_id": item_id, "outcome": "out", "text": f"Inhalt {item_id}",
         "locator": {"sheet": f"Blatt {i}"}}
        for i, item_id in enumerate((902, 901, 900))]}

    _run(conn, "sheets:summarise", [902, 901, 900])

    parts = projection.parts_of(conn, file_id, "sheets/sheet")
    assert [p["item_id"] for p in parts] == [902, 901, 900]


def test_a_plugins_own_number_is_ignored_and_not_trusted(wired):
    """An old plugin built against the field that used to be here does not get
    to renumber the corpus with it."""
    conn, transport, file_id = wired
    _sheet(conn, file_id, 900, 2, "Messwerte")
    conn.commit()
    transport.response = {"results": [
        {"item_id": 900, "outcome": "out", "text": "40 Zugversuche",
         "ordinal": 99, "locator": {"sheet": "Messwerte"}}]}

    _run(conn, "sheets:summarise", [900])

    ordinal = conn.execute(
        "SELECT ordinal FROM item_text WHERE item_type = 'sheets/sheet'"
        " AND item_id = 900").fetchone()["ordinal"]
    assert ordinal == 2


def test_a_slice_goes_in_one_request_with_its_width(wired, monkeypatch):
    """A wide step used to send one request per item, and a plugin builds its
    `Step` per request: every page of a report fetched the whole report again,
    and sixteen pages at a time were sixteen copies of it in memory. Now the
    slice is one request, and the width the host would have run it at travels
    with it for the plugin to use."""
    conn, transport, file_id = wired
    second = tree.add_file(conn, tree.create_project(conn, "Vorhaben B"),
                           "zweite.xlsx", "application/vnd.ms-excel",
                           tree.BUILTIN_STORAGE, "p2/zweite.xlsx")
    conn.commit()
    monkeypatch.setattr(remote, "workers_for", lambda kind: 16)
    _run(conn, "sheets:read", [file_id, second])

    [call] = transport.requests
    assert call["payload"]["parallel"] == 16
    assert [i["id"] for i in call["payload"]["items"]] == [file_id, second]


def test_a_cut_slice_keeps_what_it_finished(wired):
    """The plugin delivered one item's result and then went quiet past the
    budget (`plugins.SliceCut`). The finished item is written; the other goes
    back unrun and uncharged, and the slice still fails so the step is held.
    Before, the whole slice was thrown away, and the one file that kept the
    plugin silent took the finished ones down with it on every pass."""
    conn, transport, file_id = wired
    second = tree.add_file(conn, tree.create_project(conn, "Vorhaben B"),
                           "riesig.xlsx", "application/vnd.ms-excel",
                           tree.BUILTIN_STORAGE, "p2/riesig.xlsx")
    conn.commit()
    finished = {"item_id": file_id, "outcome": "out",
                "items": [{"ordinal": 0, "locator": {"sheet": "Messwerte"},
                           "text": "Zugversuch 1..40"}]}

    def cut(plugin_id, path, payload, timeout=None, on_progress=None):
        transport.requests.append({"payload": payload})
        raise plugins.SliceCut("timed out", [finished])
    transport.invoke = cut

    with pytest.raises(remote.PluginUnreachable, match="timed out") as caught:
        _run(conn, "sheets:read", [file_id, second])

    assert caught.value.settled == 1
    # The host asked for each result as it is done.
    assert transport.requests[0]["payload"]["stream_results"] is True
    rows = {r["target_id"]: r["outcome"] for r in conn.execute(
        "SELECT target_id, outcome FROM step_results")}
    assert rows == {file_id: "out"}
    assert conn.execute("SELECT COUNT(*) FROM items WHERE type ="
                        " 'sheets/sheet'").fetchone()[0] == 1


# --- a file that ends the plugin's process -------------------------------------

def _files(conn, *names):
    project = tree.create_project(conn, "Vorhaben C")
    ids = [tree.add_file(conn, project, name, "application/vnd.ms-excel",
                         tree.BUILTIN_STORAGE, f"p3/{name}") for name in names]
    conn.commit()
    return ids


def _killed_by(transport, fatal):
    """A plugin whose process ends whenever it reaches an item in `fatal`,
    having finished the items before it."""
    def invoke(plugin_id, path, payload, timeout=None, on_progress=None):
        asked = [i["id"] for i in payload["items"]]
        transport.requests.append(asked)
        done = []
        for item_id in asked:
            if item_id in fatal:
                raise plugins.SliceCut("Connection reset by peer",
                                       done, died=True)
            done.append({"item_id": item_id, "outcome": "out"})
        return {"results": done}
    transport.invoke = invoke


def _rows(conn):
    return {r["target_id"]: (r["outcome"], json.loads(r["detail"] or "{}"))
            for r in conn.execute("SELECT target_id, outcome, detail"
                                  " FROM step_results")}


def test_a_file_that_kills_the_process_twice_alone_is_its_own_fault(wired):
    """2026-12-17: a file that ended the plugin's process came back in every
    slice, because a transport failure is never the items'. Now its
    unfinished neighbours and it become suspects, a suspect is asked about
    alone, and an item the process died under twice while alone is settled
    as an error that says so. Its neighbours lose nothing."""
    conn, transport, _ = wired
    good, fatal, other = _files(conn, "gut.xlsx", "toedlich.xlsx", "auch.xlsx")
    _killed_by(transport, {fatal})

    # In a crowd: nobody is charged, the unfinished become suspects.
    with pytest.raises(remote.PluginUnreachable) as caught:
        _run(conn, "sheets:read", [good, fatal, other])
    assert caught.value.settled == 1
    rows = _rows(conn)
    assert rows[good][0] == "out"
    assert rows[fatal][0] == rows[other][0] == "attempt"
    assert rows[fatal][1]["attempts"] == 0 and rows[fatal][1]["suspect"]
    assert rows[fatal][1]["deaths"] == 0

    # Alone, first death: counted, not yet believed.
    transport.requests.clear()
    with pytest.raises(remote.PluginUnreachable):
        _run(conn, "sheets:read", [fatal, other])
    assert transport.requests == [[fatal]]
    assert _rows(conn)[fatal][0] == "attempt"
    assert _rows(conn)[fatal][1]["deaths"] == 1

    # Alone, second death: the file's fault, and the error says what it was.
    with pytest.raises(remote.PluginUnreachable) as caught:
        _run(conn, "sheets:read", [fatal, other])
    assert caught.value.settled == 1
    outcome, detail = _rows(conn)[fatal]
    assert outcome == "error" and detail["deaths"] == runner.FATAL_DEATHS
    assert "process ended 2 times" in detail["error"]
    assert "Connection reset" in detail["error"]

    # The suspect beside it, asked about alone, is cleared by its answer.
    transport.requests.clear()
    assert _run(conn, "sheets:read", [other]) == {other: "out"}
    assert transport.requests == [[other]]
    assert _rows(conn)[other][0] == "out"


def test_a_restart_under_different_items_settles_none_of_them(wired):
    """A process that ends for its machine's reasons (memory another slice
    took, a rollout) ends under whatever is running: each item alone once,
    none of them twice, and nothing is settled."""
    conn, transport, _ = wired
    first, second = _files(conn, "eins.xlsx", "zwei.xlsx")
    for item in (first, second):
        _killed_by(transport, {item})
        with pytest.raises(remote.PluginUnreachable):
            _run(conn, "sheets:read", [item])
    rows = _rows(conn)
    assert {rows[i][0] for i in (first, second)} == {"attempt"}
    assert {rows[i][1]["deaths"] for i in (first, second)} == {1}


def test_silence_is_not_counted_as_a_death(wired):
    conn, transport, _ = wired
    [item] = _files(conn, "langsam.xlsx")

    def quiet(plugin_id, path, payload, timeout=None, on_progress=None):
        raise plugins.SliceCut("timed out", [])
    transport.invoke = quiet
    for _ in range(3):
        with pytest.raises(remote.PluginUnreachable):
            _run(conn, "sheets:read", [item])
    assert _rows(conn) == {}


# --- a slice that talks but does not move --------------------------------------

def _stalls_on(transport, busy, waiting=()):
    """A plugin that settles every item but `busy` and `waiting`, then stalls
    computing `busy` (`SliceCut.stalled`)."""
    def invoke(plugin_id, path, payload, timeout=None, on_progress=None):
        asked = [i["id"] for i in payload["items"]]
        transport.requests.append(asked)
        done = [{"item_id": i, "outcome": "out"} for i in asked
                if i not in busy and i not in waiting]
        raise plugins.SliceCut("the slice did not move for 3600 s", done,
                               stalled=True,
                               computing=[i for i in asked if i in busy])
    transport.invoke = invoke


def test_a_stall_is_laid_at_what_was_computing(wired):
    """2026-12-20: a document that computes for hours held its slice for as
    long, every time it came back. A stall is now laid at the items the
    plugin said it was computing — suspects in a crowd, a death alone, an
    error at the second — and never at an item that was only waiting."""
    conn, transport, _ = wired
    good, heavy, waiting = _files(conn, "gut.xlsx", "schwer.xlsx",
                                  "wartet.xlsx")
    _stalls_on(transport, {heavy}, waiting={waiting})

    with pytest.raises(remote.PluginUnreachable) as caught:
        _run(conn, "sheets:read", [good, heavy, waiting])
    assert caught.value.settled == 1
    rows = _rows(conn)
    assert rows[good][0] == "out"
    assert waiting not in rows                   # uncharged, unmarked
    assert rows[heavy][0] == "attempt" and rows[heavy][1]["suspect"]
    assert rows[heavy][1]["deaths"] == 0

    for deaths in (1, 2):
        transport.requests.clear()
        with pytest.raises(remote.PluginUnreachable):
            _run(conn, "sheets:read", [heavy])
        assert transport.requests == [[heavy]]
        assert _rows(conn)[heavy][1]["deaths"] == deaths
    outcome, detail = _rows(conn)[heavy]
    assert outcome == "error"
    assert "slice stalled 2 times" in detail["error"]


def test_a_stall_with_nothing_computing_charges_nobody(wired):
    conn, transport, _ = wired
    [item] = _files(conn, "wartet.xlsx")
    _stalls_on(transport, set(), waiting={item})
    for _ in range(3):
        with pytest.raises(remote.PluginUnreachable):
            _run(conn, "sheets:read", [item])
    assert _rows(conn) == {}
