"""Per analysis run: is it really through, and what is it made of.

    uv run python tools/methods_report.py            # the local instance
    uv run python tools/methods_report.py --json     # the raw overview

The terminal form of the `/compare/methods` tab (`backend.data.methods`), for
the place a person reads it without a browser — and for an instance the tab
has not been deployed to yet. There the module goes in on stdin together with
this script, and nothing is installed:

    cat python/app/backend/data/methods.py tools/methods_report.py \\
      | ssh <jump-host> \\
        "kubectl exec -i -n <namespace> deploy/<backend> -- python -"

Read-only. The plugin kinds a graph names are registered IN MEMORY from the
manifests the running backend cached in `plugins` — nothing is fetched from a
plugin and nothing is written, which is also why this does not go through
`load_plugins` (it records every plugin's state as it loads).

Per run: the verdict, and per embedding step the items in scope, the vectors
stored, what is owed, what failed for good, published texts too short for a
vector and longer than the vector sees, and the steps the text came from.
Per pipeline: what a question catalog over it reads — the run its draft is,
or the draft itself when it was edited after its last start. The time the
count took is printed with it.
"""
# No `from __future__` here: in the stdin form this file is appended to
# methods.py, and a future import is only legal at the top of a module.
import argparse
import json
import sys
import time


def _fmt(value) -> str:
    return "-" if value is None else f"{int(value):,}".replace(",", ".")


def _register_cached_plugins(conn) -> list[str]:
    """Register every plugin the backend has a manifest for — in memory only."""
    from backend.services.corpus import plugins as host_plugins
    from mpa_corpus import plugins as contract

    done = []
    for row in conn.execute(
            "SELECT id, state, manifest_json FROM plugins"
            " WHERE manifest_json IS NOT NULL AND state != 'refused'"):
        try:
            manifest = contract.parse(json.loads(row["manifest_json"]),
                                      expect_id=row["id"])
            contract.enable(manifest, transport=host_plugins.transport())
            done.append(row["id"])
        except Exception as exc:      # noqa: BLE001 -- say it, go on
            print(f"plugin {row['id']}: not registered ({exc})", file=sys.stderr)
    return done


def _channel_line(ch: dict) -> list[str]:
    texts = ch.get("texts") or {}
    line = (f"    {ch['kind']:<15} {ch['item_type'] or '-':<14}"
            f" {ch['model'] or '-'} dim {_fmt(ch['dim']) if ch['dim'] else '-'}"
            f"  vectors {_fmt(ch['vectors'])} / scope {_fmt(ch['total'])}"
            f"  open {_fmt(ch['pending'])}  failed {_fmt(ch['errors'])}")
    if not ch["embed"]:
        line += "  (text only, no vector)"
    if texts:
        line += (f"  no-text {_fmt(texts['short'])}"
                 f"  clipped>{_fmt(ch['max_chars'])} {_fmt(texts['clipped'])}"
                 f"  mean {_fmt(texts['mean_chars'])} ch")
    if ch.get("shared_with"):
        line += f"  same vectors as run ids {ch['shared_with']}"
    out = [line]
    sources = [f"{s['kind']}({s['model']}) {_fmt(s['readings'])}" if s["model"]
               else f"{s['kind']} {_fmt(s['readings'])}"
               for s in ch.get("sources") or []]
    if sources:
        out.append(f"      text from: {', '.join(sources)}")
    return out


def _head_reads(head: dict) -> str:
    if head["current_run_id"] is not None:
        return (f"catalogs read run {head['current_number']}"
                f" (id {head['current_run_id']})")
    if head["channels"]:
        return ("catalogs read the DRAFT, edited after its last start: "
                + "; ".join(f"{c['kind']} {c['model'] or '-'} vectors"
                            f" {_fmt(c['vectors'])}/{_fmt(c['total'])}"
                            for c in head["channels"]))
    return "no run"


def _run_detail_lines(run: dict) -> list[str]:
    lines = []
    steps = run.get("steps")
    if steps and (steps["pending"] or steps["errors"]):
        lines.append(f"    graph: {_fmt(steps['pending'])} items owed in"
                     f" {steps['open']} steps, {_fmt(steps['errors'])}"
                     f" final errors in {steps['failed']} steps")
    for router in run["routers"]:
        if router["outcomes"]:
            parts = sorted(router["outcomes"].items(), key=lambda kv: -kv[1])
            lines.append(f"    router {router['kind']}: "
                         + ", ".join(f"{k} {_fmt(v)}" for k, v in parts))
    search = run.get("retrieval")
    if search:
        lines.append(
            f"    search {search['mode']}, reranker"
            f" {search['reranker_model'] or 'none'}"
            + (f" of {search['rerank_candidates']}"
               if search["reranker_model"] else "")
            + f", image reranker {search['vl_reranker_model'] or 'none'}")
    models = sorted({f"{m['kind']}={m['model']}" for m in run["models"]})
    if models:
        lines.append(f"    models: {', '.join(models)}")
    return lines


def _run_lines(run: dict) -> list[str]:
    flags = [name for name, on in (("adopted", run["used"]),
                                   ("draft's run", run["current"])) if on]
    lines = [
        f"  run {run['number']} (id {run['run_id']}) {run['status']}"
        f" -> {run['verdict'].upper()}"
        + (f"  [{', '.join(flags)}]" if flags else "")
        + f"  started {run['started_at'] or '-'}"
          f"  finished {run['finished_at'] or '-'}"]
    if run.get("error"):
        lines.append(f"    unreadable: {run['error']}")
    for ch in run["channels"]:
        lines.extend(_channel_line(ch))
    return lines + _run_detail_lines(run)


def render(overview: dict, registered: list[str], took_s: float) -> str:
    lines = [f"methods report {overview['generated_at']}  counted in {took_s:.1f} s"
             f"  plugins in memory: {', '.join(registered) or 'none'}",
             f"adopted run id: {overview['used_run_id']}"
             f"  primary pipeline id: {overview['active_pipeline_id']}", ""]
    for p in overview["pipelines"]:
        lines.append(f"== {p['name']} (pipeline {p['id']}) -- {_head_reads(p['head'])}")
        for run in [r for r in overview["runs"] if r["pipeline_id"] == p["id"]]:
            lines.extend(_run_lines(run))
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="per run: through, and made of what")
    parser.add_argument("--json", action="store_true",
                        help="print the raw overview instead of the text form")
    args = parser.parse_args(argv)
    try:
        return _report(args)
    except Exception:      # noqa: BLE001 -- the reader is often a file, not a tty
        # Printed to STDOUT: the output of this is usually captured into a
        # file somewhere else, and a failure that went to stderr arrives as
        # nothing at all.
        import traceback
        print("methods report failed:")
        traceback.print_exc(file=sys.stdout)
        return 1


def _report(args) -> int:
    from backend.services import corpus
    corpus.configure()
    from backend.data import connect

    # In the stdin form `compute` is already defined above this script.
    count = globals().get("compute")
    if count is None:
        from backend.data.methods import compute as count

    conn = connect()
    try:
        registered = _register_cached_plugins(conn)
        started = time.monotonic()
        overview = count(conn)
        took = time.monotonic() - started
    finally:
        conn.close()
    if args.json:
        print(json.dumps(overview, ensure_ascii=False, indent=2))
    else:
        print(render(overview, registered, took))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
