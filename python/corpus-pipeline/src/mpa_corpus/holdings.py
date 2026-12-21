"""`{holdings}` in a pipeline prompt (2026-11-30).

A group says in a sentence or two what its holdings are, and its research
prompts carry that as `{holdings}`. A pipeline prompt may carry it too, and
the shipped defaults do ("Du liest eine Seite eines Dokuments.{holdings}"):
a model reading a page is better told whose page it is, and no default names
an institute or a document kind any more.

The text is substituted when the graph is SAVED, never only at run time:

  * `graph.save_graph` asks the host for the domain's sentence (`sentence`),
    computes every step key over the substituted prompt and stores the text
    beside the draft (`pipelines.holdings`);
  * a run snapshots that text with its graph (`runs.snapshot`), and the
    runner substitutes exactly that text (`runner.Ctx`), so what a step
    computes with is what its key says — the opposite of a model tag, which
    resolves at run time and stays out of the key;
  * editing a group's description re-keys its pipelines (`rekey_domain`):
    the steps whose prompt carries the placeholder compute again, the rest
    keep their keys. A pinned prompt without the placeholder is untouched.

The standard pipeline (domain None) uses the installation's description.
"""
from __future__ import annotations

import logging
import re

_log = logging.getLogger(__name__)

NAME = "holdings"
_SLOT = re.compile(r"(?<!\{)\{holdings\}(?!\})")


def sentence(domain: int | None) -> str:
    """The domain's description as the host renders it for a pipeline
    prompt — a sentence with its lead-in, or "" — from the host's `holdings`
    port. Never raises: no port, or a port that fails, is no description."""
    from mpa_corpus import runtime
    try:
        port = getattr(runtime.current(), "holdings", None)
    except RuntimeError:
        return ""
    if port is None:
        return ""
    try:
        return str(port(domain) or "")
    except Exception:   # noqa: BLE001 -- a description is never worth a failed save
        _log.warning("the holdings of domain %s could not be read — the"
                     " prompts go without them", domain, exc_info=True)
        return ""


def _safe(text: str) -> str:
    """The text as it may stand inside a prompt that is `.format()`ed later:
    no braces, which would read as placeholders."""
    return text.replace("{", "(").replace("}", ")")


def fill(kind: str, params: dict, text: str) -> dict:
    """The node's effective parameters with `{holdings}` substituted in every
    prompt that carries it. Unchanged where none does, so a key computed over
    the result is the key computed over `params`."""
    from mpa_corpus import nodes as node_types
    eff = node_types.effective_params(kind, params)
    spec = node_types.get(kind).params
    for name, value in eff.items():
        if spec[name].type == "prompt" and isinstance(value, str) \
                and _SLOT.search(value):
            eff[name] = _SLOT.sub(lambda _m: _safe(text), value)
    return eff


def carries(kind: str, params: dict) -> bool:
    """Whether a node's effective prompt carries the placeholder."""
    from mpa_corpus import nodes as node_types
    eff = node_types.effective_params(kind, params)
    spec = node_types.get(kind).params
    return any(spec[n].type == "prompt" and isinstance(v, str) and _SLOT.search(v)
               for n, v in eff.items())


def rekey_domain(conn, domain: int | None) -> dict:
    """Bring a domain's pipelines to its current description: every draft is
    saved again (its keys computed over the new text) and the run each one
    computes into — its adopted run and the run "Speichern" targets — takes
    the re-keyed graph. Only steps whose prompt carries the placeholder move.
    Returns `{"pipelines": n, "steps": [...]}` of what moved."""
    from mpa_corpus import graph as pipelines
    from mpa_corpus import runs
    text = sentence(domain)
    moved: list[dict] = []
    ids = [int(r["id"]) for r in conn.execute(
        "SELECT id FROM pipelines WHERE domain IS NULL" if domain is None
        else "SELECT id FROM pipelines WHERE domain = ?",
        () if domain is None else (int(domain),)).fetchall()]
    for pid in ids:
        g = pipelines.graph_of(conn, pid)
        before = {n["node_id"]: n["step_key"] for n in g["nodes"]}
        pipelines.save_graph(conn, pid, g["nodes"], g["edges"])
        after = pipelines.graph_of(conn, pid)
        moved += [{"pipeline": pid, "node_id": n["node_id"], "kind": n["kind"]}
                  for n in after["nodes"] if before.get(n["node_id"]) != n["step_key"]]
        for run_id in _live_runs(conn, pid, domain):
            run = runs.get_run(conn, run_id)
            graph = run.get("graph") if run else None
            if not isinstance(graph, dict) or not graph.get("nodes"):
                continue
            nodes = [dict(n) for n in graph["nodes"]]
            keys = pipelines.compute_keys(nodes, graph.get("edges") or [], text)
            if all(n.get("step_key") == keys[n["node_id"]] for n in nodes) \
                    and (graph.get("holdings") or "") == text:
                continue
            for n in nodes:
                n["step_key"] = keys[n["node_id"]]
            pipeline = runs.as_pipeline(conn, run)
            runs.revise(conn, run_id, {**pipeline, "nodes": nodes,
                                       "edges": graph.get("edges") or [],
                                       "holdings": text})
    return {"pipelines": len(ids), "steps": moved}


def preview(conn, domain: int | None, text: str) -> list[dict]:
    """Which steps a description would re-key, without writing: per pipeline
    of the domain, the nodes whose key moves under `text`."""
    from mpa_corpus import graph as pipelines
    out = []
    for r in conn.execute(
            "SELECT id, name FROM pipelines WHERE domain IS NULL" if domain is None
            else "SELECT id, name FROM pipelines WHERE domain = ?",
            () if domain is None else (int(domain),)).fetchall():
        g = pipelines.graph_of(conn, int(r["id"]))
        keys = pipelines.compute_keys(g["nodes"], g["edges"], text)
        out += [{"pipeline": int(r["id"]), "pipeline_name": r["name"],
                 "node_id": n["node_id"], "kind": n["kind"],
                 "label": n.get("label")}
                for n in g["nodes"] if n["step_key"] != keys[n["node_id"]]]
    return out


def _live_runs(conn, pipeline_id: int, domain: int | None) -> list[int]:
    """The runs a pipeline computes into: the domain's adopted run where it
    is this pipeline's, and the run "Speichern" targets."""
    from mpa_corpus import runs
    out = []
    for run_id in (runs.used_id(conn, domain), _save_target(conn, pipeline_id)):
        if run_id is None or run_id in out:
            continue
        run = runs.get_run(conn, run_id)
        if run and int(run["pipeline_id"]) == pipeline_id:
            out.append(run_id)
    return out


def _save_target(conn, pipeline_id: int) -> int | None:
    from mpa_corpus import runs
    target = runs.save_target(conn, pipeline_id)
    return int(target["id"]) if target else None


__all__ = ["NAME", "carries", "fill", "preview", "rekey_domain", "sentence"]
