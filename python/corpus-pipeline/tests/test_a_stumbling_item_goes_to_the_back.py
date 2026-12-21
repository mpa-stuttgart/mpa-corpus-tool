"""What the queue that is not a queue does with an item that keeps failing.

`work.next_items` handed the open items out newest first and nothing else, and
that innocent order was the other half of a livelock. `runner._SliceGuard`
charges an item an attempt only once something in the SAME slice has succeeded,
because before that a failure cannot be told from a model that is down — sound
on its own, and fatal in combination: the poison item had the highest id, so it
led every slice, so nothing had ever succeeded when it failed, so it was never
charged, so it never reached `max_attempts`, so it never settled as `error`,
so it kept the highest id in the pending set. For ever. And when the batch
began with three of them the slice raised, the step was held, and the hold ran
out onto the same three.

The fix is an ordering, not a new mechanism: a stumbler goes to the BACK. The
slice then opens on an item nobody has failed on, "nothing has succeeded yet"
means what it says, and the stumbler that comes up later in the same slice is
charged — climbs to `max_attempts`, settles, and is gone.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import content, graph as pipelines, runner, tree, work
from mpa_corpus import nodes as node_types

SHEET = "xlsx/sheet"


@pytest.fixture(autouse=True)
def _a_kind_of_part():
    content.register(content.ContentType(
        id=SHEET, parent=content.FILE,
        name={"de": "Tabellenblatt"}, locator={"sheet": "string"},
        label={"de": "Blatt {sheet}"}))
    divide = node_types.NodeType(
        kind="xlsx.sheets", group="ingest", input_type=content.FILE,
        output_type=SHEET, completion=node_types.C_GENERIC,
        writes=(node_types.Write(node_types.W_ITEMS, node_types.T_DERIVED),))
    read = node_types.NodeType(
        kind="xlsx.read", group="ingest", input_type=SHEET,
        completion=node_types.C_GENERIC,
        # Declared, or `effective_params` drops it: an undeclared key is a
        # renamed one that must not linger and keep changing a fingerprint.
        params={"max_attempts": node_types.Param(
            "int", 3, affects_output=False, minimum=1, maximum=10)},
        writes=(node_types.Write(node_types.W_TEXT, node_types.T_DERIVED),))
    check = node_types.NodeType(
        kind="xlsx.check", group="ingest", input_type=SHEET,
        completion=node_types.C_GENERIC,
        writes=(node_types.Write(node_types.W_STATEMENT, node_types.T_DERIVED),))
    for nt in (divide, read, check):
        node_types.NODE_TYPES[nt.kind] = nt
    try:
        yield
    finally:
        for k in ("xlsx.sheets", "xlsx.read", "xlsx.check"):
            node_types.NODE_TYPES.pop(k, None)
        content.reset()


def _graph(conn):
    nodes = [{"node_id": "src", "kind": "source.documents", "params": {}},
             {"node_id": "sheets", "kind": "xlsx.sheets", "params": {}},
             {"node_id": "read", "kind": "xlsx.read", "params": {}},
             # A second reader of the same parts, so a test can stumble on one
             # step and ask the other what it makes of that.
             {"node_id": "read2", "kind": "xlsx.check", "params": {}}]
    edges = [{"from_node": a, "from_port": "out", "to_node": b, "to_port": "in"}
             for a, b in (("src", "sheets"), ("sheets", "read"),
                          ("sheets", "read2"))]
    p = pipelines.create(conn, "Tabellen", nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def _sheets(conn, by_id, how_many):
    """`how_many` parts of one file, in ascending id — so the LAST one made is
    the one a plain `id DESC` would put at the head of every slice."""
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "messreihe.xlsx",
                            "application/vnd.ms-excel", tree.BUILTIN_STORAGE,
                            "p/messreihe.xlsx")
    key = by_id["sheets"]["step_key"]
    ids = []
    for n in range(how_many):
        cur = conn.execute(
            "INSERT INTO items (file_id, file_version, type, ordinal, locator,"
            " step_key, meta_json, created_at) VALUES (?,1,?,?,?,?,'{}',"
            " '2026-08-30T00:00:00Z')",
            (file_id, SHEET, n, '{"sheet": "B%d"}' % n, key))
        ids.append(int(cur.lastrowid))
    conn.executemany(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " created_at) VALUES (?,?,?,'out','2026-08-30T00:00:00Z')",
        [(key, SHEET, i) for i in ids])
    conn.commit()
    return ids


def _stumbled(conn, node, item_id, attempts=1, at="2026-08-30T10:00:00Z"):
    """An item the guard charged an attempt: a `step_results` row whose outcome
    is `attempt`. It is the only outcome that leaves an item pending — a result
    settles it, a final `error` settles it — so its presence IS the record that
    this item has already failed here."""
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " detail, created_at) VALUES (?,?,?,'attempt',?,?)",
        (node["step_key"], SHEET, item_id,
         '{"attempts": %d, "error": "boom"}' % attempts, at))
    conn.commit()


def test_a_stumbler_is_still_pending(db):
    """The premise the rest of the file rests on: charging an item an attempt
    does not settle it. It stays in the queue — which is right, and is what
    made the order matter."""
    conn = db.connect()
    p, by_id = _graph(conn)
    ids = _sheets(conn, by_id, 3)
    _stumbled(conn, by_id["read"], ids[-1])

    assert set(work.next_items(conn, p, by_id["read"], 10)) == set(ids)
    conn.close()


def test_the_untouched_items_come_first(db):
    """The regression. The stumbler has the highest id, so the order this
    replaces put it first in every slice for the rest of the instance's life."""
    conn = db.connect()
    p, by_id = _graph(conn)
    ids = _sheets(conn, by_id, 4)
    poison = ids[-1]
    _stumbled(conn, by_id["read"], poison)

    order = work.next_items(conn, p, by_id["read"], 10)

    assert order[-1] == poison, "a stumbler goes to the back"
    assert order[:-1] == sorted(ids[:-1], reverse=True), \
        "the untouched ones keep their order — newest first"
    conn.close()


