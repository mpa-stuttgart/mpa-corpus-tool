"""What a pipeline has done to ONE file, counted the way the scheduler counts.

The per-file step list is the chip row on the holdings page. It used to count
with SQL of its own — how many items of the step's type belong to the file,
against how many rows carry the step's key — and that answer parted company
with the scheduler's in three ways, all of which read as unfinished work on a
file that is finished:

- **Two pipelines, one file.** Crops hang under a page, so each pipeline's
  detector makes its own set. The denominator counted every set and the
  numerator only this step's, so a finished figure step read `110/330` on a
  corpus with three pipelines.
- **A branch the file never took.** Every step whose type is the file itself
  got a denominator of 1 whether or not the router had sent the file its way,
  so a PDF showed `0/1` at the OCR step it had been routed past, for ever.
- **A step that keeps its result in `step_results`.** The count looked for the
  step's key in the table its OUTPUT type keeps readings in — where a divider
  writes nothing, because what it wrote is the pages themselves.

`work.progress` had all three right the whole time; the list simply was not
asking it. It takes a `file_id` now, and the answer for one file is the answer
for the corpus with one clause added.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, plugins, testing, work


def _gated_graph() -> tuple[list[dict], list[dict]]:
    """Detection behind the gate — `demo_graph` as it stands."""
    return testing.demo_graph()


def _direct_graph() -> tuple[list[dict], list[dict]]:
    """The same steps with the detector straight off the source.

    A different graph and therefore a different detector: a step key is a
    fingerprint over kind, parameters AND predecessors, so two identically
    wired detectors are ONE producer sharing one set of crops. Which is the
    whole premise here — two producers, two sets, on one page."""
    nodes, edges = testing.demo_graph()
    nodes = [n for n in nodes if n["node_id"] != "gate"]
    edges = [e for e in edges
             if "gate" not in (e["from_node"], e["to_node"])]
    edges.append({"from_node": "source", "from_port": "out",
                  "to_node": "detect", "to_port": "in"})
    return nodes, edges


def _seed_pipeline(conn, name, build, first_id, page_id):
    nodes, edges = build()
    p = pipelines.create(conn, name, nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    if "gate" in by_id:
        testing.seed_outcome(conn, by_id["gate"]["step_key"],
                             content.target_kind(content.PAGE), page_id,
                             "has_graphics")
    for i in range(3):
        testing.seed_figure(conn, first_id + i, page_id,
                            by_id["detect"]["step_key"], index=i)
    return p, by_id


@pytest.fixture
def two_graphs(db):
    """One report, two pipelines, each having detected its own crops on it."""
    conn = db.connect()
    page_ids = testing.seed_document(conn, pages=1)
    out = [_seed_pipeline(conn, "Mit Weiche", _gated_graph, 700, page_ids[0]),
           _seed_pipeline(conn, "Direkt", _direct_graph, 800, page_ids[0])]
    conn.commit()
    assert out[0][1]["detect"]["step_key"] != out[1][1]["detect"]["step_key"], \
        "two producers, or this proves nothing"
    yield conn, page_ids, out
    conn.close()
    plugins.reset()


def _steps(conn, pipeline, by_id, node_id, file_id=1):
    return work.progress(conn, pipeline, by_id[node_id], file_id=file_id)


# --- one file, two pipelines --------------------------------------------------

def test_a_step_is_responsible_for_its_own_pipelines_items(two_graphs):
    """Three crops each, six on the page. `110/330` was this, at scale."""
    conn, _, [(first, first_by), (second, second_by)] = two_graphs

    assert _steps(conn, first, first_by, "describe")["total"] == 3
    assert _steps(conn, second, second_by, "describe")["total"] == 3


def test_the_two_counts_do_not_move_when_a_third_pipeline_appears(two_graphs):
    """The denominator is a question about this graph. Another graph detecting
    the same page is not more work for this one."""
    conn, page_ids, [(first, first_by), _second] = two_graphs
    before = _steps(conn, first, first_by, "describe")

    nodes, edges = _direct_graph()
    for node in nodes:
        if "model" in node["params"]:
            node["params"]["model"] = "gemma4:31b-q8_0"
    third = pipelines.create(conn, "Dritte", nodes, edges)
    third_by = {n["node_id"]: n for n in third["nodes"]}
    for i in range(3):
        testing.seed_figure(conn, 900 + i, page_ids[0],
                            third_by["detect"]["step_key"], index=i)
    conn.commit()

    assert _steps(conn, first, first_by, "describe") == before


def test_describing_a_crop_moves_this_pipelines_count_and_no_others(two_graphs):
    conn, _, [(first, first_by), (second, second_by)] = two_graphs

    testing.seed_statement(conn, 700, first_by["describe"]["step_key"],
                           "interpret", "Ein Diagramm.")

    assert _steps(conn, first, first_by, "describe")["done"] == 1
    assert _steps(conn, second, second_by, "describe")["done"] == 0


# --- a branch the file never took ---------------------------------------------

def test_a_step_behind_a_port_the_file_did_not_take_owes_nothing(db):
    """`0/1` for ever on a step the router sent the file past. The gate says
    `text_only` here, so nothing was ever offered to the detector — and a
    denominator of zero is what "nothing to do" looks like."""
    conn = db.connect()
    page_ids = testing.seed_document(conn, pages=1)
    nodes, edges = testing.demo_graph()
    p = pipelines.create(conn, "Nur Text", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    testing.seed_outcome(conn, by_id["gate"]["step_key"],
                         content.target_kind(content.PAGE), page_ids[0],
                         "text_only")
    conn.commit()

    assert _steps(conn, p, by_id, "detect") == {"total": 0, "done": 0,
                                                "pending": 0}
    conn.close()
    plugins.reset()


# --- and the file it is not about ---------------------------------------------

def test_another_report_is_not_this_ones_work(two_graphs):
    """The restriction is the point of the route: the same step over two files
    is two answers, and the run view's corpus-wide one is a third."""
    conn, _, [(first, first_by), _second] = two_graphs
    other = testing.seed_document(conn, doc_id=2, pages=1,
                                  name="MPA_903_4712.pdf")
    testing.seed_outcome(conn, first_by["gate"]["step_key"],
                         content.target_kind(content.PAGE), other[0],
                         "has_graphics")
    testing.seed_figure(conn, 950, other[0], first_by["detect"]["step_key"],
                        index=0)
    conn.commit()

    assert _steps(conn, first, first_by, "describe", file_id=1)["total"] == 3
    assert _steps(conn, first, first_by, "describe", file_id=2)["total"] == 1
    # And the corpus-wide count, which the run view shows, is still both.
    assert work.progress(conn, first, first_by["describe"])["total"] == 4


# --- and what the route serves ------------------------------------------------

def _unguarded(fn, *args):
    """The route as a function with its guards lifted — the authorisation is
    tested where it lives (api/deps.py), the payload here."""
    import backend.api.routes.pipelines as pipelines_api

    class _Req:
        pass

    admin = pipelines_api.require_machine
    pipelines_api.require_machine = lambda *a, **k: None
    try:
        return fn(*args, _Req())
    finally:
        pipelines_api.require_machine = admin


def test_the_route_serves_the_graphs_own_numbers(two_graphs):
    """The chip row on the holdings page. `detect` and `describe` are this
    pipeline's three crops, not the six on the page; the steps of the branch
    the file was not routed down are not offered as work outstanding."""
    import backend.api.routes.pipelines as pipelines_api

    conn, _, [(first, _by), _second] = two_graphs
    answer = _unguarded(pipelines_api.api_file_steps, first["id"], 1)

    steps = {s["node_id"]: (s["done"], s["total"]) for s in answer["steps"]}
    assert steps["describe"] == (0, 3)
    assert answer["file_id"] == 1
    assert answer["pipeline"] == first["name"]
    assert all(done <= total for done, total in steps.values()), steps
