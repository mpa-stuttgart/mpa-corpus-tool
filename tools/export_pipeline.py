"""Export an analysis pipeline as Markdown — and read that Markdown back in.

The pipeline lives in the index (`pipelines`, `pipeline_nodes`,
`pipeline_edges`), which is generated and not in Git. To hand a graph to
somebody else — another installation, another agent — it has to leave the
database in a form that survives being pasted into a chat: one file, readable
by a person, unambiguous for a machine.

The file is Markdown with the graph carried in a fenced `json` block. The prose
around it is the part a reader needs (what runs in which order, which model, on
what) and the block is the part an importer needs; both come from the same
export, so they cannot drift apart. The block is recognised by its `format`
key, not by its position, so the document may be reordered or annotated freely.

What travels with it: node ids, kinds, labels, authored parameters, canvas
positions, the edges with their ports, and the step fingerprints of the
exporting installation. The fingerprints are NOT imported — they are recomputed
from the graph and compared, which answers the one question that matters after
an import: does this pipeline share results with what is already stored, or
does every step start from zero? A mismatch means the two installations differ
in a node default, and the import says so instead of silently recomputing days
of GPU time.

    uv run python tools/export_pipeline.py --name Standard -o docs/de/develop/pipelines/standard.md
    uv run python tools/export_pipeline.py --list
    uv run python tools/export_pipeline.py --import docs/de/develop/pipelines/text-rag.md [--activate]

A document that is published (the generated pipeline pages of the docs site)
is exported without its timestamp: pass the pipeline with `updated_at` set to
None and the header and the block leave the export time out.

The prose around the block comes in the two languages of the docs site
(`--lang de|en`, German by default, `docs/de/` and the English root). The
block is the same in both: names, labels, descriptions and prompts are data of
the graph and travel as they are stored.
"""
from __future__ import annotations

import argparse
import json
import sys

from backend.data import connect
from mpa_corpus import graph as pipelines
from mpa_corpus import nodes as node_types

FORMAT = "mpa.pipeline/1"
FENCE = "```"

# How much of a parameter value the prose tables show. Prompts run to hundreds
# of characters; the full text is in the JSON block, which is the authority.
VALUE_CHARS = 90
DEFAULT_CHARS = 60

