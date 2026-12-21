"""Teach the file routers of existing pipelines the file types plugins claim now.

    uv run python tools/route_claimed_file_types.py                 # show the plan
    uv run python tools/route_claimed_file_types.py --save          # write it into each run
    uv run python tools/route_claimed_file_types.py --save --pipeline 3

A `route.file` sends a file down a branch by its recorded media type, and the
seed writes the media types it knew AT SEEDING into the rules. A plugin that
claims another kind of file later (the office plugin: `.doc` on 2026-10-23,
`.ppt` and `.xls` on 2026-10-28) is followed by every newly seeded graph, but
an existing pipeline sends such a file to `other`, and nothing reads it.

This adds, to every router that already routes a part type down exactly one
port, a rule for each claimed media type of that part type it does not name —
`application/vnd.ms-powerpoint` beside the `.pptx` rule, on the same port. It
adds nothing else, and takes nothing away.

**What it costs.** A step below a router is keyed by the outcome it hangs off
(`mpa_corpus.file_routes.port_key`), so a new value re-keys the branch that
receives it — expected, and where those steps are a plugin's whose version
moved with the new file type, they are keyed anew anyway — and the branch on
`other`, which no longer receives those files. Nothing else: the PDF branch
of a router that also routes `.pptx` stays as it is. What hangs off `other`
is named in the plan (COLLATERAL), and `--save` leaves such a pipeline alone
unless told `--even-if-it-recomputes`.

`--save` writes the changed draft into the pipeline's run, as the editor's
Save does (`runs.revise`); a pipeline whose draft holds unsaved edits is left
alone, so nobody's half-finished graph is saved with it. A pipeline that never
ran keeps the change as its draft. Needs the plugins loaded (the backend does
that). Runs from a file or from stdin inside the backend pod:
`kubectl exec -i deploy/… -c backend -- python - < tools/route_claimed_file_types.py`.
"""
from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

if "__file__" in globals():
    _ROOT = Path(__file__).resolve().parents[1]
    for sub in ("python/app", "python/corpus-pipeline/src"):
        p = str(_ROOT / sub)
        if p not in sys.path:
            sys.path.insert(0, p)

from mpa_corpus import graph as pipelines              # noqa: E402
from mpa_corpus import plugins as contract             # noqa: E402

ROUTER = "route.file"


def _media_rules(rules: list[dict]):
    """The rules that name a media type — the ones the seed writes."""
    return [r for r in rules if r.get("field") == "content_type" and r.get("id")]


def extend(graph_nodes: list[dict]) -> tuple[list[dict], dict[str, list[tuple[str, str]]]]:
    """The nodes with every router taught the claimed media types it misses,
    and `{router node id: [(port, media type), …]}` for what was added.

    A media type is added only where its part type goes down exactly ONE port
    of the router already: a router that does not route that part type is not
    this tool's to extend, and one that routes it down two ports made a choice
    this cannot repeat."""
    claimed = contract.subdivided_types()
    out = copy.deepcopy(graph_nodes)
    added: dict[str, list[tuple[str, str]]] = {}
    for node in out:
        if node.get("kind") != ROUTER:
            continue
        rules = list((node.get("params") or {}).get("rules") or [])
        named = {str(r.get("value") or "").strip().lower()
                 for r in rules if r.get("field") == "content_type"}
        ports_of: dict[str, set[str]] = {}
        for rule in _media_rules(rules):
            part = contract.subdivides(str(rule.get("value") or ""))
            if part:
                ports_of.setdefault(part, set()).add(rule["id"])
        found = []
        for media, part in claimed:
            ports = ports_of.get(part) or set()
            if media in named or len(ports) != 1:
                continue
            port = next(iter(ports))
            # A table has no order (`file_routes`); beside the port's own rows
            # only so it reads by branch in the editor.
            last = max(i for i, r in enumerate(rules) if r.get("id") == port)
            rules.insert(last + 1, {"id": port, "field": "content_type",
                                    "value": media})
            named.add(media)
            found.append((port, media))
        if found:
            node["params"] = {**(node.get("params") or {}), "rules": rules}
            added[node["node_id"]] = found
    return out, added


