#!/usr/bin/env python3
"""Copy a pipeline with its models swapped, and start the copy.

The comparison this exists for: run the same graph over the same corpus with a
different analysis model, or a different embedder, and have BOTH readable side
by side in the chat's data-state switch. A run carries its own graph since
0059, so the old one keeps answering out of exactly the rows it made while the
new one fills up beside it.

    # what qwen3.6 read, read again with qwen3.8; embed with Nemotron
    python tools/clone_pipeline_models.py \
        --name "Qwen 3.8 / Nemotron" \
        --swap qwen3.6:35b-a3b=qwen3.8-unsloth:27b-q8_0 \
        --embed nemotron-3-embed:8b --start

Two kinds of swap, because they are two questions:

  --swap OLD=NEW   by VALUE. Every model parameter of every node holding OLD
                   gets NEW — a plugin's step included, whose parameter this
                   process only knows through the manifest. "Everywhere we used
                   3.6" is a question about values, and asking it by value is
                   what makes it answerable without naming a single node.
  --embed MODEL    by DECLARED TYPE (`embed_model`). An embedder is not swapped
                   because of what it currently is but because of what the slot
                   IS, and a graph may hold several with different values.

Nothing is guessed: a swap that matches no node is reported and refused unless
`--force`, because a copy that silently changed nothing is a second pipeline
computing the first one's answers under new keys, at full GPU price.

Dry by default. `--start` snapshots the copy as a run; `--activate` adopts that
run as THE data state (which moves the primary pipeline with it — see
`runs.activate`). Neither touches the source pipeline or any run of it.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python" / "app"))

from backend.data import connect                    # noqa: E402
from mpa_corpus import graph as pipelines           # noqa: E402
from mpa_corpus import nodes as node_types          # noqa: E402
from mpa_corpus import runs as runs_data            # noqa: E402

#: Parameter types whose value is a model name. Read from the engine rather
#: than repeated: the day a fourth one exists this tool swaps it too.
MODEL_TYPES = pipelines.MODEL_PARAM_TYPES


def _model_params(kind: str) -> dict[str, str]:
    """{parameter name -> declared type} of every model slot of a node kind.

    Unknown kind -> nothing: a graph may name a step whose plugin is not
    registered in this process, and a copy must carry it through untouched
    rather than fail. Swapping its value is still possible — that goes by
    value and needs no declaration."""
    try:
        spec = node_types.get(kind)
    except KeyError:
        return {}
    return {name: p.type for name, p in spec.params.items()
            if p.type in MODEL_TYPES}


def rewrite(nodes: list[dict], swaps: dict[str, str],
            embed: str | None) -> tuple[list[dict], list[dict]]:
    """The copied nodes and a record of every change, one entry per parameter."""
    out: list[dict] = []
    changes: list[dict] = []
    for node in nodes:
        copy = dict(node)
        params = dict(node.get("params") or {})
        slots = _model_params(node["kind"])
        for name, value in list(params.items()):
            if isinstance(value, str) and value in swaps:
                params[name] = swaps[value]
                changes.append({"node": node["node_id"], "kind": node["kind"],
                                "param": name, "from": value,
                                "to": swaps[value], "why": "swap"})
        if embed:
            for name, ptype in slots.items():
                if ptype != "embed_model":
                    continue
                # The DEFAULT counts as the current value: a node that never had
                # its embedder written out still embeds with one, and leaving it
                # unwritten would make the copy embed with the old model while
                # the report says it was changed.
                before = params.get(name) or node_types.effective_params(
                    node["kind"], params).get(name) or ""
                if before == embed:
                    continue
                params[name] = embed
                changes.append({"node": node["node_id"], "kind": node["kind"],
                                "param": name, "from": before, "to": embed,
                                "why": "embed"})
        copy["params"] = params
        out.append(copy)
    return out, changes


def _parse_swaps(pairs: list[str]) -> dict[str, str]:
    swaps: dict[str, str] = {}
    for pair in pairs or ():
        if "=" not in pair:
            raise SystemExit(f"--swap wants OLD=NEW, got {pair!r}")
        old, new = pair.split("=", 1)
        old, new = old.strip(), new.strip()
        if not old or not new:
            raise SystemExit(f"--swap wants OLD=NEW, got {pair!r}")
        swaps[old] = new
    return swaps


def _wire_host() -> None:
    """Tell the engine about this deployment, the way the server's lifespan
    does — a script has to do it itself.

    The plugins with it, and for the reason `export_pipeline` gives: most of
    what a graph names belongs to one. Without them every plugin kind is
    unknown, `validate` writes "not valid" over a graph that is fine, and this
    tool would refuse to copy the very pipeline it exists for. Never raises —
    a plugin that is down is a recorded state with a reason."""
    from backend.cli import _load_dotenv
    from backend.services import corpus

    _load_dotenv()
    corpus.configure()
    if not corpus.load_plugins():
        print("no plugins configured (MPA_PLUGINS) — a graph naming plugin "
              "kinds cannot be validated from here", file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="source", default=None,
                    help="source pipeline id or name (default: the primary one)")
    ap.add_argument("--name", required=True, help="name of the copy")
    ap.add_argument("--description", default=None)
    ap.add_argument("--swap", action="append", default=[], metavar="OLD=NEW",
                    help="replace this model value wherever it appears")
    ap.add_argument("--embed", default=None, metavar="MODEL",
                    help="set every embed_model slot to this model")
    ap.add_argument("--start", action="store_true",
                    help="snapshot the copy as a run and set it computing")
    ap.add_argument("--activate", action="store_true",
                    help="adopt that run as the data state (implies --start)")
    ap.add_argument("--force", action="store_true",
                    help="create the copy even if no swap matched anything")
    ap.add_argument("--dry-run", action="store_true",
                    help="print what would change and write nothing")
    return ap


def _report_rekeyed(source: dict, copy: dict) -> None:
    # What the copy is FOR: the keys that moved. A step whose fingerprint is
    # unchanged reuses the source's results and costs nothing — which is the
    # whole reason a copy is cheaper than a second corpus.
    before = {n["node_id"]: n["step_key"] for n in source["nodes"]}
    moved = [n["node_id"] for n in copy["nodes"]
             if before.get(n["node_id"]) != n["step_key"]]
    print(f"re-keyed steps ({len(moved)}): {', '.join(sorted(moved))}")
    print(f"reused steps  ({len(copy['nodes']) - len(moved)})")


def _start_copy(conn, copy: dict, args: argparse.Namespace) -> None:
    if args.start or args.activate:
        run = runs_data.start(conn, copy)
        print(f"started run #{run['id']} (graph {run.get('graph_key')})")
        if args.activate:
            runs_data.activate(conn, int(run["id"]))
            print(f"adopted run #{run['id']} as the data state")
    else:
        print("not started — pass --start when the graph reads right")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    swaps = _parse_swaps(args.swap)
    if not swaps and not args.embed:
        raise SystemExit("nothing to change: pass --swap and/or --embed")

    _wire_host()
    conn = connect()
    try:
        source = (pipelines.get_pipeline(conn, args.source) if args.source
                  else pipelines.active_pipeline(conn))
        nodes, changes = rewrite(source["nodes"], swaps, args.embed)

        print(f"source: #{source['id']} {source['name']!r} "
              f"({len(source['nodes'])} nodes)")
        if not changes:
            print("no model parameter matched — the copy would be identical")
            if not args.force:
                return 2
        for c in changes:
            print(f"  {c['node']:<18} {c['kind']:<20} {c['param']}: "
                  f"{c['from'] or '(default)'} -> {c['to']}")

        problems = pipelines.validate(nodes, source["edges"])
        if problems:
            print("graph refused:", "; ".join(problems), file=sys.stderr)
            return 1

        if args.dry_run:
            print("dry run — nothing written")
            return 0

        copy = pipelines.create(conn, args.name, nodes, source["edges"],
                                source.get("retrieval") or "hybrid",
                                args.description,
                                retrieval_params=source.get("retrieval_params"))
        print(f"created pipeline #{copy['id']} {copy['name']!r}")
        _report_rekeyed(source, copy)
        _start_copy(conn, copy, args)
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
