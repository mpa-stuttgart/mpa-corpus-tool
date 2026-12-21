"""Create a small pipeline whose figures all end up in the human-review queue.

A `human.review` step is the one step the worker never runs: its open work is
derived like any other step's — arrived through an edge, no result row yet —
and then waits for a person. Testing that surface needs a queue with something
in it, and the cheapest full queue is one that recomputes NOTHING.

So this graph is a SUBSET of the standard pipeline's figure branch, copied node
for node with its parameters, plus the review step at the end:

    source -> kind [page] -> divide_page -> detect_figure -----> describe_figure -> sort
                                         -> transcribe_page -> project_page -^          |
                                             sort [table] -> review_tables  <------------+
                                             sort [other] -> review_figures <------------+

Every node except `review` keeps the fingerprint it has in the source pipeline,
because a fingerprint hashes kind, parameters and predecessors and all three
travel along. That is the whole point: the crops and their descriptions already
exist under those keys, so the review step is pending for all of them the moment
the graph is saved, and no model is asked anything.

    uv run python tools/seed_review_pipeline.py [--from Standard] [--name NAME]

Needs the deployment's environment, because the branch it copies is built from
plugin steps and a kind nobody registered cannot be validated:

    set -a && . ./.env && set +a && uv run python tools/seed_review_pipeline.py

The pipeline is deliberately NOT activated. Reviewing is per pipeline, the run
view reaches every one of them, and making this the primary pipeline would move
the live projection of the corpus for a test.
"""

from __future__ import annotations

import argparse
import sys

from backend.data import connect
from backend.services import corpus
from mpa_corpus import graph as pipelines

NAME = "Menschliche Prüfung"

# The branch that is copied, and where the review step is hung.
#
# `divide_picture` is in here for one reason: it is what the router's second
# outcome leads to. Dropping the router instead would be simpler to read and
# would re-key everything below it — a fingerprint hashes its predecessors —
# so the copy keeps the fork and gives both of its exits somewhere to go. The
# picture branch stays a leaf; nothing reads it, and on a corpus of reports
# nothing arrives there either.
KEEP = ("source", "kind", "divide_page", "divide_picture", "detect_figure",
        "transcribe_page", "project_page", "describe_figure")
# Two queues rather than one, and split by a rule rather than duplicated: a
# picker that lists what is waiting has nothing to show until more than one
# thing waits, and two nodes fed the same items would agree on every number and
# prove nothing. `route.rule` reads facts off the item — `has_table` is one —
# so the tables go one way and everything else the other.
ROUTER_NODE = "sort"
SPACER_NODE = "regroup"
ROUTER_AFTER = "describe_figure"
TABLE_PORT = "table"
REVIEWS = ((TABLE_PORT, "review_tables", "Tabellen prüfen"),
           ("other", "review_figures", "Abbildungen prüfen"))


