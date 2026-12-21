"""Pin the shipped default prompts into every graph that relies on them.

    uv run python tools/pin_prompt_defaults.py --dry-run     # list, change nothing
    uv run python tools/pin_prompt_defaults.py --apply       # write, then check again

Inside the backend pod, like the other tools (it reads the running code's
defaults, so it must run against the release that still has them):

    kubectl exec -i deploy/<release>-backend -c backend -- python - --dry-run \
        < tools/pin_prompt_defaults.py

Why (2026-11-30): several shipped default prompts named the institute and the
document kind ("... aus einem Prüf- oder Forschungsbericht der MPA ..."). A
later release makes them neutral. The step key hashes a node's parameters with
its defaults resolved (`nodes.fingerprint_params`), so changing a default
re-keys every node that relies on it, and an installation's pipelines would
compute again. Writing the CURRENT default text explicitly into each such node
first keeps its key exactly where it is, and the neutral default then reaches
only new pipelines and nodes nobody pinned.

What is pinned: the `prompt` parameter of every node whose kind takes its
default from one of the affected slots — the engine's `meta`, `describe`,
`link` and `analyze` prompts (`mpa_corpus.prompts`) and the PDF plugin's page
transcription (`<plugin>:transcribe`, its default from the plugin manifest) —
and that does not set the parameter itself. Where: the draft of every
pipeline (`pipeline_nodes`) and the graph of every run (`pipeline_runs.graph`:
open, adopted, stored, superseded). The text comes from the running code and
the loaded manifests; nothing here repeats it.

The rule the tool proves: every step key of every graph is the same before and
after. `--dry-run` lists each node it would touch with its key before and
after and fails on any difference; `--apply` writes everything in one
transaction, reads it back, computes every key again and fails (rolling back)
on any difference. A node whose prompt is set to an EMPTY text is reported,
never touched: its key covers "" while its executor falls back to the code's
default, so the neutral release changes what it computes without a new key.
Run twice, the second run finds nothing to pin.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

if "__file__" in globals():
    _ROOT = Path(__file__).resolve().parents[1]
    for sub in ("python/app", "python/corpus-pipeline/src"):
        p = str(_ROOT / sub)
        if p not in sys.path:
            sys.path.insert(0, p)

from mpa_corpus import graph as pipelines              # noqa: E402
from mpa_corpus import nodes as node_types             # noqa: E402

#: The engine's prompt slots whose shipped default names the institute.
ENGINE_SLOTS = ("meta", "describe", "link", "analyze")
#: The plugin node (without its plugin id) whose manifest default does too.
PLUGIN_KIND = "transcribe"
PARAM = "prompt"


def affected(plugin_id: str = "pdf") -> dict[str, str]:
    """`{kind: default text}` of every node type whose `prompt` default is
    one of the affected ones, read from the registry as it is loaded now."""
    out: dict[str, str] = {}
    for kind, nt in node_types.NODE_TYPES.items():
        spec = nt.params.get(PARAM)
        if spec is None or spec.type != "prompt":
            continue
        default = spec.default
        if isinstance(default, tuple) and len(default) == 2 \
                and default[0] == "__prompt__" and default[1] in ENGINE_SLOTS:
            out[kind] = node_types.resolve_default(spec)
        elif kind == f"{plugin_id}:{PLUGIN_KIND}" and isinstance(default, str) and default:
            out[kind] = default
    return out


def pin_graph(graph_nodes: list[dict], edges: list[dict],
              texts: dict[str, str]) -> tuple[list[dict], list[dict], list[dict]]:
    """The graph with each relying node pinned, what changed, and the nodes
    whose prompt is empty. Pure: the input is not touched."""
    pinned = copy.deepcopy(graph_nodes)
    before = pipelines.compute_keys(graph_nodes, edges)
    changes, empty = [], []
    for n in pinned:
        if n.get("kind") not in texts:
            continue
        params = n.setdefault("params", {}) if isinstance(n.get("params"), dict) else None
        if params is None:
            n["params"] = params = {}
        if PARAM not in params:
            params[PARAM] = texts[n["kind"]]
            changes.append({"node_id": n["node_id"], "kind": n["kind"]})
        elif not str(params[PARAM] or "").strip():
            empty.append({"node_id": n["node_id"], "kind": n["kind"]})
    after = pipelines.compute_keys(pinned, edges)
    for c in changes:
        c["before"], c["after"] = before.get(c["node_id"]), after.get(c["node_id"])
    moved = sorted(k for k in before if before[k] != after.get(k))
    if moved:
        raise KeyMoved(moved)
    return pinned, changes, empty


class KeyMoved(RuntimeError):
    """A step key would change: the tool must not write."""

    def __init__(self, nodes: list[str]):
        super().__init__(f"step keys would move for {', '.join(nodes)}")
        self.nodes = nodes


def plan(conn, texts: dict[str, str]) -> list[dict]:
    """One entry per graph: where it lives, what would change, what is empty.
    Raises `KeyMoved` (with the graph named) where a key would move."""
    out = []
    for p in conn.execute("SELECT id, name FROM pipelines ORDER BY id").fetchall():
        g = pipelines.graph_of(conn, int(p["id"]))
        out.append(_entry(f"pipeline {p['id']} ({p['name']}) draft",
                          {"pipeline_id": int(p["id"])}, g["nodes"], g["edges"], texts))
    for r in conn.execute("SELECT id, pipeline_id, status, graph FROM pipeline_runs"
                          " WHERE graph IS NOT NULL ORDER BY id").fetchall():
        try:
            graph = json.loads(r["graph"])
        except ValueError:
            continue
        if not isinstance(graph, dict) or not graph.get("nodes"):
            continue
        out.append(_entry(f"run {r['id']} of pipeline {r['pipeline_id']} ({r['status']})",
                          {"run_id": int(r["id"]), "graph": graph},
                          graph["nodes"], graph.get("edges") or [], texts))
    return out


def _entry(where: str, at: dict, graph_nodes, edges, texts) -> dict:
    try:
        pinned, changes, empty = pin_graph(graph_nodes, edges, texts)
    except KeyMoved as exc:
        raise KeyMoved([f"{where}: {n}" for n in exc.nodes]) from None
    return {"where": where, **at, "nodes": pinned, "edges": edges,
            "changes": changes, "empty": empty}


def apply(conn, entries: list[dict]) -> int:
    """Write every change in one transaction. Returns the nodes written."""
    written = 0
    for e in entries:
        if not e["changes"]:
            continue
        by_id = {n["node_id"]: n for n in e["nodes"]}
        if "pipeline_id" in e:
            for c in e["changes"]:
                conn.execute("UPDATE pipeline_nodes SET params = ?"
                             " WHERE pipeline_id = ? AND node_id = ?",
                             (json.dumps(by_id[c["node_id"]]["params"], ensure_ascii=False),
                              e["pipeline_id"], c["node_id"]))
        else:
            graph = dict(e["graph"], nodes=e["nodes"])
            conn.execute("UPDATE pipeline_runs SET graph = ? WHERE id = ?",
                         (json.dumps(graph, ensure_ascii=False), e["run_id"]))
        written += len(e["changes"])
    return written


def keys_now(conn) -> dict[str, dict[str, str]]:
    """Every graph's computed step keys, as stored now."""
    out = {}
    for p in conn.execute("SELECT id FROM pipelines ORDER BY id").fetchall():
        g = pipelines.graph_of(conn, int(p["id"]))
        out[f"pipeline {p['id']}"] = pipelines.compute_keys(g["nodes"], g["edges"])
    for r in conn.execute("SELECT id, graph FROM pipeline_runs WHERE graph IS NOT NULL"
                          " ORDER BY id").fetchall():
        try:
            graph = json.loads(r["graph"])
        except ValueError:
            continue
        if isinstance(graph, dict) and graph.get("nodes"):
            out[f"run {r['id']}"] = pipelines.compute_keys(graph["nodes"],
                                                           graph.get("edges") or [])
    return out