def _below(edges: list[dict], starts: set[str]) -> set[str]:
    seen, todo = set(starts), list(starts)
    while todo:
        at = todo.pop()
        for e in edges:
            if e["from_node"] == at and e["to_node"] not in seen:
                seen.add(e["to_node"])
                todo.append(e["to_node"])
    return seen


def cost(before: list[dict], after: list[dict], edges: list[dict],
         added: dict[str, list[tuple[str, str]]]) -> tuple[set[str], set[str]]:
    """`(rekeyed, collateral)`: every node whose key the change moves, and
    those of them that sit below no port that gained a file type."""
    old = pipelines.compute_keys(before, edges)
    new = pipelines.compute_keys(after, edges)
    rekeyed = {n for n in new if old.get(n) != new[n]}
    gained = {e["to_node"] for e in edges
              if e["from_node"] in added
              and (e.get("from_port") or "out") in {p for p, _ in added[e["from_node"]]}}
    return rekeyed, rekeyed - _below(edges, gained) - set(added)


def plan(conn, only: int | None = None, out=print) -> list[dict]:
    """Per pipeline that would change: what is added and what it re-keys."""
    found = []
    for listed in pipelines.list_pipelines(conn):
        if only is not None and int(listed["id"]) != only:
            continue
        pipeline = pipelines.get_pipeline(conn, listed["id"])
        nodes, added = extend(pipeline["nodes"])
        if not added:
            out(f"pipeline {pipeline['id']} {pipeline['name']!r}: nothing to add")
            continue
        rekeyed, collateral = cost(pipeline["nodes"], nodes, pipeline["edges"], added)
        kind = {n["node_id"]: n["kind"] for n in nodes}
        out(f"pipeline {pipeline['id']} {pipeline['name']!r}:")
        for router, rules in added.items():
            for port, media in rules:
                out(f"  {router}: {media} -> {port}")
        out(f"  re-keys {len(rekeyed)} step(s)")
        if collateral:
            out(f"  COLLATERAL: {len(collateral)} step(s) below no port that gained"
                f" a file type compute again: "
                + ", ".join(sorted({kind[n] for n in collateral})))
        found.append({"pipeline": pipeline, "nodes": nodes, "added": added,
                      "rekeyed": rekeyed, "collateral": collateral})
    return found


def save(conn, change: dict, *, even_if_it_recomputes: bool, out=print) -> bool:
    from mpa_corpus import runs

    pipeline = change["pipeline"]
    name = f"pipeline {pipeline['id']} {pipeline['name']!r}"
    if change["collateral"] and not even_if_it_recomputes:
        out(f"{name}: left alone — it would recompute steps that gained nothing"
            " (--even-if-it-recomputes)")
        return False
    target = runs.save_target(conn, int(pipeline["id"]))
    draft = runs.graph_key(pipeline["nodes"], pipeline["edges"])
    if target is not None and target.get("graph_key") != draft:
        out(f"{name}: left alone — its draft holds edits that are not saved;"
            " save or discard them in the editor, then run this again")
        return False
    problems = pipelines.validate(change["nodes"], pipeline["edges"])
    if problems:
        out(f"{name}: left alone — the graph would not validate: {problems[0]}")
        return False
    pipelines.save_graph(conn, int(pipeline["id"]), change["nodes"], pipeline["edges"])
    if target is None:
        out(f"{name}: saved as its draft — it never ran; start it in the editor")
        return True
    run, _ = runs.revise(conn, int(target["id"]),
                         pipelines.get_pipeline(conn, int(pipeline["id"])))
    out(f"{name}: saved into run {run['id']}")
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pipeline", type=int, help="only this pipeline id")
    ap.add_argument("--save", action="store_true",
                    help="write the change into each pipeline's run")
    ap.add_argument("--even-if-it-recomputes", action="store_true",
                    help="also save where steps that gained nothing compute again")
    args = ap.parse_args(argv)

    from backend.data import connect
    from backend.services.corpus import load_plugins
    load_plugins()
    conn = connect()
    try:
        changes = plan(conn, args.pipeline)
        if not args.save:
            print("dry run — nothing saved (add --save)")
            return 0
        for change in changes:
            save(conn, change, even_if_it_recomputes=args.even_if_it_recomputes)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
