"""Count, and with --apply take away, rows about items that no longer exist.

Statements, vectors, visual vectors and step results are dropped BY THE ITEM
whenever an item goes (`mpa_corpus.retention`), so a row whose item went
without it is reached by nothing, for ever — and the item's id comes back, to
a new item that then looks already described. Until 2026-12-20 a purge
skipped the statements and vectors of every type its process did not know at
that moment; this is the way to clear what that, or anything like it, left
behind (`retention.orphans`).

First it takes the other half of the same mistake: a live divider's answer for
a file that holds none of its parts (`retention.hollow_divisions`). Until
2026-12-20 the cleanup collected a division a live divider had adopted from a
retired maker, and left the answer: the file counted as divided, with nothing
in it. Taking the answer away lets the step divide the file again.

    uv run python tools/drop_orphaned_rows.py --dry-run
    uv run python tools/drop_orphaned_rows.py --apply

Loads the host and the deployment's plugins first, as the backend does, and
refuses while a graph names a node kind it cannot resolve: the dividers are
mostly plugins', and without them the count above is zero whatever the corpus
holds.

Read-only without --apply, which deletes in batches (`--batch`), each
committed on its own, so it can be stopped and run again. Runs from a file or
from stdin inside the backend pod:
`kubectl exec -i deploy/… -c backend -- python - --dry-run < tools/drop_orphaned_rows.py`.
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
    ap.add_argument("--dry-run", action="store_true", help="count only")
    ap.add_argument("--apply", action="store_true", help="delete them")
    ap.add_argument("--batch", type=int, default=20_000,
                    help="rows per statement with --apply (default 20000)")
    args = ap.parse_args(argv)
    if args.dry_run == args.apply:
        ap.error("say --dry-run or --apply")

    from backend.data import connect
    from backend.services import corpus
    from mpa_corpus import graph, retention
    corpus.configure()
    states = corpus.load_plugins()
    conn = connect()
    try:
        if blind_to(conn, states):
            return 2
        hollow = retention.hollow_divisions(
            conn, graph.live_dividers(conn), apply=args.apply, say=print)
        counts = retention.orphans(conn, apply=args.apply, batch=args.batch,
                                   say=print)
    finally:
        conn.close()
    verb = "reopened" if args.apply else "answered as divided with no parts"
    print(f"step_results: {sum(hollow.values())} files {verb}")
    verb = "deleted" if args.apply else "whose item is gone"
    for table, n in counts.items():
        print(f"{table}: {n} rows {verb}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