def run(conn, *, dry_run: bool, plugin_id: str = "pdf", out=print) -> int:
    """The whole tool against an open connection. 0 = fine, 1 = a key would
    move or moved (nothing written), 2 = the affected node types are not
    loaded (nothing done)."""
    texts = affected(plugin_id)
    if not texts:
        out("no affected node type is loaded — are the plugins up? nothing done")
        return 2
    if f"{plugin_id}:{PLUGIN_KIND}" not in texts:
        # Without the plugin its nodes are neither pinned nor keyed: the
        # graphs that hold them cannot even be fingerprinted.
        out(f"ERROR: {plugin_id}:{PLUGIN_KIND} is not loaded — is the plugin"
            f" reachable (MPA_PLUGINS, --plugin)? nothing done")
        return 2
    for kind, text in sorted(texts.items()):
        out(f"default of {kind}.{PARAM}: {text.splitlines()[0][:100]}")
    try:
        entries = plan(conn, texts)
    except KeyMoved as exc:
        out("ERROR: a step key would move — nothing written:")
        for n in exc.nodes:
            out(f"  {n}")
        return 1
    total = 0
    for e in entries:
        for c in e["changes"]:
            out(f"pin  {e['where']}: {c['node_id']} ({c['kind']})"
                f"  key {c['before']} -> {c['after']}")
            total += 1
        for c in e["empty"]:
            out(f"EMPTY {e['where']}: {c['node_id']} ({c['kind']}) sets an empty"
                f" prompt — not touched; its key does not cover the text it runs with")
    out(f"{total} node(s) to pin in {sum(1 for e in entries if e['changes'])} graph(s),"
        f" {len(entries)} graph(s) read; every key equal before and after")
    if dry_run or not total:
        if dry_run:
            out("dry run — nothing written (add --apply)")
        return 0
    before = keys_now(conn)
    try:
        written = apply(conn, entries)
        after = keys_now(conn)
        if after != before:
            moved = sorted(g for g in before if before[g] != after.get(g))
            raise KeyMoved(moved)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        out(f"ERROR: {exc} — rolled back, nothing written")
        return 1
    out(f"written: {written} node(s); keys read back and equal")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    ap.add_argument("--plugin", default="pdf",
                    help="id the PDF plugin is configured under (MPA_PLUGINS)")
    args = ap.parse_args(argv)
    from backend.data import connect
    from backend.services import corpus
    # The host first, as the other tools do, then the plugins: the PDF
    # plugin's node type and its default come from its manifest.
    corpus.configure()
    corpus.load_plugins()
    conn = connect()
    try:
        return run(conn, dry_run=args.dry_run, plugin_id=args.plugin)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