def test_a_batch_that_cannot_hold_the_stumbler_leaves_it_out(db):
    """What actually unblocks the step: with a batch smaller than the backlog
    the poison item is not in the slice at all, so the model spends the whole
    slice on work it can do."""
    conn = db.connect()
    p, by_id = _graph(conn)
    ids = _sheets(conn, by_id, 5)
    _stumbled(conn, by_id["read"], ids[-1])

    assert ids[-1] not in work.next_items(conn, p, by_id["read"], 2)
    conn.close()


def test_the_stumbler_is_reached_once_the_fresh_work_runs_out(db):
    """Back, not out. It is still offered — as the last item of a slice that
    opened on healthy work, which is exactly the position in which the guard
    CHARGES it. That is how it gets to `max_attempts` and settles instead of
    circling for ever."""
    conn = db.connect()
    p, by_id = _graph(conn)
    ids = _sheets(conn, by_id, 3)
    poison = ids[0]
    _stumbled(conn, by_id["read"], poison)

    slice_ = work.next_items(conn, p, by_id["read"], 10)
    assert slice_[-1] == poison
    assert len(slice_) > 1, "it is not the first item the model is handed"
    conn.close()


def test_the_stumblers_take_turns(db):
    """Among themselves, the oldest attempt goes first. Otherwise the one that
    failed most recently would be retried while the others wait behind it —
    the same starvation one level in."""
    conn = db.connect()
    p, by_id = _graph(conn)
    ids = _sheets(conn, by_id, 3)
    # The one with the HIGHEST id stumbled longest ago, so a plain id order and
    # this one disagree and the test can tell them apart.
    _stumbled(conn, by_id["read"], ids[2], at="2026-08-30T09:00:00Z")
    _stumbled(conn, by_id["read"], ids[1], at="2026-08-30T11:00:00Z")
    _stumbled(conn, by_id["read"], ids[0], at="2026-08-30T10:00:00Z")

    assert work.next_items(conn, p, by_id["read"], 10) == [ids[2], ids[0], ids[1]]
    conn.close()


def test_an_item_that_settled_is_gone_whichever_way_it_settled(db):
    """The end of the story the ordering makes reachable: at `max_attempts` the
    guard writes a final `error`, and the item leaves the queue for good. The
    ordering must not resurrect it."""
    conn = db.connect()
    p, by_id = _graph(conn)
    ids = _sheets(conn, by_id, 3)
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " detail, created_at) VALUES (?,?,?,'error','{\"attempts\": 3}','x')",
        (by_id["read"]["step_key"], SHEET, ids[-1]))
    conn.commit()

    assert ids[-1] not in work.next_items(conn, p, by_id["read"], 10)
    conn.close()


def test_the_order_is_the_steps_own_business(db):
    """Keyed by step: another step's attempt row says nothing about this one.
    Two graphs read the same parts, and one of them being unable to is not a
    reason for the other to deprioritise anything."""
    conn = db.connect()
    p, by_id = _graph(conn)
    ids = _sheets(conn, by_id, 3)
    _stumbled(conn, by_id["read2"], ids[-1])   # the OTHER reader stumbled

    assert work.next_items(conn, p, by_id["read"], 10) == sorted(ids, reverse=True)
    conn.close()


# --- the item at the very head ------------------------------------------------
#
# The ordering alone does not reach the one item this file is named after. A
# stumbler sorts to the back by its `attempt` row, and the item that has never
# been charged has none — so the NEWEST poison item was still first in every
# slice, still failed before anything had succeeded, and was still never
# charged for exactly that reason. The loop closes because the guard now WRITES
# a row for a failure it does not charge (`runner._SliceGuard.note`).

