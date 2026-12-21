"""Save each pipeline's draft again and revise the run a save targets, after
saying what that re-keys and what it drops.

A plugin upgrade re-keys nothing by itself: a stored draft keeps the keys it
was written with, so a new node version stays inert until the draft is saved
again (`graph.save_graph`) and its run revised (`runs.revise`). The revise
collects what only the old graph held at once, and keys chain downstream, so
one divider's new version takes everything below it along. This prints, per
pipeline, every node whose key moves and the rows the revise would drop
(`runs.revise_preview`), before anything is written.

    uv run python tools/revise_pipelines.py --dry-run
    uv run python tools/revise_pipelines.py --dry-run --pipeline 4
    uv run python tools/revise_pipelines.py --apply --pipeline 4

Loads the host and the deployment's plugins first, as the backend does: a key
is computed from the node's version, which a plugin's manifest says, and it
refuses while a graph names a node kind it cannot resolve.

Without --pipeline every pipeline that has a run is looked at. --apply saves
and revises only pipelines with a key that moves. Runs from a file or from
stdin inside the backend pod:
`kubectl exec -i deploy/… -c backend -- python - --dry-run < tools/revise_pipelines.py`.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

if "__file__" in globals():
    _ROOT = Path(__file__).resolve().parents[1]
    for sub in ("python/app", "python/corpus-pipeline/src"):
        p = str(_ROOT / sub)
        if p not in sys.path:
            sys.path.insert(0, p)


def report(seen: dict, name: str, pipeline_id: int, out=print) -> None:
    out(f"pipeline {pipeline_id} ({name}), run {seen['run_id']}:"
        f" {len(seen['moved'])} key(s) move")
    for m in seen["moved"]:
        out(f"  {m['node_id']} ({m['kind']}): {(m['from'] or 'new')[:16]}"
            f" -> {m['to'][:16]}")
    if seen["removed"]:
        out("  the revise drops at once: " + ", ".join(
            f"{t}={n:,}" for t, n in sorted(seen["removed"].items())))
    elif seen["moved"]:
        out("  the revise drops nothing")


def revise(conn, pipeline_id: int, apply: bool, out=print) -> dict | None:
    """Preview, and with `apply` perform, one pipeline's save and revise."""
    from mpa_corpus import graph, runs
    pipeline = graph.get_pipeline(conn, pipeline_id)
    seen = runs.revise_preview(conn, pipeline_id)
    if seen is None:
        out(f"pipeline {pipeline_id} ({pipeline['name']}) never ran: nothing to revise")
        return None
    report(seen, pipeline["name"], pipeline_id, out)
    if apply and seen["moved"]:
        graph.save_graph(conn, pipeline_id, pipeline["nodes"], pipeline["edges"])
        run, removed = runs.revise(conn, seen["run_id"],
                                   graph.get_pipeline(conn, pipeline_id))
        out(f"  saved and revised run {run['id']}; dropped: " + (", ".join(
            f"{t}={n:,}" for t, n in sorted(removed.items()) if n) or "nothing"))
    return seen


def blind_to(conn, states: dict[str, str], out=print) -> bool:
    """Whether a graph names a node kind this process cannot resolve, said
    with the plugins' states. Without them every plugin-contributed step is
    invisible here, and a count over them is a confident zero."""
    from mpa_corpus import graph
    unknown = graph.unknown_kinds(conn)
    if not unknown:
        return False
    out("refused: the graphs name node kinds this process does not know: "
        + ", ".join(sorted(unknown)))
    out("plugins: " + (", ".join(f"{p}={s}" for p, s in sorted(states.items()))
                       or "none configured (MPA_PLUGINS)"))
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="say what would move")
    ap.add_argument("--apply", action="store_true", help="save and revise")
    ap.add_argument("--pipeline", type=int, action="append",
                    help="a pipeline id (repeatable; default: every pipeline)")
    args = ap.parse_args(argv)
    if args.dry_run == args.apply:
        ap.error("say --dry-run or --apply")

    from backend.data import connect
    from backend.services import corpus
    corpus.configure()
    states = corpus.load_plugins()
    conn = connect()
    try:
        if blind_to(conn, states):
            return 2
        ids = args.pipeline or [int(r["id"]) for r in conn.execute(
            "SELECT id FROM pipelines ORDER BY id")]
        for pipeline_id in ids:
            revise(conn, pipeline_id, args.apply)
    finally:
        conn.close()
    if args.dry_run:
        print("dry run: nothing saved (add --apply)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