#: The fixed words of a document, per language. Everything else on the page is
#: the graph's own data (names, labels, descriptions, prompts), which is not
#: translated: it is what an import stores.
WORDS = {
    "de": {
        "title": "# Pipeline „{name}\"",
        "no_description": "_ohne Beschreibung_",
        "exported": "Export aus dem Index (Format `{format}`)",
        "as_of": ", Stand {updated_at}. ",
        "shape": "Suchmodus `{retrieval}`, {nodes} Knoten, {edges} Kanten.",
        "generated": "Diese Datei ist **generiert** — Quelle ist der Index, "
                     "nicht umgekehrt. Neu erzeugen mit:",
        "file": "<datei>",
        "models": "Benötigte Modelle am Orchestrator: ",
        "invalid": "Der Graph ist beim Export **nicht gültig**:",
        "import": [
            "## Import", "",
            "Zwei Wege, beide erwarten den JSON-Block am Ende dieser Datei:", "",
            "1. **In dieser Anwendung** — legt die Pipeline an oder ersetzt den "
            "Graphen einer gleichnamigen:", "",
            "   {fence}bash",
            "   uv run python tools/export_pipeline.py --import <datei> "
            "[--name NAME] [--activate]",
            "   {fence}", "",
            "2. **Über die API** — `POST /api/admin/pipelines` mit "
            "`{{name, description, retrieval, nodes, edges}}` aus dem Block "
            "(`step_key` und `exported_at` weglassen, beide sind abgeleitet).", "",
            "Die Fingerabdrücke werden beim Import neu gerechnet und gegen die "
            "mitgelieferten geprüft. Stimmen sie überein, teilt die importierte "
            "Pipeline die vorhandenen Ergebnisse; weicht einer ab, unterscheiden "
            "sich die Knoten-Vorgaben der beiden Installationen und der Schritt "
            "rechnet neu.", "",
            "## Ablauf", "",
            "In Abhängigkeitsreihenfolge. Nicht gesetzte Parameter laufen auf der "
            "Vorgabe des Knotentyps (siehe Knotentypen).", "",
        ],
        "node_head": "| # | Knoten | Typ | Beschriftung | Umfang | Gesetzte Parameter |",
        "edges": ["", "## Kanten", "",
                  "`Ausgang` ist der Port des Quellknotens; `Eingang` der Port "
                  "des Zielknotens — `in` bringt die Elemente, `text` den "
                  "Elementtext.", ""],
        "edge_head": "| Von | Ausgang | Nach | Eingang | Vorrang |",
        "types": ["", "## Knotentypen", "",
                  "Nur die hier verwendeten. „Fingerabdruck\" = der Parameter "
                  "geht in den `step_key` ein, ändert ihn also und erzwingt "
                  "Neuberechnung.", ""],
        "unknown": "Unbekannter Knotentyp — in dieser Installation nicht "
                   "registriert.",
        "dynamic": ", Ausgänge zusätzlich aus `{name}`",
        "group": "Gruppe `{group}`, Inhaltstyp `{input_type}`",
        "produces": ", erzeugt `{output_type}`",
        "singleton": ", nur einmal je Pipeline",
        "ports": "Eingänge: {inputs} · Ausgänge: {outputs}{dynamic}",
        "param_head": "| Parameter | Typ | Vorgabe | Fingerabdruck |",
        "yes": "ja", "no": "nein",
        "graph": "## Graph (maschinenlesbar)",
    },
    "en": {
        "title": "# Pipeline \"{name}\"",
        "no_description": "_no description_",
        "exported": "Exported from the index (format `{format}`)",
        "as_of": ", as of {updated_at}. ",
        "shape": "Retrieval mode `{retrieval}`, {nodes} nodes, {edges} edges.",
        "generated": "This file is **generated** — the index is the source, "
                     "not the other way round. Regenerate with:",
        "file": "<file>",
        "models": "Models required at the orchestrator: ",
        "invalid": "The graph was **not valid** at export:",
        "import": [
            "## Import", "",
            "Two ways, both expect the JSON block at the end of this file:", "",
            "1. **In this application** — creates the pipeline or replaces the "
            "graph of one with the same name:", "",
            "   {fence}bash",
            "   uv run python tools/export_pipeline.py --import <file> "
            "[--name NAME] [--activate]",
            "   {fence}", "",
            "2. **Through the API** — `POST /api/admin/pipelines` with "
            "`{{name, description, retrieval, nodes, edges}}` from the block "
            "(leave out `step_key` and `exported_at`, both are derived).", "",
            "The fingerprints are recomputed on import and checked against the "
            "ones that came with the file. If they match, the imported pipeline "
            "shares the results already stored; if one differs, the node "
            "defaults of the two installations differ and that step computes "
            "again.", "",
            "## Flow", "",
            "In dependency order. Parameters that are not set run on the node "
            "type's default (see Node types).", "",
        ],
        "node_head": "| # | Node | Type | Label | Scope | Parameters set |",
        "edges": ["", "## Edges", "",
                  "`Output` is the port of the source node; `Input` the port of "
                  "the target node — `in` brings the items, `text` the item "
                  "text.", ""],
        "edge_head": "| From | Output | To | Input | Precedence |",
        "types": ["", "## Node types", "",
                  "Only the ones used here. \"Fingerprint\" = the parameter "
                  "goes into the `step_key`, so changing it changes the key and "
                  "forces a recomputation.", ""],
        "unknown": "Unknown node type — not registered in this installation.",
        "dynamic": ", further outputs from `{name}`",
        "group": "Group `{group}`, content type `{input_type}`",
        "produces": ", produces `{output_type}`",
        "singleton": ", only once per pipeline",
        "ports": "Inputs: {inputs} · Outputs: {outputs}{dynamic}",
        "param_head": "| Parameter | Type | Default | Fingerprint |",
        "yes": "yes", "no": "no",
        "graph": "## Graph (machine-readable)",
    },
}
LANGUAGES = tuple(WORDS)


# --- Export -------------------------------------------------------------------

def _one_line(value, limit: int) -> str:
    text = json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[:limit - 1] + "…"
    return text.replace("|", "\\|")