def build(base: dict) -> tuple[list[dict], list[dict]]:
    """The subgraph of `base` named in KEEP, plus the review step."""
    by_id = {n["node_id"]: n for n in base["nodes"]}
    missing = [n for n in KEEP if n not in by_id]
    if missing:
        raise SystemExit(f"source pipeline has no {', '.join(missing)}")
    nodes = [{"node_id": n["node_id"], "kind": n["kind"],
              "label": n.get("label"), "params": n.get("params") or {},
              "pos_x": n.get("pos_x") or 0, "pos_y": n.get("pos_y") or 0}
             for n in (by_id[k] for k in KEEP)]
    anchor = by_id[ROUTER_AFTER]
    x = float(anchor.get("pos_x") or 0)
    y = float(anchor.get("pos_y") or 0)
    nodes.append({
        "node_id": ROUTER_NODE, "kind": "route.rule", "label": "Art trennen",
        "params": {"rules": [{"id": TABLE_PORT, "field": "has_table",
                              "op": "==", "value": 1}]},
        "pos_x": x + 260, "pos_y": y,
    })
    # A `merge` on the second branch, and it is NOT decoration. A fingerprint
    # hashes kind, parameters and PREDECESSOR KEYS — not the port a node hangs
    # off — so two review steps with the same parameters on two outcomes of one
    # router come out with the SAME step_key, and `step_results` is keyed on
    # (step_key, kind, id). The queues stay disjoint, so no row collides, but
    # both dialogs would count each other's decisions. `merge` is pure topology
    # (completion C_NONE, nothing runs), and putting one in front of the second
    # queue gives it its own upstream and therefore its own key.
    nodes.append({
        "node_id": SPACER_NODE, "kind": "merge", "label": None, "params": {},
        "pos_x": x + 390, "pos_y": y + 100,
    })
    for i, (port, node_id, label) in enumerate(REVIEWS):
        nodes.append({
            "node_id": node_id, "kind": "human.review", "label": label,
            # Non-blocking: the queue fills and the branch carries on, which is
            # what makes a full queue cost nothing downstream.
            "params": {"priority": 1.0},
            "pos_x": x + 520, "pos_y": y + (i - 0.5) * 200,
        })
    keep = set(KEEP)
    edges = [{"from_node": e["from_node"], "from_port": e["from_port"],
              "to_node": e["to_node"], "to_port": e["to_port"]}
             for e in base["edges"]
             if e["from_node"] in keep and e["to_node"] in keep]
    edges.append({"from_node": ROUTER_AFTER, "from_port": "out",
                  "to_node": ROUTER_NODE, "to_port": "in"})
    for port, node_id, _ in REVIEWS:
        if port == TABLE_PORT:
            edges.append({"from_node": ROUTER_NODE, "from_port": port,
                          "to_node": node_id, "to_port": "in"})
        else:
            edges.append({"from_node": ROUTER_NODE, "from_port": port,
                          "to_node": SPACER_NODE, "to_port": "in"})
            edges.append({"from_node": SPACER_NODE, "from_port": "out",
                          "to_node": node_id, "to_port": "in"})
    return nodes, edges


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name", default=NAME)
    ap.add_argument("--from", dest="source", default="Standard",
                    help="pipeline the branch is copied from")
    args = ap.parse_args()

    # The branch is built from plugin steps (`pdf:extract`, `pdf:figures`,
    # `pdf:transcribe`), so the manifests have to be in the catalogue before
    # `validate` is asked anything — otherwise every one of them is an unknown
    # kind and the picture branch has no producer.
    corpus.configure()
    states = corpus.load_plugins()
    print("plugins: " + (", ".join(f"{k}={v}" for k, v in sorted(states.items()))
                         or "none"))

    with connect() as conn:
        row = conn.execute("SELECT id FROM pipelines WHERE name = ?",
                           (args.source,)).fetchone()
        if row is None:
            print(f"no pipeline named {args.source!r}", file=sys.stderr)
            return 1
        base = pipelines.graph_of(conn, row["id"])
        nodes, edges = build(base)

        problems = pipelines.validate(nodes, edges)
        if problems:
            for p in problems:
                print(f"  {p}", file=sys.stderr)
            return 1

        existing = conn.execute("SELECT id FROM pipelines WHERE name = ?",
                                (args.name,)).fetchone()
        if existing:
            pipeline = pipelines.save_graph(conn, existing["id"], nodes, edges)
            print(f"updated pipeline {pipeline['id']} ({args.name})")
        else:
            pipeline = pipelines.create(
                conn, args.name, nodes, edges,
                description="Prüfstrecke: jede Abbildung geht in die "
                            "menschliche Prüfung.")
            print(f"created pipeline {pipeline['id']} ({args.name})")

        # The claim this script makes, checked rather than asserted: every
        # copied node kept its fingerprint, so nothing recomputes.
        was = {n["node_id"]: n["step_key"] for n in base["nodes"]}
        now = {n["node_id"]: n["step_key"] for n in pipeline["nodes"]}
        moved = [k for k in KEEP if was[k] != now[k]]
        if moved:
            print(f"  WARNING re-keyed, will recompute: {', '.join(moved)}",
                  file=sys.stderr)
        else:
            print(f"  {len(KEEP)} steps share their fingerprint with "
                  f"{args.source} — nothing recomputes")
        for _, node_id, _ in REVIEWS:
            print(f"  {node_id}: {now[node_id]}")
        print(f"  {ROUTER_NODE}: {now[ROUTER_NODE]} — runs over the crops once"
              f" (no model) before either queue fills")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