def test_the_first_failure_is_enough_to_move_it(db):
    """One uncharged stumble — the guard writing down what it refuses to charge
    — is what gets the item out of the front of the queue."""
    conn = db.connect()
    p, by_id = _graph(conn)
    ids = _sheets(conn, by_id, 3)
    poison = ids[-1]                      # newest: the head of every slice
    assert work.next_items(conn, p, by_id["read"], 10)[0] == poison

    ctx = runner.Ctx(conn, p, by_id["read"])
    runner._SliceGuard(ctx, content.target_kind(SHEET)).failed(
        poison, RuntimeError("cannot read this sheet"))

    assert work.next_items(conn, p, by_id["read"], 10)[-1] == poison
    conn.close()


def test_the_uncharged_stumble_still_says_what_went_wrong(db):
    """The other half of the same row, and the one a person reads: an item that
    keeps stumbling used to carry a count and no sentence anywhere."""
    conn = db.connect()
    p, by_id = _graph(conn)
    ids = _sheets(conn, by_id, 2)

    ctx = runner.Ctx(conn, p, by_id["read"])
    runner._SliceGuard(ctx, content.target_kind(SHEET)).failed(
        ids[0], RuntimeError("cannot read this sheet"))

    row = conn.execute(
        "SELECT outcome, detail FROM step_results WHERE step_key = ?"
        " AND target_id = ?", (by_id["read"]["step_key"], ids[0])).fetchone()
    assert row["outcome"] == "attempt"
    assert "cannot read this sheet" in row["detail"]
    conn.close()


def test_a_poison_item_settles_once_real_work_goes_through(db):
    """The whole story, end to end.

    Five parts, batches of three, and the newest is the one that cannot be
    read. Slice one hands it to the model FIRST — it is fresh, so it is the
    newest — and the guard notes it without charging. That note is what puts it
    behind the four healthy ones. Slice two takes what is left of them and, the
    batch having room, reaches the stumbler LAST: two items have gone through
    by then, so the failure is charged with no doubt about whose it is, and at
    the ceiling it settles as `error` and leaves the queue for good.

    Every step of that was impossible before: it led slice one, slice two,
    slice three and every slice after, and was never charged in any of them."""
    conn = db.connect()
    p, by_id = _graph(conn)
    ids = _sheets(conn, by_id, 5)
    poison = ids[-1]                      # newest, so it starts at the head
    by_id["read"]["params"] = {"max_attempts": 1}
    ctx = runner.Ctx(conn, p, by_id["read"])

    seen = []
    for _ in range(4):
        batch = work.next_items(conn, p, by_id["read"], 3)
        if not batch:
            break
        seen.append(batch)
        guard = runner._SliceGuard(ctx, content.target_kind(SHEET))
        for item in batch:
            if item == poison:
                guard.failed(item, RuntimeError("boom"))
            else:
                guard.ok(item)
                ctx.record(content.target_kind(SHEET), item, "out", {})
                conn.commit()

    assert seen[0][0] == poison, "fresh, so the first slice does start on it"
    assert seen[1][-1] == poison, "…and the second reaches it last"
    assert work.next_items(conn, p, by_id["read"], 10) == []
    row = conn.execute(
        "SELECT outcome FROM step_results WHERE step_key = ? AND target_id = ?",
        (by_id["read"]["step_key"], poison)).fetchone()
    assert row["outcome"] == "error", "it settles, rather than staying pending"
    conn.close()


def test_alone_in_the_queue_it_stays_pending_and_says_so(db):
    """The residual, stated rather than papered over.

    When the poison item is the only work left, nothing can succeed in the same
    slice, so from inside the step "this item is bad" and "the model is down"
    are the same observation — and charging on that guess is how an outage
    marks a corpus of good items permanently failed. So it is NOT charged: it
    stays pending, keeps its budget, and carries its latest message where a
    person can read it. The scheduler holds the step with a growing wait
    (`STEP_BACKOFF_S`) and gives the slot to everyone else, so nothing else in
    the deployment is waiting on it; what a person does about it — retry, or
    give up on it — is a decision, and the failure page is where it is made."""
    conn = db.connect()
    p, by_id = _graph(conn)
    (only,) = _sheets(conn, by_id, 1)
    by_id["read"]["params"] = {"max_attempts": 2}
    ctx = runner.Ctx(conn, p, by_id["read"])

    for _ in range(5):
        guard = runner._SliceGuard(ctx, content.target_kind(SHEET))
        guard.failed(only, RuntimeError("cannot read this sheet"))

    assert work.next_items(conn, p, by_id["read"], 10) == [only]
    row = conn.execute(
        "SELECT outcome, detail FROM step_results WHERE step_key = ?"
        " AND target_id = ?",
        (by_id["read"]["step_key"], only)).fetchone()
    assert row["outcome"] == "attempt"
    assert json.loads(row["detail"])["attempts"] == 0, "budget intact"
    assert "cannot read this sheet" in json.loads(row["detail"])["error"]
    conn.close()