def graph_document(pipeline: dict) -> dict:
    """The machine-readable half: everything an importer needs, nothing derived
    except `step_key`, which is carried for comparison only."""
    return {
        "format": FORMAT,
        "name": pipeline["name"],
        "description": pipeline["description"] or "",
        "retrieval": pipeline["retrieval"],
        "retrieval_params": pipeline.get("retrieval_params") or None,
        **({"exported_at": pipeline["updated_at"]}
           if pipeline.get("updated_at") else {}),
        "nodes": [
            {"node_id": n["node_id"], "kind": n["kind"], "label": n["label"],
             "params": n["params"], "pos_x": n["pos_x"], "pos_y": n["pos_y"],
             # Which aspects the node is capped to (`mpa_corpus.aspects`),
             # None where it does not say. Part of the graph a run is keyed
             # by (`runs.graph_key`): a document without it
             # imported a pipeline that ran every step for every file.
             "aspects": n.get("aspects"),
             "step_key": n["step_key"]}
            for n in sorted(pipeline["nodes"], key=lambda n: n["node_id"])
        ],
        "edges": [
            # The precedence of an edge into a merge decides which reading a
            # page publishes (`work._ranked`): a document without
            # it imported a pipeline whose weak scans published Tesseract's
            # words where the model's were wanted. Only where one is set.
            {"from_node": e["from_node"], "from_port": e["from_port"],
             "to_node": e["to_node"], "to_port": e["to_port"],
             "waypoints": e.get("waypoints") or [],
             **({"precedence": int(e["precedence"])}
                if e.get("precedence") else {})}
            for e in sorted(pipeline["edges"],
                            key=lambda e: (e["from_node"], e["from_port"],
                                           e["to_node"]))
        ],
    }


def _flow_order(pipeline: dict) -> list[dict]:
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    try:
        order = pipelines.topo_order(list(by_id), pipeline["edges"])
    except ValueError:      # a cycle would be a broken graph, but export anyway
        order = sorted(by_id)
    return [by_id[node_id] for node_id in order]


def _outgoing(pipeline: dict, node_id: str) -> list[dict]:
    return [e for e in pipeline["edges"] if e["from_node"] == node_id]


def _scope(aspects) -> str:
    """A node's aspect cap in words — the levels cheapest first, per channel
    where a projection names two. "—" where the node does not say: it then
    follows whatever reads it, or runs for every file (`mpa_corpus.aspects`)."""
    if not aspects:
        return "—"
    if isinstance(aspects, dict):
        parts = [f"{channel}: {', '.join(pipelines.aspect_order(names))}"
                 for channel, names in sorted(aspects.items()) if names]
        return "; ".join(parts) or "—"
    return ", ".join(pipelines.aspect_order(aspects))


def _node_table(pipeline: dict, lang: str = "de") -> list[str]:
    lines = [WORDS[lang]["node_head"], "|---|---|---|---|---|---|"]
    for i, n in enumerate(_flow_order(pipeline), 1):
        params = n["params"] or {}
        shown = ", ".join(f"`{k}` = {_one_line(v, VALUE_CHARS)}"
                          for k, v in sorted(params.items())) or "—"
        lines.append(f"| {i} | `{n['node_id']}` | `{n['kind']}` | "
                     f"{n['label'] or '—'} | {_scope(n.get('aspects'))} | "
                     f"{shown} |")
    return lines


def _edge_table(pipeline: dict, lang: str = "de") -> list[str]:
    lines = [WORDS[lang]["edge_head"], "|---|---|---|---|---|"]
    for n in _flow_order(pipeline):
        for e in sorted(_outgoing(pipeline, n["node_id"]),
                        key=lambda e: (e["from_port"], e["to_node"])):
            rank = e.get("precedence") or 0
            lines.append(f"| `{e['from_node']}` | `{e['from_port']}` | "
                         f"`{e['to_node']}` | `{e.get('to_port') or 'in'}` | "
                         f"{rank if rank else '—'} |")
    return lines


def _type_reference(pipeline: dict, lang: str = "de") -> list[str]:
    """The node kinds this graph uses, as the registry describes them — so the
    document explains itself to a reader who does not have the registry."""
    w = WORDS[lang]
    lines: list[str] = []
    for kind in sorted({n["kind"] for n in pipeline["nodes"]}):
        try:
            nt = node_types.get(kind)
        except KeyError:
            lines += [f"### `{kind}`", "", w["unknown"], ""]
            continue
        dynamic = (w["dynamic"].format(name=nt.dynamic_outputs)
                   if nt.dynamic_outputs else "")
        lines += [
            f"### `{kind}`", "",
            w["group"].format(group=nt.group, input_type=nt.input_type)
            + (w["produces"].format(output_type=nt.output_type)
               if nt.output_type else "")
            + (w["singleton"] if nt.singleton else "") + ".",
            "",
            w["ports"].format(
                inputs=", ".join(f"`{p}`" for p in nt.inputs) or "—",
                outputs=", ".join(f"`{p}`" for p in nt.outputs),
                dynamic=dynamic),
            "",
        ]
        if nt.params:
            lines += [w["param_head"], "|---|---|---|---|"]
            for name, spec in nt.params.items():
                default = node_types.resolve_default(spec)
                lines.append(
                    f"| `{name}` | {spec.type} | "
                    f"{_one_line(default, DEFAULT_CHARS)} | "
                    f"{w['yes'] if spec.affects_output else w['no']} |")
            lines.append("")
    return lines


def _intro_lines(pipeline: dict, name: str, models: list, problems: list,
                 lang: str = "de", summary: str | None = None) -> list[str]:
    w = WORDS[lang]
    lines = [
        w["title"].format(name=name), "",
        summary or pipeline["description"] or w["no_description"], "",
        w["exported"].format(format=FORMAT)
        + (w["as_of"].format(updated_at=pipeline["updated_at"])
           if pipeline.get("updated_at") else ". ") +
        w["shape"].format(retrieval=pipeline["retrieval"],
                          nodes=len(pipeline["nodes"]),
                          edges=len(pipeline["edges"])), "",
        w["generated"], "",
        f"{FENCE}bash",
        f"uv run python tools/export_pipeline.py --name {name!r} "
        f"{'' if lang == 'de' else f'--lang {lang} '}-o {w['file']}"
        .replace("'", '"'),
        f"{FENCE}", "",
    ]
    if models:
        lines += [w["models"] + ", ".join(f"`{m}`" for m in models) + ".", ""]
    if problems:
        lines += [w["invalid"], ""]
        lines += [f"- {p}" for p in problems] + [""]

    return lines


def _import_lines(lang: str = "de") -> list[str]:
    return [line.format(fence=FENCE) for line in WORDS[lang]["import"]]


def to_markdown(pipeline: dict, lang: str = "de",
                summary: str | None = None) -> str:
    """The document in `lang` (one of `LANGUAGES`). `summary` replaces the
    stored description under the title — the English page of a pipeline whose
    description is German says it in English; the block keeps the stored
    one."""
    if lang not in WORDS:
        raise ValueError(f"no document language {lang!r}: one of {LANGUAGES}")
    w = WORDS[lang]
    doc = graph_document(pipeline)
    name = pipeline["name"]
    problems = pipelines.validate(pipeline["nodes"], pipeline["edges"])
    models = sorted({(n["params"] or {}).get("model") for n in pipeline["nodes"]
                     if (n["params"] or {}).get("model")})

    lines = _intro_lines(pipeline, name, models, problems, lang, summary)
    lines += _import_lines(lang)
    lines += _node_table(pipeline, lang) + w["edges"]
    lines += _edge_table(pipeline, lang) + w["types"]
    lines += _type_reference(pipeline, lang)
    lines += [w["graph"], "",
              f"{FENCE}json",
              json.dumps(doc, ensure_ascii=False, indent=2),
              f"{FENCE}", ""]
    return "\n".join(lines)


# --- Import -------------------------------------------------------------------

def parse_markdown(text: str) -> dict:
    """The graph block out of an exported document. Found by its `format` key,
    so the surrounding document may be edited, reordered or annotated."""
    candidates = []
    for chunk in text.split(FENCE + "json")[1:]:
        body = chunk.split(FENCE)[0]
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("format") == FORMAT:
            candidates.append(data)
    if not candidates:
        raise ValueError(f"no {FENCE}json block with \"format\": {FORMAT!r}")
    if len(candidates) > 1:
        raise ValueError("more than one graph block in the document")
    doc = candidates[0]
    for field in ("name", "nodes", "edges"):
        if field not in doc:
            raise ValueError(f"graph block without {field!r}")
    return doc


def import_document(conn, doc: dict, name: str | None = None) -> tuple[dict, list]:
    """Create or replace the pipeline described by a parsed document.

    Returns the stored pipeline and the nodes whose recomputed fingerprint
    differs from the exported one.
    """
    name = (name or doc["name"]).strip()
    graph_nodes = [{"node_id": n["node_id"], "kind": n["kind"],
                    "label": n.get("label"), "params": n.get("params") or {},
                    "pos_x": n.get("pos_x") or 0, "pos_y": n.get("pos_y") or 0,
                    "aspects": n.get("aspects")}
                   for n in doc["nodes"]]
    edges = [{"from_node": e["from_node"], "from_port": e.get("from_port") or "out",
              "to_node": e["to_node"], "to_port": e.get("to_port") or "in",
              "waypoints": e.get("waypoints") or [],
              **({"precedence": int(e["precedence"])}
                 if e.get("precedence") else {})}
             for e in doc["edges"]]
    problems = pipelines.validate(graph_nodes, edges)
    if problems:
        raise ValueError("graph is not valid:\n - " + "\n - ".join(problems))

    row = conn.execute("SELECT id FROM pipelines WHERE name = ?", (name,)).fetchone()
    if row:
        pipeline = pipelines.save_graph(conn, row["id"], graph_nodes, edges)
        meta = {"description": doc.get("description"),
                "retrieval": doc.get("retrieval")}
        if "retrieval_params" in doc:
            meta["retrieval_params"] = doc.get("retrieval_params")
        pipeline = pipelines.update_meta(conn, row["id"], meta)
    else:
        pipeline = pipelines.create(conn, name, graph_nodes, edges,
                                    doc.get("retrieval") or "hybrid",
                                    doc.get("description") or None,
                                    retrieval_params=doc.get("retrieval_params"))

    fresh = {n["node_id"]: n["step_key"] for n in pipeline["nodes"]}
    drifted = [(n["node_id"], n["step_key"], fresh[n["node_id"]])
               for n in doc["nodes"]
               if n.get("step_key") and n["step_key"] != fresh[n["node_id"]]]
    return pipeline, drifted


# --- CLI ----------------------------------------------------------------------

def _wire_host() -> None:
    # The engine is a package and knows nothing about this deployment until it
    # is told (python/app/backend/services/corpus). In the server that happens in the
    # lifespan; a script has to do it itself.
    from backend.services import corpus

    # The same .env the server reads, so this exports out of the index the
    # application serves and finds the plugin addresses configured beside it.
    from backend.cli import _load_dotenv
    _load_dotenv()

    corpus.configure()
    # And the plugins, for the same reason the host loads them before it
    # touches a pipeline: most of what a graph names belongs to one. Without
    # them every plugin kind is unknown, so an export writes "not valid" over
    # a graph that is fine and an import refuses one it should accept.
    # Never raises — a plugin that is down is a state with a reason.
    states = corpus.load_plugins()
    if not states:
        print("no plugins configured (MPA_PLUGINS) — a graph naming plugin "
              "kinds cannot be validated from here", file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", help="pipeline name (export: which one; import: "
                                   "under which name to store it)")
    ap.add_argument("--id", type=int, help="pipeline id instead of --name")
    ap.add_argument("-o", "--out", help="write the Markdown here (default: stdout)")
    ap.add_argument("--import", dest="import_path", metavar="FILE",
                    help="read a Markdown export back into the index")
    ap.add_argument("--activate", action="store_true",
                    help="make the imported pipeline the primary one")
    ap.add_argument("--list", action="store_true", help="list the pipelines")
    ap.add_argument("--lang", choices=LANGUAGES, default="de",
                    help="language of the document's prose (default: de)")
    return ap


def _list(conn) -> int:
    active = pipelines.active_pipeline(conn)["id"]
    for p in pipelines.list_pipelines(conn):
        mark = "*" if p["id"] == active else " "
        print(f"{mark} {p['id']:>3}  {p['name']:<24} "
              f"{len(p['nodes'])} nodes  {p['description'] or ''}")
    return 0


def _import(conn, args: argparse.Namespace) -> int:
    with open(args.import_path, encoding="utf-8") as fh:
        doc = parse_markdown(fh.read())
    pipeline, drifted = import_document(conn, doc, args.name)
    print(f"pipeline {pipeline['name']!r} imported "
          f"(id {pipeline['id']}, {len(pipeline['nodes'])} nodes, "
          f"{len(pipeline['edges'])} edges)")
    if drifted:
        print(f"\n{len(drifted)} step(s) do NOT match the exported "
              f"fingerprint — these recompute instead of sharing "
              f"stored results:")
        for node_id, exported, actual in drifted:
            print(f"  {node_id:<15} {exported} -> {actual}")
    else:
        print("all fingerprints match the export — nothing recomputes "
              "that is already stored.")
    if args.activate:
        pipelines.set_active(conn, pipeline["id"])
        print(f"{pipeline['name']!r} is now the primary pipeline")
    return 0


def _export(conn, args: argparse.Namespace) -> int:
    if args.id:
        pipeline = pipelines.get_pipeline(conn, args.id)
    elif args.name:
        row = conn.execute("SELECT id FROM pipelines WHERE name = ?",
                           (args.name,)).fetchone()
        if row is None:
            print(f"no pipeline named {args.name!r}", file=sys.stderr)
            return 1
        pipeline = pipelines.get_pipeline(conn, row["id"])
    else:
        pipeline = pipelines.active_pipeline(conn)

    text = to_markdown(pipeline, args.lang)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"{pipeline['name']!r} -> {args.out} ({len(text)} characters)")
    else:
        print(text)
    return 0


def main() -> int:
    _wire_host()
    args = _parser().parse_args()

    conn = connect()
    try:
        if args.list:
            return _list(conn)
        if args.import_path:
            return _import(conn, args)
        return _export(conn, args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
