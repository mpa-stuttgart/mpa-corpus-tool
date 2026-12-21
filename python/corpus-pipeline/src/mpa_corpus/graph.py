"""Analysis pipelines — the graph that replaces the model-configuration triple.

A pipeline is a set of nodes (`mpa_corpus.nodes` says what kinds
exist) plus the edges between their ports. It carries its own canvas layout, so
the drawing lives in the index and stays editable rather than in one browser's
local storage.

The load-bearing idea is the **step fingerprint**. Every node gets

    step_key = sha256(kind, output-affecting params, predecessors' step_keys)

and every derived row carries the step_key of the node that produced it. Three
things follow, and they are why the graph can be edited at all:

  * Two pipelines that share a step share its results — adding a pipeline that
    only swaps the embedding model costs exactly one embedding run.
  * Editing a prompt makes a NEW step. The old results stay until `gc()` finds
    that no pipeline references them, so an edit is never a data loss and going
    back is free.
  * Moving a node, renaming it or retuning its batch size changes nothing,
    because those parameters are not output-affecting.

The fingerprint includes the predecessors, so a change ripples exactly as far as
it really reaches: retuning the step that READS a page invalidates the metadata
extraction (its input text changed) and the figure descriptions (their grounding
context changed) but NOT the figure detection, which reads geometry out of the
PDF and never looked at the text — and not the other way round either, since
those two hang off the READER and not off the projection that publishes it.
`cost_preview()` turns that into the number a person needs before pressing
"activate".

Cleanup is `gc()`, the same contract `configs.gc()` had: what no pipeline needs
any more is deleted, and nothing else.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time

from mpa_corpus import aspects as aspect_gates
from mpa_corpus import content, file_routes, holdings, prompts
from mpa_corpus import nodes as node_types, runtime
from mpa_corpus import renditions
from mpa_corpus import model_tags
from mpa_corpus import settings as app_settings
from mpa_corpus.runtime import connect

_log = logging.getLogger("mpa_corpus.graph")

RETRIEVAL_MODES = ("hybrid", "bm25", "dense")
DEFAULT_NAME = "Standard"

# Node kinds whose results are counted per (step, item) in a domain table.
# Maps completion predicate -> (table, id column, content type).
_COMPLETION_TABLES = {
    node_types.C_DOC_GRAPH: ("doc_graphs", "file_id", node_types.FILE),
    node_types.C_DOC_EVIDENCE: ("doc_evidence_vectors", "file_id",
                                node_types.FILE),
}

#: The kind whose outcomes key the steps below it (`compute_keys`).
FILE_ROUTER = "route.file"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --- Fingerprint --------------------------------------------------------------

def step_key(kind: str, params: dict, upstream: list[str],
             holdings_text: str = "") -> str:
    """Fingerprint of one node. Deterministic across processes and machines:
    canonical JSON, sorted keys, sorted predecessors.

    For a kind that came from a plugin manifest, `plugin_id@version` joins the
    payload — the step's code is as much an input to its output as a prompt
    is, and an upgraded step must not silently reuse what the old one
    produced. The version is the NODE's (`NodeType.version`), which is the
    plugin's unless the node names its own: a node that pins the version it
    was last changed in keeps its key while its plugin moves on for another
    node's sake. The key is ABSENT for a built-in kind, not empty: an empty value
    would still change the canonical JSON and re-key the entire existing
    corpus. That is what `test_step_contract.py` would catch, and what this
    line exists so it never has to.

    `holdings_text` is the domain's description a prompt's `{holdings}`
    stands for (`mpa_corpus.holdings`): the key is computed over the
    substituted text. A prompt without the placeholder keeps its key."""
    params = params or {}
    if _carries_holdings(kind, params):
        params = holdings.fill(kind, params, holdings_text)
    payload_obj = {
        "kind": kind,
        "params": node_types.fingerprint_params(kind, params),
        "up": sorted(upstream),
    }
    origin = _origin_of(kind)
    if origin:
        payload_obj["plugin"] = origin
    payload = json.dumps(payload_obj, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _carries_holdings(kind: str, params: dict) -> bool:
    try:
        return holdings.carries(kind, params)
    except KeyError:
        return False


def _origin_of(kind: str) -> str:
    """`plugin_id@version` of a kind's code, from the registry. Read through
    the node type rather than through the plugin registry, so a graph whose
    plugin is momentarily unreachable still fingerprints from what was cached.

    The same string as the plugin's origin for a node that names no version of
    its own — which is every node written before 2026-11-03, so no key moved
    when the version became the node's."""
    try:
        nt = node_types.get(kind)
    except KeyError:
        return ""
    if not nt.plugin:
        return ""
    if not nt.version:
        return nt.plugin
    return f"{nt.plugin.split('@', 1)[0]}@{nt.version}"


def _aspects_json(raw) -> str | None:
    """A node's aspect declaration, canonically, for storage.

    NULL when nothing is declared: an empty array would mean "this node serves
    no aspect and therefore never runs", which is the opposite of "the kind
    decides" (`aspects.declared_of`). Sorted, so a graph saved twice stores the
    same bytes and `graph_key` does not move for a reordering.
    """
    from mpa_corpus import aspects as aspect_gates
    parsed = aspect_gates.normalise(raw)
    if not parsed:
        return None
    if set(parsed) == {aspect_gates.BASE}:
        return json.dumps(sorted(parsed[aspect_gates.BASE]), ensure_ascii=False)
    return json.dumps({c: sorted(v) for c, v in sorted(parsed.items())},
                      ensure_ascii=False)


def topo_order(node_ids: list[str], edges: list[dict]) -> list[str]:
    """Node ids in dependency order. Raises ValueError on a cycle — the message
    names the nodes still in it, which is what the editor shows."""
    preds = {n: set() for n in node_ids}
    succs = {n: set() for n in node_ids}
    for e in edges:
        if e["from_node"] in preds and e["to_node"] in preds:
            preds[e["to_node"]].add(e["from_node"])
            succs[e["from_node"]].add(e["to_node"])
    ready = sorted(n for n, p in preds.items() if not p)
    order: list[str] = []
    remaining = {n: set(p) for n, p in preds.items()}
    while ready:
        n = ready.pop(0)
        order.append(n)
        for s in sorted(succs[n]):
            remaining[s].discard(n)
            if not remaining[s] and s not in order and s not in ready:
                ready.append(s)
    if len(order) != len(node_ids):
        stuck = sorted(set(node_ids) - set(order))
        raise ValueError(f"cycle in the graph: {', '.join(stuck)}")
    return order


def compute_keys(graph_nodes: list[dict], edges: list[dict],
                 holdings_text: str = "") -> dict[str, str]:
    """step_key per node id, computed in dependency order.

    What a step folds in for an edge is the key of the node it comes from —
    except below a file router, where it is the key of the OUTCOME it hangs
    off (`file_routes.port_key`): the router's inputs and the values routed
    down that outcome, not the router's whole table. Teaching a router `.ppt`
    then re-keys the branch that receives it and `other`, and leaves the PDF
    branch alone (2026-10-28)."""
    by_id = {n["node_id"]: n for n in graph_nodes}
    preds: dict[str, list[tuple[str, str]]] = {n: [] for n in by_id}
    for e in edges:
        if e["from_node"] in by_id and e["to_node"] in by_id:
            preds[e["to_node"]].append((e["from_node"], e.get("from_port") or "out"))
    keys: dict[str, str] = {}
    inputs: dict[str, list[str]] = {}

    def through(pred: str, port: str) -> str:
        n = by_id[pred]
        if n["kind"] != FILE_ROUTER:
            return keys[pred]
        return file_routes.port_key(n["kind"], n.get("params") or {},
                                    inputs[pred], port)

    for node_id in topo_order(list(by_id), edges):
        n = by_id[node_id]
        params = n.get("params") or {}
        if n["kind"] == FILE_ROUTER:
            params = file_routes.canonical(params)
        inputs[node_id] = [through(p, port) for p, port in preds[node_id]]
        keys[node_id] = step_key(n["kind"], params, inputs[node_id], holdings_text)
    return keys


# --- Validation ---------------------------------------------------------------

def validate(graph_nodes: list[dict], edges: list[dict]) -> list[str]:
    """Problems with a graph, as messages. Empty list = publishable.

    Deliberately strict about the things that would fail silently at runtime
    (unknown kind, cycle, an outcome port with nothing attached) and permissive
    about the rest — a half-built graph must stay saveable as a draft.
    """
    problems: list[str] = []
    ids = [n["node_id"] for n in graph_nodes]
    if len(set(ids)) != len(ids):
        problems.append("duplicate node ids")
    proposed = {"nodes": graph_nodes, "edges": edges}
    seen_singletons: dict[tuple[str, str], str] = {}
    for n in graph_nodes:
        try:
            nt = node_types.get(n["kind"])
        except KeyError as exc:
            problems.append(str(exc))
            continue
        problems.extend(_node_problems(proposed, n, nt, seen_singletons))

    problems.extend(_field_problems(graph_nodes))

    known = set(ids)
    for e in edges:
        problems.extend(_edge_problems(proposed, e, known))

    try:
        topo_order(ids, edges)
    except ValueError as exc:
        problems.append(str(exc))

    problems.extend(_unwired_outcome_problems(graph_nodes, edges))

    # There was a check here for two ways of dividing the SAME kind of file,
    # and it is gone with the thing that made it possible (2026-08-24).
    #
    # It could only ever fire against a producer the graph could not see: the
    # index thread, which opened every PDF and wrote its pages without being a
    # node. Between MANIFESTS the situation cannot arise — `plugins.enable`
    # refuses a second plugin that divides a kind of file the first already
    # divides differently, so by the time a graph is drawn there is one answer
    # per kind of file. What is left is two dividers of DIFFERENT kinds of file
    # in one graph, which is what a corpus holding reports and spreadsheets
    # looks like, and that is correct rather than refusable; `warnings` says
    # something about it only when a `route.file` cannot prove them apart.
    return problems


def _node_problems(proposed: dict, n: dict, nt,
                   seen_singletons: dict[tuple[str, str], str]) -> list[str]:
    """What `validate` finds wrong with one node of a known kind."""
    from mpa_corpus import work
    problems: list[str] = []
    if nt.singleton:
        # Once per KIND AND ITEM TYPE. The rule exists because a projection
        # owns a column (or an external-content FTS row), and a column holds
        # one value — which is true per type. A pipeline that projects a
        # report's pages and the crops on them needs one `store.item` for
        # each, and a per-kind rule would have made the second type
        # unprojectable rather than safe.
        unit = work.item_type(proposed, n)
        slot = (nt.kind, unit)
        if slot in seen_singletons:
            problems.append(
                f"{nt.kind} may occur only once per {unit} "
                f"({seen_singletons[slot]}, {n['node_id']})")
        seen_singletons[slot] = n["node_id"]
    params = n.get("params") or {}
    problems.extend(_param_problems(n, nt, params))
    if nt.dynamic_outputs and not (params.get(nt.dynamic_outputs)
                                   or node_types.resolve_default(
                                       nt.params[nt.dynamic_outputs])):
        problems.append(f"{n['node_id']}: no outcomes defined")
    if nt.kind == FILE_ROUTER:
        problems.extend(file_routes.problems(n["node_id"], params))

    if nt.input_type in node_types.FACETS:
        problems.extend(_facet_problems(proposed, n, nt))
    return problems


def _param_problems(n: dict, nt, params: dict) -> list[str]:
    """What `validate` finds wrong with one node's parameter values."""
    problems: list[str] = []
    for name, value in params.items():
        if name not in nt.params:
            problems.append(f"{n['node_id']}: unknown parameter {name!r}")
            continue
        spec = nt.params[name]
        if spec.type in MODEL_PARAM_TYPES and spec.type not in \
                model_tags.TAGGABLE and model_tags.is_tag(value):
            # A vector space is one model; a tag moved without
            # recomputing would mix two (`mpa_corpus.model_tags`).
            problems.append(f"{n['node_id']}.{name}: an embedding model"
                            f" cannot be a tag ({value})")
        if spec.type in ("int", "float") and isinstance(value, (int, float)):
            if spec.minimum is not None and value < spec.minimum:
                problems.append(f"{n['node_id']}.{name}: below {spec.minimum}")
            if spec.maximum is not None and value > spec.maximum:
                problems.append(f"{n['node_id']}.{name}: above {spec.maximum}")
        if spec.type == "prompt" and isinstance(value, str) and value:
            problems.extend(_prompt_problems(n["node_id"], name, value, spec))
    return problems


def _facet_problems(proposed: dict, n: dict, nt) -> list[str]:
    """A facet declares "anything with a picture" and the TOPOLOGY names
    the type. Two ways for that to go wrong, and both of them would
    otherwise be a step that quietly does nothing:

      * nothing upstream produces a picture — the step selects no
        items, forever, and reports no backlog while doing it;
      * SEVERAL types do. A step works on one type, `step_results` is
        keyed by (kind, id), and figure ids and item ids both start at
        1 — resolving that silently would settle one type's items
        against the other's. Two types mean two nodes.
    """
    from mpa_corpus import work
    reaching = work.upstream_item_types(proposed, n)
    if not reaching:
        return [f"{n['node_id']}: {nt.kind} works on items that have a "
                f"picture, and nothing upstream produces one"]
    if len(reaching) > 1:
        return [f"{n['node_id']}: {nt.kind} is fed "
                + " and ".join(sorted(reaching))
                + " — one step works on one type, so this needs one node"
                  " per type"]
    return []


def _edge_problems(proposed: dict, e: dict, known: set[str]) -> list[str]:
    """What `validate` finds wrong with one edge."""
    from mpa_corpus import work
    graph_nodes = proposed["nodes"]
    problems: list[str] = []
    if e["from_node"] not in known or e["to_node"] not in known:
        return [f"edge to a node that does not exist: "
                f"{e['from_node']} -> {e['to_node']}"]
    src = next(n for n in graph_nodes if n["node_id"] == e["from_node"])
    try:
        ports = node_types.outputs_of(src["kind"], src.get("params") or {})
    except KeyError:
        return problems
    if e["from_port"] not in ports:
        problems.append(f"{e['from_node']}: unknown port {e['from_port']!r}")

    # What travels the edge has to be something the far end can read. Same
    # type, or across a parent/child boundary the derivation knows how to
    # cross; two types on different branches have no relation to follow and
    # the edge would deliver nothing, forever, without an error anywhere.
    dst = next(n for n in graph_nodes if n["node_id"] == e["to_node"])
    try:
        src_type = node_types.get(src["kind"])
        dst_type = node_types.get(dst["kind"])   # both ends have to be known
    except KeyError:
        return problems

    # The same question the `from_port` check asks, at the far end. It was
    # not worth asking while every kind had one in-port and every edge
    # named it; a projection has two, and an edge landing on neither is a
    # candidate text nothing publishes or a set of items nothing knows the
    # type of — both of which look exactly like a step with an empty
    # backlog.
    if not node_types.lands_on(dst_type, e.get("to_port")):
        problems.append(
            f"{dst['node_id']}: unknown port {(e.get('to_port') or 'in')!r}"
            f" — {dst_type.kind} reads {', '.join(dst_type.inputs)}")
    produced = work.item_type(proposed, src)
    if src_type.output_type and src_type.output_type not in node_types.FACETS:
        produced = src_type.output_type
    # `ANY_VISUAL` is a facet, so the far end's type comes from the graph.
    # The rule itself is the ordinary one: an edge has to connect types on
    # one branch, and an edge from `store.item` into a describe step
    # is a page feeding a figure step — the established wiring that carries
    # the GROUNDING (`Ctx.statement_step`) rather than the items. Checking the
    # facet directly instead would refuse it, which is how this rule was
    # first written and what the export of the standard pipeline caught.
    wanted = work.item_type(proposed, dst)
    if not content.connectable(produced, wanted):
        problems.append(
            f"{e['from_node']} -> {e['to_node']}: {produced} cannot feed "
            f"{wanted} — neither contains the other")
    return problems


def _unwired_outcome_problems(graph_nodes: list[dict],
                              edges: list[dict]) -> list[str]:
    """An outcome the user DECLARED and wired nowhere is the failure mode this
    design exists to avoid: items would vanish into it without a trace.

    The residual port is a different case and is simply allowed — not even
    worth a warning. "Everything my rules did not name" is where a graph
    ENDS: a corpus of CSV and TeX files that no branch analyses is not a
    mistake, and the seeded router carries an open residual from its first
    day, so a warning on it says only that the graph is the graph.
    """
    problems: list[str] = []
    wired = {(e["from_node"], e["from_port"]) for e in edges}
    for n in graph_nodes:
        try:
            nt = node_types.get(n["kind"])
        except KeyError:
            continue
        if not nt.dynamic_outputs:
            continue
        for port in node_types.outputs_of(n["kind"], n.get("params") or {}):
            if port in ("error",) or port in nt.outputs:
                continue
            if (n["node_id"], port) not in wired:
                problems.append(f"{n['node_id']}: outcome {port!r} leads nowhere")
    return problems


def problem_nodes(problems: list[str], graph_nodes: list[dict]) -> list[dict]:
    """Each problem `validate` found, with the node it is ABOUT — so the card
    that is wrong can say so, instead of one sentence in a banner over forty
    cards.

    Read off the message, because `validate` writes every node-bound problem
    the same way: it opens on the node id, followed by `:` (the node), `.`
    (one of its parameters) or ` -> ` (an edge leaving it — the far end is
    named too, since an edge that cannot deliver is the problem of both). A
    message that names no node (a cycle, a duplicate id) belongs to the graph
    and comes back with `node_id` None.
    """
    ids = sorted({str(n["node_id"]) for n in graph_nodes}, key=len, reverse=True)
    out: list[dict] = []
    for message in problems:
        located = False
        for node_id in ids:
            if not message.startswith(node_id):
                continue
            rest = message[len(node_id):]
            if rest.startswith((":", ".")):
                out.append({"node_id": node_id, "message": message})
                located = True
            elif rest.startswith(" -> "):
                out.append({"node_id": node_id, "message": message})
                far = rest[4:]
                for other in ids:
                    if far.startswith(other) and far[len(other):].startswith(":"):
                        out.append({"node_id": other, "message": message})
                        break
                located = True
            if located:
                break
        if not located:
            out.append({"node_id": None, "message": message})
    return out


#: Which projection publishes which kind of derivation. A candidate text waits
#: for `store.item`, attributes for `store.attributes` — and a step that writes
#: one with neither of them downstream has computed something nobody will ever
#: read.
#:
#: `W_STATEMENT` is deliberately absent. It used to map to `store.figure`, back
#: when a description was a different kind of fact from a page's reading; now a
#: step that offers a candidate text says `W_TEXT`, and what is left under
#: `W_STATEMENT` is what is MEANT never to be published — the crosscheck's
#: independent probe, the raw structure read.
_PUBLISHED_BY = {
    node_types.W_TEXT: "store.item",
    node_types.W_ATTRIBUTES: "store.attributes",
}


#: The one kind of derivation a graph may hold several of and publish one:
#: the text versions. Everything else has one writer per item and a second one
#: that reaches no projection is waste, not a spare.
W_FALLBACK_OK = node_types.W_TEXT


def _field_problems(graph_nodes: list[dict]) -> list[str]:
    """What is wrong with the fields this graph declares, asks for and derives.

    Three tables, three owners, and this is where they are held against each
    other. Strict about what would otherwise fail out of sight, permissive
    about everything else — a half-filled row is a draft, and both parsers skip
    one.

      * a **declaration** on a step that does not own one. Only the projection
        does (`NodeType.declares_fields`); a `fields` list anywhere else would
        put a name and a type on the canvas that nothing reads.
      * a **type** nobody knows, on either table. It falls back to `string`,
        and the field then answers no comparison and shows no range with
        nothing said.
      * an **ask** for a field nothing declares. The value is stated and
        stored and has no name, no type and nowhere to be seen — the same
        "declare, then say" the plugin contract enforces at its door.
      * an ask whose **type or vocabulary disagrees** with the declaration.
        The two are copies on purpose (`fields.Ask` says why the fingerprint
        forbids sharing them), so this is the check that keeps them copies: a
        model told to answer a list for something declared scalar, or told to
        pick from a group that labels nothing.
      * a **derivation** naming an op nobody knows, or writing a field nothing
        declares.
    """
    from mpa_corpus import fields as catalog

    problems: list[str] = []
    declared = _declared_fields(graph_nodes, problems)

    # Built-ins and plugins are declared outside any graph, and an ask may name
    # one — `mpa_no` off a report is a perfectly good question.
    known = {**catalog.FIELDS, **declared}
    for n in graph_nodes:
        node_id = n["node_id"]
        rows = (n.get("params") or {}).get("ask")
        problems.extend(_ask_problems(node_id, rows, known))

        # Found by the parameter's TYPE, so a plugin that contributes a
        # derivation may spell its parameter however it likes.
        problems.extend(_derivation_problems(n, known))
    return problems


def _declared_fields(graph_nodes: list[dict], problems: list[str]) -> dict:
    """The fields this graph's projections declare, by id; what is wrong with
    a declaration goes onto `problems` (`_field_problems`)."""
    from mpa_corpus import fields as catalog

    declared: dict[str, catalog.Field] = {}
    for n in graph_nodes:
        rows = (n.get("params") or {}).get("fields")
        if not rows:
            continue
        node_id = n["node_id"]
        try:
            nt = node_types.get(n["kind"])
        except KeyError:
            continue
        if not nt.declares_fields:
            problems.append(
                f"{node_id}: declares fields and is not the projection — the"
                f" declaration belongs to the step that decides which value is"
                f" live")
            continue
        parsed = {f.id: f for f in catalog.from_rows(rows, node_id)}
        for row in rows:
            if not isinstance(row, dict):
                continue
            field_id = str(row.get("id") or "").strip().lower()
            if not field_id:
                continue
            if field_id not in parsed:
                problems.append(
                    f"{node_id}: {field_id!r} is not a usable field id — bare,"
                    f" lowercase, no slash (the namespace is the host's)")
                continue
            kind = str(row.get("type") or "string").strip().lower()
            if kind and kind not in catalog.FIELD_TYPES:
                problems.append(
                    f"{node_id}.{field_id}: unknown field type {kind!r}"
                    f" ({', '.join(catalog.FIELD_TYPES)})")
        declared.update(parsed)
    return declared


def _ask_problems(node_id: str, rows, known: dict) -> list[str]:
    """What is wrong with one node's asks, held against the `known` fields."""
    from mpa_corpus import fields as catalog

    problems: list[str] = []
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        field_id = str(row.get("field") or "").strip().lower()
        if not field_id:
            continue
        kind = str(row.get("type") or "string").strip().lower()
        if kind and kind not in catalog.FIELD_TYPES:
            problems.append(
                f"{node_id}.{field_id}: unknown field type {kind!r}"
                f" ({', '.join(catalog.FIELD_TYPES)})")
        f = known.get(field_id)
        if f is None:
            problems.append(
                f"{node_id}: asks for {field_id!r}, which nothing declares"
                f" — the value would be stored with no name, no type and"
                f" nowhere to be seen")
            continue
        if kind and kind != f.type:
            problems.append(
                f"{node_id}.{field_id}: asked as {kind!r} and declared as"
                f" {f.type!r} — one fact has one type")
        spec = str(row.get("vocabulary") or "").strip()
        if spec and f.vocabulary and spec != f.vocabulary:
            problems.append(
                f"{node_id}.{field_id}: asks from {spec!r} and is labelled"
                f" by {f.vocabulary!r} — a model would answer values the"
                f" facet cannot name")
    return problems


def _derivation_problems(n: dict, known: dict) -> list[str]:
    """What is wrong with one node's derivations, held against the `known`
    fields."""
    from mpa_corpus.executors import attributes as ops

    problems: list[str] = []
    for row in _rows_of_type(n, "derivations"):
        target = str(row.get("to") or "").strip().lower()
        if not target:
            continue
        op = str(row.get("op") or "copy").strip().lower()
        if op not in ops.DERIVE_OPS:
            problems.append(
                f"{n['node_id']}.{target}: unknown derivation {op!r}"
                f" ({', '.join(ops.DERIVE_OPS)})")
        if target not in known:
            problems.append(
                f"{n['node_id']}: derives {target!r}, which nothing declares")
    return problems


def _rows_of_type(node: dict, param_type: str) -> list[dict]:
    """The rows of this node's list-shaped parameter of the given TYPE.

    By type and not by name, because what a table MEANS is the catalogue's to
    say: a plugin may spell its derivation parameter however it likes, and two
    different kinds may spell two different tables the same."""
    try:
        nt = node_types.get(node["kind"])
    except KeyError:
        return []
    params = node.get("params") or {}
    out = []
    for name, spec in nt.params.items():
        if spec.type != param_type:
            continue
        out += [row for row in (params.get(name) or ()) if isinstance(row, dict)]
    return out


def _writes_kind(node: dict, what: str) -> bool:
    try:
        return any(w.what == what for w in node_types.get(node["kind"]).writes)
    except KeyError:
        return False


def _downstream(node_id: str, edges: list[dict]) -> set[str]:
    """Every node reachable from this one, following the edges forward."""
    out: set[str] = set()
    frontier = [node_id]
    while frontier:
        current = frontier.pop()
        for e in edges:
            if e["from_node"] == current and e["to_node"] not in out:
                out.add(e["to_node"])
                frontier.append(e["to_node"])
    return out


def _aspect_gaps(proposed: dict, node: dict, nt, node_id: str) -> list[dict]:
    """Aspects this node can run for that its inputs cannot deliver.

    See the call site for why the ports answer this and nothing new has to be
    declared. Returns one entry per port at fault, naming the aspects — a step
    gated `{text, figures}` whose subject only covers `figures` is half broken,
    and saying which half is the whole use of the message.
    """
    from mpa_corpus import aspects as aspect_gates

    gate = aspect_gates.gates(proposed["nodes"], proposed["edges"]).get(node_id)
    if gate == aspect_gates.ALWAYS or not gate:
        # ALWAYS is covered by definition: its producers inherit ALWAYS from it,
        # which is exactly what the absorbing union is for. An empty gate runs
        # for nothing and is reported as dead work elsewhere.
        return []
    all_gates = aspect_gates.gates(proposed["nodes"], proposed["edges"])
    by_port: dict[str, list[str]] = {}
    for e in proposed["edges"]:
        if e["to_node"] != node_id:
            continue
        by_port.setdefault(e.get("to_port") or "in", []).append(e["from_node"])

    out: list[dict] = []
    for port, sources in by_port.items():
        covers = [all_gates.get(s) for s in sources]
        # `in` on a kind with exactly one in-port is the OLD SPELLING of that
        # port and is accepted everywhere else (`work._through`), including by
        # the seed, which wires `text.compose` that way. Read literally it made
        # this check treat every reading edge as a conjunction and warn about the
        # seeded graph — which is how a warning becomes something nobody reads.
        resolved = port
        if port not in nt.inputs and len(nt.inputs) == 1:
            resolved = nt.inputs[0]
        if resolved == node_types.P_TEXT:
            # One is enough.
            missing = sorted(
                a for a in gate
                if not any(c == aspect_gates.ALWAYS or a in (c or ())
                           for c in covers))
        else:
            # Every one of them.
            missing = sorted(
                a for a in gate
                if any(not (c == aspect_gates.ALWAYS or a in (c or ()))
                       for c in covers))
        if missing:
            out.append({"node_id": node_id, "code": "aspect_uncovered",
                        "detail": {"port": port, "aspects": missing}})
    return out


def shows_a_model_images(kind: str) -> bool:
    """Does this kind hand a model a picture — a page, a crop, a photograph?

    Read off the declaration, never a list of kinds: a step that does says so
    by the type of its model parameter (`vision_model`), built in or
    contributed (`pdf:blocks_vlm`, `vision.describe`, `vision.analyze`). A model
    TAG in that parameter is still a vision model."""
    try:
        nt = node_types.get(kind)
    except KeyError:
        return False
    return any(p.type == "vision_model" for p in nt.params.values())


def vision_at(graph_nodes: list[dict], edges: list[dict],
              level: str | None = None) -> list[str]:
    """The steps that show a model images for files analysed at `level` —
    which, for the lowest level, must be none (2026-11-03, "At the lowest
    level no model looks at an image"): its own description says "no vision
    model, no vector", and a graph that broke that promise did so silently, by
    a step nobody had capped inheriting from a projection that runs at every
    level.

    By the gates the scheduler uses (`aspects.gates`), so an unannotated step
    that inherits a level counts, and a step whose gate is ALWAYS counts at
    every level. A demand (`mpa_corpus.demand`) is not a level: it asks for one
    thing, whatever the file's scope."""
    from mpa_corpus import aspects
    level = level or TIER_MINIMAL
    gates = aspects.gates(graph_nodes, edges)
    return [n["node_id"] for n in graph_nodes
            if shows_a_model_images(n["kind"])
            and aspects.wants(gates.get(n["node_id"]), {level})]


def warnings(graph_nodes: list[dict], edges: list[dict],
             lowest_level: str | None = None) -> list[dict]:
    """Where this graph computes something nobody reads, or spends where its
    levels say it does not. Advisory, always.

    `lowest_level` is the installation's cheapest level (`aspects
    .configured_levels`), the seed's `minimal` when the caller does not know
    it: a vision step that runs there is `vision_at_lowest_level`.

    A problem (`validate`) is a graph that cannot work. A warning is a graph
    that works and wastes — and the wasting is silent by construction, which is
    what makes it worth a line on the canvas. Every step here records its
    outcome, finishes, reports no backlog, and produces a row that no retrieval
    arm, no citation and no projection will ever ask for.

    Each entry is {node_id, code, detail}: the interface renders the code and
    shows the detail, so a new warning needs no new endpoint.
    """
    found: list[dict] = []
    proposed = {"nodes": graph_nodes, "edges": edges}
    by_id = {n["node_id"]: n for n in graph_nodes}
    kinds_after: dict[str, set[str]] = {}
    for n in graph_nodes:
        reachable = _downstream(n["node_id"], edges)
        kinds_after[n["node_id"]] = {
            by_id[m]["kind"] for m in reachable if m in by_id}

    arriving = {(e["to_node"], e.get("to_port") or "in") for e in edges}
    for n in graph_nodes:
        try:
            nt = node_types.get(n["kind"])
        except KeyError:
            continue
        found.extend(_node_warnings(proposed, n, nt, arriving, kinds_after))

    found.extend(_subdivision_warnings(graph_nodes, edges))
    # A vision model at the lowest level, which promises none.
    lowest = lowest_level or TIER_MINIMAL
    for node_id in vision_at(graph_nodes, edges, lowest):
        found.append({"node_id": node_id, "code": "vision_at_lowest_level",
                      "detail": {"level": lowest}})
    return found


def _node_warnings(proposed: dict, n: dict, nt, arriving: set,
                   kinds_after: dict[str, set[str]]) -> list[dict]:
    """What `warnings` says about one node of a known kind."""
    edges = proposed["edges"]
    node_id = n["node_id"]
    found: list[dict] = []

    # An IN-port with nothing on it, for the kinds that have more than
    # one. A step missing its subject does not know what it would be
    # working on, and a pairing step missing either half has nothing to
    # pair — both of which are, on the canvas, a step sitting at 0 %. A
    # warning rather than a problem because a graph is drawn one edge at a
    # time and must stay saveable half-wired.
    #
    # `text` is not among them except where a kind says it is
    # (`nodes.required_inputs`): a step with no reading wired reads the
    # nearest one upstream, which is what every graph drawn before the port
    # existed does.
    if len(nt.inputs) > 1:
        for port in node_types.required_inputs(nt):
            if (node_id, port) not in arriving:
                found.append({"node_id": node_id, "code": "port_unwired",
                              "detail": {"port": port}})

    # A step that can run for an aspect its INPUT cannot.
    #
    # An aspect annotation is a cap (`mpa_corpus.aspects`), and a cap in the
    # wrong place strands a step silently: put `vlm-text` on the baseline
    # text arm and a file granted only `text` reaches `text.compose` with no
    # arm at all, and the projection publishes the empty string. Nothing
    # errors — compose does not wait, it takes the nearest reading that has
    # something to say, and there is none.
    #
    # The rule needs no new declaration, because the PORTS already carry it:
    #
    #   * `text` is an ALTERNATIVE. A reading is the text of one item under
    #     one step's key, several stand side by side, and every reader
    #     resolves them by precedence — so ONE covering producer is enough.
    #   * `in`/`items` is a CONJUNCTION. Whoever brings the subject brings
    #     it, or there is no subject — so EVERY producer must cover.
    #
    # A warning and not a problem, for the reason the unwired port above is
    # one: a graph is drawn one edge at a time and has to stay saveable
    # half-wired. The detail names the aspect, because "which files would go
    # quiet" is the question a person actually has.
    found.extend(_aspect_gaps(proposed, n, nt, node_id))

    found.extend(_write_warnings(proposed, n, nt, kinds_after))

    # Items nothing reads: a producer at the end of a line. The rows are
    # written, the projection makes them findable — and every analysis the
    # graph could have run over them is missing.
    if nt.output_type and nt.output_type != nt.input_type:
        if not any(e["from_node"] == node_id for e in edges):
            found.append({"node_id": node_id, "code": "items_unused",
                          "detail": {"item_type": nt.output_type}})

    # A decision nobody acts on: a gate or a router with nothing after it.
    if not nt.writes and len(nt.outputs) > 1 and nt.completion != node_types.C_NONE:
        if not any(e["from_node"] == node_id for e in edges):
            found.append({"node_id": node_id, "code": "decision_unused",
                          "detail": {}})
    return found


def _write_warnings(proposed: dict, n: dict, nt,
                    kinds_after: dict[str, set[str]]) -> list[dict]:
    """What `warnings` says about what one node writes."""
    from mpa_corpus import work

    graph_nodes = proposed["nodes"]
    node_id = n["node_id"]
    found: list[dict] = []
    for write in nt.writes:
        # Vectors over a type no retrieval arm reaches.
        #
        # Only for the POLYMORPHIC embedding kinds, because only there does
        # the item type decide which table the vectors land in and whether
        # anything reads it. `embed.evidence` works per document and
        # embeds evidence units — its item type is `mpa/file`, which is not
        # a passage and never was; asking this question of it produces a
        # warning about the one arm that has always been read.
        if (write.what in (node_types.W_VECTORS,
                           node_types.W_VISUAL_VECTORS)
                and node_types.is_polymorphic(n["kind"])):
            # Asked of the types that ANSWER this node's facet, which is
            # the same question the derivation asks when it decides what
            # the step embeds.
            #
            # Not of the resolved type: the item facet skips an
            # unindexable type (`content.is_indexed_item`), so a step above
            # nothing but layout blocks resolves to the FALLBACK — a
            # registered type of the right shape that says nothing about
            # this graph and is retrievable, and the warning would go quiet
            # exactly where it is needed. An empty list is that case and
            # warns.
            #
            # And not of everything fed in, which is what this asked until
            # the Advanced 2 graph was run through it: blocks reach the
            # page embedding through the composition and the projection,
            # no arm reads a block, and the step embeds PAGES — the
            # unindexable type it was warned about is precisely the one the
            # facet was taught to walk past.
            answering = work.upstream_item_types(proposed, n)
            if not any(content.retrievable(t) for t in answering):
                found.append(
                    {"node_id": node_id, "code": "unread_vectors",
                     "detail": {"item_type": answering[0] if answering
                                else work.facet_fallback(
                                    node_types.facet_of(n["kind"]))}})

        if write.tier != node_types.T_DERIVED:
            # The rest of this is about a DERIVATION waiting for a
            # publisher. A vector is read where it lies, so the question
            # above is the only one it has.
            continue

        # Written for a projection that is not in the graph.
        #
        # With one exception, and it is the seeded pipeline's own shape: a
        # graph may hold SEVERAL text versions on purpose and project
        # exactly one — the others stay as reference and fallback, which is
        # what the card's "Rückfallfassung" badge has always said. So the
        # warning is about a text version nothing projects AT ALL, not
        # about the one that lost.
        publisher = _PUBLISHED_BY.get(write.what)
        if (publisher and write.what == W_FALLBACK_OK
                and any(publisher in kinds_after[m["node_id"]]
                        for m in graph_nodes
                        if _writes_kind(m, write.what))):
            continue
        if publisher and publisher not in kinds_after[node_id]:
            # The crosscheck's own description is probe material and is
            # never projected on purpose — saying so here would train
            # people to ignore the warning.
            if n["kind"] != "llm.crosscheck":
                found.append({"node_id": node_id, "code": "never_projected",
                              "detail": {"writes": write.what,
                                         "needs": publisher}})
    return found


def _subdivision_warnings(graph_nodes: list[dict],
                          edges: list[dict]) -> list[dict]:
    # Two ways of dividing the same file. `items.make` refuses this outright at
    # the moment a file would get its second subdivision, because the damage is
    # silent — both types are indexable and hang off the file, so a search
    # offers the same passage twice, once per type. Here it is a warning and
    # not a problem, for one reason: two producers on different branches of a
    # `route.file` are correct, and the graph cannot tell those apart from two
    # on the same branch without knowing what the files are.
    #
    # The catalogue's own page ingest is the producer this cannot see at all —
    # it is not a node, so a graph that divides a PDF its own way looks fine
    # here and is refused at run time. That is an argument about where the page
    # ingest belongs, not about this warning.
    found: list[dict] = []
    for node_id, produced, rivals in _rival_subdivisions(graph_nodes):
        others = sorted(t for rival, t in rivals
                        if not _routed_apart(graph_nodes, edges, node_id, rival))
        if not others:
            continue
        found.append({"node_id": node_id, "code": "two_subdivisions",
                      "detail": {"item_type": produced,
                                 "others": ", ".join(others)}})
    return found


def _dividers(graph_nodes: list[dict]) -> list[tuple[str, str]]:
    """(node_id, part type) for every node in this graph that divides a file."""
    out = []
    for n in graph_nodes:
        if n["kind"] not in node_types.NODE_TYPES:
            continue
        produced = node_types.get(n["kind"]).output_type or ""
        if content.is_part(produced):
            out.append((n["node_id"], produced))
    return out


def _rival_subdivisions(graph_nodes: list[dict]):
    """Each divider that has at least one rival, with the rivals themselves.

    Empty when the graph divides files exactly one way. The rivals come back as
    (node_id, part type) and not as a set of types, because whether two of them
    are really rivals is a question about the two NODES — where they sit
    relative to a `route.file` — and not about what they produce."""
    dividers = _dividers(graph_nodes)
    kinds = {t for _, t in dividers}
    if len(kinds) < 2:
        return
    for node_id, produced in dividers:
        rivals = [(other, t) for other, t in dividers if t != produced]
        if rivals:
            yield node_id, produced, rivals


def _routed_apart(graph_nodes: list[dict], edges: list[dict],
                  one: str, other: str) -> bool:
    """Can these two nodes be proved never to see the same file?

    They can when a `route.file` upstream of both sends them down DIFFERENT
    outcomes. That node gives each file exactly one outcome — the first rule
    that matches it, or `other` — so a file that reaches one branch cannot
    reach the sibling, whatever the rules say. No rule is read here, and that
    is what makes it a proof rather than a guess.

    This is the whole reason a corpus may hold more than one kind of file. A
    graph with a PDF branch and a spreadsheet branch has two dividers by
    construction, and without this every such graph would carry a permanent
    warning about a collision that cannot occur — which is a warning nobody
    reads by the third time they see it.
    """
    mine = _routing_of(graph_nodes, edges, one)
    theirs = _routing_of(graph_nodes, edges, other)
    return any(port != theirs[router] for router, port in mine.items()
               if router in theirs)


def _routing_of(graph_nodes: list[dict], edges: list[dict],
                node_id: str) -> dict[str, str]:
    """{route.file node -> the outcome this node hangs off}, for every router
    above it. A node reached from two outcomes of one router is on neither
    branch exclusively and is left out: it sees both, so it proves nothing.

    The walk goes ON past a router. It used to stop there ("a router's own
    inputs say nothing about this"), which is true of the router's decision
    and false of the files: everything a router hands on came in through its
    own input, so a node on the `docx` branch of a router that hangs off the
    `other` branch of the first one is on BOTH branches. Stopping lost the
    outer one, and the default graph — PDFs and pictures split off first,
    office files split by a second router on what is left — warned on every
    divider that a file could be divided twice, which it cannot."""
    routers = {n["node_id"] for n in graph_nodes
               if n.get("kind") == "route.file"}
    incoming: dict[str, list[dict]] = {}
    for e in edges:
        incoming.setdefault(e["to_node"], []).append(e)
    found: dict[str, str] = {}
    ambiguous: set = set()
    seen = {node_id}
    frontier = [(node_id, None)]
    while frontier:
        nxt = []
        for current, _ in frontier:
            for e in incoming.get(current, ()):
                source, port = e["from_node"], e.get("from_port") or "out"
                if source in routers:
                    if found.get(source, port) != port:
                        ambiguous.add(source)
                    found.setdefault(source, port)
                    # …and on above it: what reaches the router is what it
                    # hands on, so the branches it hangs off are this node's.
                if source in seen:
                    continue
                seen.add(source)
                nxt.append((source, port))
        frontier = nxt
    for router in ambiguous:
        found.pop(router, None)
    return found


def _prompt_problems(node_id: str, name: str, value: str, spec) -> list[str]:
    """Placeholders in a prompt must be ones the runner actually fills, or the
    step dies at execution time with a KeyError on the first item."""
    import re
    # `{holdings}` is every prompt's (`mpa_corpus.holdings`).
    allowed = set(spec.placeholders) | {holdings.NAME}
    used = set(re.findall(r"(?<!\{)\{([a-z_][a-z0-9_]*)\}", value))
    unknown = sorted(used - allowed)
    if unknown:
        return [f"{node_id}.{name}: unknown placeholder(s) "
                f"{', '.join('{' + u + '}' for u in unknown)}"]
    return []


# --- Reading ------------------------------------------------------------------

def _pipeline_row(row) -> dict:
    try:
        raw = row["retrieval_params"]
        retrieval_params = json.loads(raw) if raw else None
        if not isinstance(retrieval_params, dict):
            retrieval_params = None
    except (KeyError, IndexError, ValueError):
        retrieval_params = None
    return {"id": row["id"], "name": row["name"],
            "description": row["description"], "retrieval": row["retrieval"],
            "retrieval_params": retrieval_params,
            "paused": bool(row["paused"]),
            "domain": _domain_of_row(row),
            "holdings": _holdings_of_row(row),
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _holdings_of_row(row) -> str:
    """The description the draft's keys were computed with (`save_graph`)."""
    try:
        return row["holdings"] or ""
    except (KeyError, IndexError):
        return ""


def _domain_of_pipeline(conn, pipeline_id: int) -> int | None:
    row = conn.execute("SELECT domain FROM pipelines WHERE id = ?",
                       (pipeline_id,)).fetchone()
    return _domain_of_row(row) if row is not None else None


def _domain_of_row(row) -> int | None:
    try:
        value = row["domain"]
    except (KeyError, IndexError):
        return None
    return None if value is None else int(value)


def graph_of(conn, pipeline_id: int) -> dict:
    """Nodes + edges of a pipeline, params decoded."""
    graph_nodes = []
    for r in conn.execute(
            "SELECT node_id, kind, label, params, pos_x, pos_y, step_key,"
            " aspects FROM pipeline_nodes WHERE pipeline_id = ?"
            " ORDER BY node_id",
            (pipeline_id,)):
        graph_nodes.append({
            "node_id": r["node_id"], "kind": r["kind"], "label": r["label"],
            "params": json.loads(r["params"] or "{}"),
            "pos_x": r["pos_x"], "pos_y": r["pos_y"], "step_key": r["step_key"],
            "aspects": json.loads(r["aspects"]) if r["aspects"] else None,
        })
    edges = [{"from_node": r["from_node"], "from_port": r["from_port"],
              "to_node": r["to_node"], "to_port": r["to_port"],
              "waypoints": json.loads(r["waypoints"] or "[]"),
              **({"precedence": int(r["precedence"])}
                 if r["precedence"] else {})}
             for r in conn.execute(
                 "SELECT from_node, from_port, to_node, to_port, waypoints,"
                 " precedence FROM pipeline_edges WHERE pipeline_id = ?"
                 # Ordered, because the order is READ. `work.statement_steps`
                 # resolves text precedence breadth-first and walks the edges in
                 # the order they arrive, so two producers the same distance from
                 # a merge were ranked by whatever the storage happened to return
                 # — stable enough in SQLite to look designed, undefined in
                 # Postgres. Which arm of an overlap wins the graph answers on
                 # purpose now (`precedence`, 2026-11-03); where it says nothing,
                 # it must at least answer the same way twice.
                 " ORDER BY to_node, to_port, from_node, from_port",
                 (pipeline_id,))]
    return {"nodes": graph_nodes, "edges": edges}


def get_pipeline(conn, pipeline_id: int | str | None) -> dict:
    """One pipeline with its graph; an unknown id falls back to the primary one,
    so a stale id in a request never fails."""
    ensure_seeded(conn)
    row = None
    if pipeline_id not in (None, "", 0):
        try:
            row = conn.execute("SELECT * FROM pipelines WHERE id = ?",
                               (int(pipeline_id),)).fetchone()
        except (TypeError, ValueError):
            row = None
    if row is None:
        return active_pipeline(conn)
    out = _pipeline_row(row)
    out.update(graph_of(conn, out["id"]))
    return out


def list_pipelines(conn) -> list[dict]:
    ensure_seeded(conn)
    out = []
    for r in conn.execute("SELECT * FROM pipelines ORDER BY id"):
        p = _pipeline_row(r)
        p.update(graph_of(conn, p["id"]))
        out.append(p)
    return out


def active_pipeline(conn, domain: int | None = None) -> dict:
    """The primary pipeline of a domain (`mpa_corpus.domains`). A domain with
    no pipeline of its own answers with the installation's."""
    ensure_seeded(conn)
    return active_pipeline_or_none(conn, domain) \
        or active_pipeline_or_none(conn)


def primary_id(conn, domain: int | None = None) -> int | None:
    """The id of a domain's primary pipeline: the one its setting names while
    that one is still the domain's, else the domain's oldest. None: the domain
    has no pipeline."""
    from mpa_corpus import domains
    raw = app_settings.get_setting(
        domains.setting_key("active_pipeline_id", domain), conn)
    same = ("domain IS NULL" if domain is None else "domain = ?")
    params: tuple = () if domain is None else (int(domain),)
    if raw:
        try:
            row = conn.execute(f"SELECT id FROM pipelines WHERE id = ? AND {same}",
                               (int(raw), *params)).fetchone()
        except ValueError:
            row = None
        if row is not None:
            return int(row["id"])
    row = conn.execute(f"SELECT id FROM pipelines WHERE {same} ORDER BY id"
                       " LIMIT 1", params).fetchone()
    return None if row is None else int(row["id"])


def active_pipeline_or_none(conn, domain: int | None = None) -> dict | None:
    """The primary pipeline if the instance has one — WITHOUT seeding.

    `active_pipeline` seeds, because everything that asks for a graph to work
    WITH wants one to exist. A READ path does not: since 2026-08-29 a search
    asks the primary pipeline which fields the corpus declares, and it asks on
    every request. Seeding out of that would make a search a write, and it
    would draw a default graph over a database that deliberately has none — a
    corpus with no pipeline declares no facts, which is the true answer rather
    than a reason to invent a pipeline.
    """
    pipeline_id = primary_id(conn, domain)
    if pipeline_id is None:
        return None
    row = conn.execute("SELECT * FROM pipelines WHERE id = ?",
                       (pipeline_id,)).fetchone()
    if row is None:
        return None
    out = _pipeline_row(row)
    out.update(graph_of(conn, out["id"]))
    return out


def active_projection_steps(conn, kind: str = "store.item",
                            domain: int | None = None) -> list[str]:
    """The step keys the PRIMARY pipeline publishes under, read straight off
    the node rows.

    The default data state of a read that names none — the live corpus. It does
    not go through `active_pipeline()` because that seeds and assembles the
    whole graph, and this is asked once per search; what it needs is two
    columns of one table. The primary-pipeline rule is the same one
    (`app_settings.active_pipeline_id`, else the oldest pipeline), per domain
    (`primary_id`).
    """
    pipeline_id = primary_id(conn, domain)
    if pipeline_id is None and domain is not None:
        pipeline_id = primary_id(conn)
    if pipeline_id is None:
        return []
    return [r["step_key"] for r in conn.execute(
        "SELECT step_key FROM pipeline_nodes WHERE pipeline_id = ?"
        " AND kind = ? AND step_key != ''", (pipeline_id, kind))]


def nodes_of_kind(pipeline: dict, kind: str) -> list[dict]:
    return [n for n in pipeline["nodes"] if n["kind"] == kind]


def first_model(pipeline: dict, kind: str, default: str = "") -> str:
    """Model of the first node of a kind — the compatibility bridge for callers
    that still think in terms of one VLM/metadata/embedding model."""
    for n in pipeline["nodes"]:
        if n["kind"] == kind:
            params = node_types.effective_params(n["kind"], n["params"])
            return model_tags.resolve(params.get("model")) or default
    return default


#: Parameter types whose value is a model name (see nodes.Param).
MODEL_PARAM_TYPES = ("model", "embed_model", "vision_model")


def first_visual_model(pipeline: dict, default: str = "") -> str:
    """The model of the first step that reads a PART as a picture.

    What a display means by "the VLM model", asked of the declarations: the
    step spends a model (`model_param`), reads the file's bytes
    (`reads_source`), and works on something the corpus can draw
    (`ContentType.visual`). It used to be `first_model(pipeline,
    "vlm.page_transcribe")` — a kind name, for a step that is a plugin's since
    2026-08-24 and carries whatever id the deployment registered that plugin
    under.

    A display slot and nothing more: which model a RUN spent is pinned per
    step, and no retrieval path reads this."""
    from mpa_corpus import work

    for n in pipeline["nodes"]:
        try:
            nt = node_types.get(n["kind"])
        except KeyError:
            continue
        if not (nt.model_param and nt.reads_source):
            continue
        if not content.is_visual(work.item_type(pipeline, n)):
            continue
        params = node_types.effective_params(n["kind"], n["params"])
        return model_tags.resolve(params.get(nt.model_param)) or default
    return default


#: The kinds that embed an item, and which vector family each writes.
#: Which node kinds write a set of item vectors, and into which slot of a
#: channel. `embed.evidence` is in here since 2026-08-25: its vectors went into
#: a table of their own until then, so the retrieval reached them through a
#: config key and an arm wired by hand rather than through a declared channel.
_VECTOR_KINDS = {"store.item": "vector_step",
                 "embed.evidence": "vector_step",
                 "embed.visual": "visual_step"}
#: What a node has to DECLARE it writes (`nodes.writes_of`) for its slot to
#: be a channel at all — the same declaration the card reads for its badge.
_VECTOR_WRITES = {"vector_step": node_types.W_VECTORS,
                  "visual_step": node_types.W_VISUAL_VECTORS}


def picture_sources(pipeline: dict) -> list[dict]:
    """Every set of PICTURES this graph produces, one entry per (type, maker).

    The question behind it is "show me the graphics of this report", and until
    now it had one answer, `graphics.detect` — the step that cuts crops out of
    a PDF page. A corpus whose pictures come from a plugin (a photograph that
    IS its file, a frame out of a recording) answered that question with
    nothing at all: the pictures were there, described, embedded and findable
    as passages, and the one tool for browsing a report's graphics could not
    see them.

    A node belongs here when what it MAKES has a picture — `visual` on the
    content type, the same declaration the vision steps select on
    (`nodes.ANY_VISUAL`). Never a list of kinds: the point is that a kind
    nobody here has heard of qualifies by what it produces.

    `source_step` is the maker, for the reason it is in `vector_channels`: two
    producers of one type in a graph are two disjoint sets of items, and a
    reader that ignores the difference offers one branch's pictures as the
    other's.
    """
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for node in pipeline.get("nodes") or []:
        try:
            nt = node_types.get(node.get("kind") or "")
        except KeyError:            # a kind this build no longer knows
            continue
        produced = nt.output_type
        if not produced or not content.known(produced):
            continue
        # A SUBJECT and not merely something drawable. A page is drawable
        # since the facet was split (2026-08-24), and "show me the graphics
        # from report X" must not answer with its forty pages.
        if not content.is_described(produced):
            continue
        key = (produced, node.get("step_key") or "")
        if key in seen:
            continue
        seen.add(key)
        out.append({"item_type": produced, "source_step": key[1],
                    "node_id": node.get("node_id") or ""})
    return out


def vector_channels(pipeline: dict) -> list[dict]:
    """Every set of ITEM vectors this graph computes, one entry per type.

    A read path used to ask "which step embeds the figures?" and got one
    answer, because there was one kind of picture. There are two now — a crop
    out of a PDF page and a file that IS a picture — and there will be more,
    so the question has an answer per TYPE and the shape of it is a list.

    An entry names four things, and the fourth is the one that is easy to
    forget: `source_step`, the step that MADE the items. Two detections in one
    graph produce two disjoint sets of items, both in `items`, both of the same
    type — a matrix keyed only by the embedding step would rank one branch's
    pictures into the other's answers. It is not asked of every type: a file's
    SUBDIVISION is shared by every graph that wants it (`items` guarantee 4),
    which `ItemStorage.step_column` is where it says so.

    Every type is in here on the same footing — the crops, and since 2026-08-24
    the pages too. Both were exceptions once, for the same reason: a table of
    their own. A crop's entry carried a `legacy` flag and every reader of the
    channels had a branch for it; a page had no entry at all and was a
    retrieval arm of its own, wired by name.
    """
    from mpa_corpus import work

    channels: dict[tuple[str, str], dict] = {}
    for node in pipeline.get("nodes") or []:
        slot = _VECTOR_KINDS.get(node.get("kind") or "")
        if slot is None:
            continue
        # A projection with its vector half off MAKES no vector (2026-09-28:
        # the Text-RAG graph publishes its pages text-only and embeds the
        # passages below them), and a channel over vectors nobody makes is a
        # lie every reader has to catch at run time — the dense arms by
        # loading an empty matrix, the warm-up by waking an embedder for
        # nothing. Asked of the declaration the card already reads
        # (`nodes.writes_of`), so the canvas and the retrieval cannot disagree.
        made = {w.what for w in node_types.writes_of(node["kind"],
                                                     node.get("params") or {})}
        if _VECTOR_WRITES[slot] not in made:
            continue
        item_type = work.item_type(pipeline, node)
        if content.is_item(item_type):
            # BY TYPE. Without it the walk answers with the nearest producer of
            # ANYTHING, and the standard graph stopped having only one on
            # 2026-08-24: from the figure projection the priming edge leads
            # past the page reader to the DIVIDER, which makes pages. Every
            # crop channel then named a source step under which no crop exists,
            # and `_load_matrix` filters the items by it — so the dense arm for
            # pictures and the neighbours of a picture's vector were both empty,
            # on a corpus with the crops sitting right there. The scope of a
            # step has asked by type since 2026-08-25 (`_produced_by`); this
            # was the same walk, left loose in the two places that are about
            # vectors.
            source_node = work.item_source_node(pipeline, node["node_id"],
                                                item_type)
        else:
            # A step that works over a FILE and embeds what was made INSIDE it
            # — `embed.evidence`. Its own type is `mpa/file`, which is not an
            # item and holds no vectors; the type it embeds is the one the
            # maker above it declares, so the type cannot be named until the
            # maker is found. Asked structurally rather than by node name: the
            # day a second such step exists, it is already answered.
            source_node = work.item_source_node(pipeline, node["node_id"])
            try:
                made = (node_types.get(source_node["kind"]).output_type
                        if source_node else "")
            except KeyError:
                made = ""
            if made and content.is_item(made):
                item_type = made
        source = (source_node["step_key"] if source_node else "")
        entry = channels.setdefault(
            (item_type, source),
            {"item_type": item_type, "source_step": source,
             "vector_step": "", "visual_step": ""})
        entry[slot] = node.get("step_key") or ""
    return [c for c in channels.values()
            if c["source_step"] and (c["vector_step"] or c["visual_step"])]


def projection_steps(pipeline: dict) -> list[str]:
    """Every step this graph PUBLISHES text under — what a data state scopes a
    keyword search by, the way `vector_channels` scopes the dense arms.

    Here beside the channels because the two are read together and by the same
    callers (`backend.data.configs`, `runs._pin`); the answer itself is
    `work.projection_steps`, which is where the graph questions live."""
    from mpa_corpus import work
    return work.projection_steps(pipeline)


def attribute_projection_steps(pipeline: dict) -> list[str]:
    """The same for what is KNOWN about a file — whose rows in
    `file_field_values` a filter on a field reads."""
    from mpa_corpus import work
    return work.attribute_projection_steps(pipeline)


def models_in_use(conn) -> set[str]:
    """Every model a pipeline step names — what the tool actually works with,
    as opposed to what the Ollama store happens to hold.

    The model pickers sort by this (the host's model picker): a catalog of
    twenty tags is a list to search, while "the four this tool runs on, then
    the rest" is a list to pick from."""
    out: set[str] = set()
    for pipeline in list_pipelines(conn):
        for node in pipeline["nodes"]:
            try:
                spec = node_types.get(node["kind"])
            except KeyError:      # a kind this build no longer knows
                continue
            params = node_types.effective_params(node["kind"], node["params"])
            for name, param in spec.params.items():
                if param.type in MODEL_PARAM_TYPES and params.get(name):
                    out.add(str(model_tags.resolve(params[name])))
        # Query-time models (the rerankers) are pipeline settings, not nodes —
        # they belong to "what the tool runs on" all the same.
        rp = pipeline.get("retrieval_params") or {}
        for key in ("reranker_model", "vl_reranker_model"):
            if rp.get(key):
                out.add(str(rp[key]))
    return out



def save_graph(conn, pipeline_id: int, graph_nodes: list[dict],
               edges: list[dict]) -> dict:
    """Replace the DRAFT graph of a pipeline. Recomputes every fingerprint;
    results whose step disappears are NOT deleted here — `gc()` does that, and
    only when no pipeline and no run references them any more.

    It computes nothing and it interrupts nothing. Until 0059 this closed the
    open run as `superseded` whenever the edit re-keyed a step, because the run
    had no graph of its own and the edit really did take its work basis away. A
    run carries its version now: the machine keeps computing what it was
    started on, and this changes what the NEXT start would snapshot. Which is
    the whole point of separating the two — saving is not starting.

    The keys are computed over the domain's description where a prompt
    carries `{holdings}`, and that text is stored beside the draft
    (`pipelines.holdings`), so a run snapshots exactly what its keys say."""
    text = holdings.sentence(_domain_of_pipeline(conn, pipeline_id))
    keys = compute_keys(graph_nodes, edges, text)
    conn.execute("DELETE FROM pipeline_edges WHERE pipeline_id = ?", (pipeline_id,))
    conn.execute("DELETE FROM pipeline_nodes WHERE pipeline_id = ?", (pipeline_id,))
    for n in graph_nodes:
        # `aspects` is stored beside the step key and deliberately not IN it
        # (see `step_key`): which aspects a node serves says whether it is
        # computed for a file, never what comes out, so annotating must not
        # re-key a single existing row. It travels in `runs.graph_key` instead.
        # NULL rather than `[]` when nothing is declared, because the two are
        # different answers — "the kind decides" against "nothing".
        aspects_json = _aspects_json(n.get("aspects"))
        conn.execute(
            """INSERT INTO pipeline_nodes (pipeline_id, node_id, kind, label,
                                           params, pos_x, pos_y, step_key,
                                           aspects)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (pipeline_id, n["node_id"], n["kind"], n.get("label"),
             json.dumps(n.get("params") or {}, ensure_ascii=False),
             float(n.get("pos_x") or 0), float(n.get("pos_y") or 0),
             keys[n["node_id"]], aspects_json))
    for e in edges:
        # Waypoints are layout, like pos_x/pos_y — they are stored with the edge
        # but never enter a fingerprint (see compute_keys), so rerouting a
        # connection by hand recomputes nothing.
        points = [{"x": float(p["x"]), "y": float(p["y"])}
                  for p in (e.get("waypoints") or [])]
        # Precedence is not layout: it decides which of two readings a merge
        # takes. It stays out of the step keys all the same (a merge compares
        # by value and heals; see `work.statement_steps`) and goes into
        # `runs.graph_key`, the way ports do.
        conn.execute(
            """INSERT OR IGNORE INTO pipeline_edges (pipeline_id, from_node,
                                                     from_port, to_node, to_port,
                                                     waypoints, precedence)
               VALUES (?,?,?,?,?,?,?)""",
            (pipeline_id, e["from_node"], e.get("from_port") or "out",
             e["to_node"], e.get("to_port") or "in",
             json.dumps(points) if points else None,
             int(e.get("precedence") or 0)))
    conn.execute("UPDATE pipelines SET updated_at = ?, holdings = ? WHERE id = ?",
                 (_now(), text, pipeline_id))
    conn.commit()
    return get_pipeline(conn, pipeline_id)


def create(conn, name: str, graph_nodes: list[dict], edges: list[dict],
           retrieval: str = "hybrid", description: str | None = None,
           retrieval_params: dict | None = None,
           domain: int | None = None) -> dict:
    """A new pipeline, in `domain` (`mpa_corpus.domains`)."""
    name = (name or "").strip()
    if not name:
        raise ValueError("name missing")
    if retrieval not in RETRIEVAL_MODES:
        raise ValueError(f"unknown retrieval kind: {retrieval!r}")
    if conn.execute("SELECT 1 FROM pipelines WHERE name = ?", (name,)).fetchone():
        raise ValueError(f"Name schon vergeben: {name}")
    now = _now()
    conn.execute(
        """INSERT INTO pipelines (name, description, retrieval,
                                  retrieval_params, domain, created_at,
                                  updated_at)
           VALUES (?,?,?,?,?,?,?)""",
        (name, description, retrieval,
         json.dumps(retrieval_params, ensure_ascii=False)
         if retrieval_params else None, domain, now, now))
    pipeline_id = conn.execute("SELECT id FROM pipelines WHERE name = ?",
                               (name,)).fetchone()[0]
    return save_graph(conn, pipeline_id, graph_nodes, edges)


def update_meta(conn, pipeline_id: int, patch: dict) -> dict:
    fields, values = [], []
    for key in ("name", "description", "retrieval"):
        if key not in patch or patch[key] is None:
            continue
        value = str(patch[key]).strip()
        if key == "name":
            if not value:
                raise ValueError("name must not be empty")
            if conn.execute("SELECT 1 FROM pipelines WHERE name = ? AND id != ?",
                            (value, pipeline_id)).fetchone():
                raise ValueError(f"Name schon vergeben: {value}")
        if key == "retrieval" and value not in RETRIEVAL_MODES:
            raise ValueError(f"unknown retrieval kind: {value!r}")
        fields.append(f"{key} = ?")
        values.append(value)
    if "retrieval_params" in patch:
        # A dict sets the query-time settings, an empty dict/None clears them.
        params = patch["retrieval_params"]
        if params is not None and not isinstance(params, dict):
            raise ValueError("retrieval_params must be an object")
        fields.append("retrieval_params = ?")
        values.append(json.dumps(params, ensure_ascii=False) if params else None)
    if fields:
        conn.execute(f"UPDATE pipelines SET {', '.join(fields)}, updated_at = ?"
                     f" WHERE id = ?", (*values, _now(), pipeline_id))
        conn.commit()
    return get_pipeline(conn, pipeline_id)


def _release_foreign_run(conn, pipeline_id: int | None) -> None:
    """Let go of the adopted data state when it no longer belongs to the primary
    pipeline (or no longer exists at all).

    The two must stay together: the metadata views resolve the primary pipeline
    inside SQL, so an adopted run from elsewhere would filter a research by one
    state's metadata while retrieving another state's pages."""
    from mpa_corpus import domains, runs
    for domain in ([domains.of_pipeline(conn, pipeline_id)]
                   if pipeline_id is not None else domains.known(conn)):
        key = domains.setting_key("active_run_id", domain)
        raw = app_settings.get_setting(key, conn)
        if not raw:
            continue
        run = runs.get_run(conn, raw)
        if run is None or (pipeline_id is not None
                           and int(run["pipeline_id"]) != int(pipeline_id)):
            app_settings.set_setting(key, "", conn)
            _log.info("adopted data state of domain %s released (primary"
                      " pipeline moved on)", domain)


def set_active(conn, pipeline_id: int) -> dict:
    """Make a pipeline the primary one, without naming a run.

    No route reaches this any more (2026-08-26): choosing the dataset chooses
    the pipeline with it, because a pipeline is primary exactly by holding the
    dataset in use — two switches for that were two answers to one question.
    It stays for the seeding, which has no run to point at yet, and for the
    tests that set the situation up directly."""
    from mpa_corpus import domains
    if conn.execute("SELECT 1 FROM pipelines WHERE id = ?",
                    (int(pipeline_id),)).fetchone() is None:
        raise KeyError(pipeline_id)
    domain = domains.of_pipeline(conn, pipeline_id)
    app_settings.set_setting(domains.setting_key("active_pipeline_id", domain),
                             str(int(pipeline_id)), conn)
    _release_foreign_run(conn, int(pipeline_id))
    return active_pipeline(conn, domain)


def delete(conn, pipeline_id: int) -> None:
    if conn.execute("SELECT 1 FROM pipelines WHERE id = ?",
                    (int(pipeline_id),)).fetchone() is None:
        raise KeyError(pipeline_id)
    from mpa_corpus import domains
    domain = domains.of_pipeline(conn, pipeline_id)
    same = ("domain IS NULL" if domain is None else "domain = ?")
    if conn.execute(f"SELECT COUNT(*) FROM pipelines WHERE {same}",
                    () if domain is None else (domain,)).fetchone()[0] <= 1:
        raise ValueError("the last pipeline cannot be deleted")
    if primary_id(conn, domain) == int(pipeline_id):
        raise ValueError("the primary pipeline cannot be deleted — "
                         "make another one primary first")
    conn.execute("DELETE FROM pipeline_runs WHERE pipeline_id = ?", (pipeline_id,))
    conn.execute("DELETE FROM pipeline_edges WHERE pipeline_id = ?", (pipeline_id,))
    conn.execute("DELETE FROM pipeline_nodes WHERE pipeline_id = ?", (pipeline_id,))
    conn.execute("DELETE FROM pipelines WHERE id = ?", (pipeline_id,))
    conn.commit()
    # The run rows went with the pipeline, so a data state adopted from it no
    # longer exists — and gc() below must not keep its keys alive either.
    _release_foreign_run(conn, None)
    gc(conn)


def copy_into(conn, pipeline_id: int, domain: int, name: str) -> dict:
    """A domain's first pipeline, as a copy of another (`mpa_corpus.domains`),
    started and adopted as its data state — the same as the seeding does for
    the installation's. A copy has the same fingerprints, so its run finds the
    work of every step the two share already done."""
    from mpa_corpus import domains, runs
    base = get_pipeline(conn, pipeline_id)
    pipeline = create(conn, name, base["nodes"], base["edges"],
                      base.get("retrieval") or "hybrid", base.get("description"),
                      retrieval_params=base.get("retrieval_params"),
                      domain=domain)
    app_settings.set_setting(domains.setting_key("active_pipeline_id", domain),
                             str(int(pipeline["id"])), conn)
    run = runs.start(conn, get_pipeline(conn, pipeline["id"]))
    if run:
        app_settings.set_setting(domains.setting_key("active_run_id", domain),
                                 str(int(run["id"])), conn)
    conn.commit()
    _log.info("domain %s starts with a copy of pipeline %s", domain, pipeline_id)
    return get_pipeline(conn, pipeline["id"])


def delete_domain(conn, domain: int) -> int:
    """Forget a domain: its pipelines with their runs, and its settings. The
    results go the way of anything nothing references (`gc`). Returns how many
    pipelines went."""
    from mpa_corpus import aspects, domains
    ids = [int(r["id"]) for r in conn.execute(
        "SELECT id FROM pipelines WHERE domain = ?", (int(domain),))]
    for pipeline_id in ids:
        conn.execute("DELETE FROM pipeline_runs WHERE pipeline_id = ?", (pipeline_id,))
        conn.execute("DELETE FROM pipeline_edges WHERE pipeline_id = ?", (pipeline_id,))
        conn.execute("DELETE FROM pipeline_nodes WHERE pipeline_id = ?", (pipeline_id,))
        conn.execute("DELETE FROM pipelines WHERE id = ?", (pipeline_id,))
    for name in ("active_pipeline_id", "active_run_id", aspects.LEVELS_SETTING):
        app_settings.set_setting(domains.setting_key(name, domain), "", conn)
    conn.commit()
    if ids:
        note_retired(conn)
    return len(ids)


def set_paused(conn, pipeline_id: int, paused: bool) -> dict:
    """Halt or resume one pipeline's scheduling. Deliberately does not touch
    updated_at — pausing is operation, not an edit."""
    if conn.execute("SELECT 1 FROM pipelines WHERE id = ?",
                    (int(pipeline_id),)).fetchone() is None:
        raise KeyError(pipeline_id)
    conn.execute("UPDATE pipelines SET paused = ? WHERE id = ?",
                 (1 if paused else 0, int(pipeline_id)))
    conn.commit()
    return get_pipeline(conn, pipeline_id)


#: How far apart two branches of the seeded graph sit. One branch per kind of
#: file the enabled plugins divide, so the number only decides readability.
_SEED_ROW = 620

#: Where a branch's nodes sit, relative to the branch's own top-left. The keys
#: are the roles, not node ids: an id carries the type it works on
#: (`divide_page`), because a deployment with two file plugins has two of each.
#: The answer a picture's reading may take (`PICTURE_READING_PROMPT`): a
#: dimensioned sketch with its labels is more than the 600 a crop's summary
#: gets.
PICTURE_READING_MAX_TOKENS = 1200

_SEED_BRANCH = {
    "divide": (260, 260),
    "page_route": (540, 40), "transcribe": (820, 40), "compose": (1100, 40),
    "project": (1380, 40),
    "meta": (1660, 0),
    "route": (260, 480), "ocr": (540, 480),
    "detect": (820, 300), "describe": (1100, 300),
    "pictures": (1380, 300),
}

#: Where the nodes every graph has sit — the source and the attribute row,
#: which are about the FILE and so have no branch of their own.
_SEED_FIXED = {"source": (0, 260), "name": (260, 0), "register": (540, 0),
               # To the RIGHT of the branches, because everything that states
               # a fact about a file reaches them: the two filename steps here,
               # and one extraction per branch out there.
               "derive": (1940, 0), "attributes": (2220, 0),
               # Between the source and the branches, and only drawn when
               # there is more than one of them.
               "kind": (130, 260)}


def _branch_name(by_part: dict[str, list[str]], slugs: dict[str, str]) -> dict[str, str]:
    """What an OUTCOME of the file router is called, per part type.

    The router sorts FILES, so its outcomes are named after the kind of file
    and not after what that file falls apart into: the PDF branch is `pdf`, not
    `page`. Somebody reading the card is deciding which line a report takes,
    and `page` is the answer to a different question — one whose answer is
    already on the divider two cards along.

    Read off the media types the branch collects, because that is what the
    rules match on: one of them gives its subtype (`application/pdf` -> `pdf`),
    several give the family they share (`image/png`, `image/jpeg` -> `image`)
    as long as that family says something — `application` does not. Anything
    else, and the part slug is still the honest fallback.

    A VENDOR subtype is the exception to the first rule. `vnd.openxmlformats-
    officedocument.wordprocessingml.document` is a registry entry, not a word,
    and a port drawn with it is a card nobody can read; the one extension the
    claiming plugin declared for it (`.docx` -> `docx`) is what the file is
    called. Asked of the manifests, so nothing here names a format.

    Node ids keep the part slug either way (`divide_page`). They are not a
    label, they are an identity, and renaming one re-keys everything below it.
    """
    from mpa_corpus import plugins as contract

    out: dict[str, str] = {}
    for part_type, medias in by_part.items():
        families = {m.split("/", 1)[0] for m in medias}
        subtypes = {m.split("/", 1)[-1] for m in medias}
        if len(subtypes) == 1:
            name = subtypes.pop()
            if name.startswith("vnd."):
                said = contract.declared_extensions(medias[0])
                name = said[0].lstrip(".") if len(said) == 1 else name
        elif len(families) == 1 and families != {"application"}:
            name = families.pop()
        else:
            name = slugs[part_type]
        # A structured-syntax suffix (`svg+xml`, `ld+json`) names the encoding
        # the format is written in, not the format: the file is an SVG.
        name = _identifier(name.removeprefix("x-").split("+", 1)[0])
        out[part_type] = name or slugs[part_type]
    # Two branches that arrive at the same word say nothing about either; the
    # part slug is unique by construction, so both fall back to it.
    taken = [n for n in out.values()]
    return {part: (name if taken.count(name) == 1 else slugs[part])
            for part, name in out.items()}


def _identifier(name: str) -> str:
    """A media subtype as a port id: `ms.word` -> `ms_word`, `pdf` -> `pdf`."""
    return "".join(c if c.isalnum() else "_" for c in name.lower()).strip("_")


def _branch_slug(part_types: list[str]) -> dict[str, str]:
    """A short, stable id fragment per type — `mpa/page` -> `page`.

    The local half is enough as long as it is unique among the types this graph
    draws; two plugins that both call theirs `figure` get the namespace back
    rather than one of them silently overwriting the other's node.
    """
    local: dict[str, list[str]] = {}
    for type_id in part_types:
        local.setdefault(type_id.rsplit("/", 1)[-1], []).append(type_id)
    out = {}
    for name, owners in local.items():
        for type_id in owners:
            out[type_id] = (name if len(owners) == 1
                            else type_id.replace("/", "_"))
    return out


#: The joining-process abbreviations of the MDB vocabulary. Named once because
#: `process` and `topic` are complementary slices of one group and a second
#: copy is where they would stop being complementary. It was `FUEGE_VERFAHREN`
#: in `backend.data.store.db_sqlite` until 2026-08-29 — one department's
#: taxonomy in the schema module of the store, handed to the engine so an
#: executor could branch on it.
_JOINING = "WPS,FSW,USS,LSS,RBS,ESS,LBSS,DFS,DSF,KPS,LOT,KLE,MIG,MAG,WIG,UP,SPR,FUG,BS,RS,PS,TOR,CHL"

#: What an MPA report is known to say — the DEFAULT `fields` of the seeded
#: `llm.extract`, and nothing more privileged than a default.
#:
#: These ten stood in `mpa_corpus.fields` as built-ins without a column until
#: 2026-08-29. That made the archive's vocabulary of FACTS a property of the
#: engine while its vocabulary of VALUES had been a node parameter since stage
# --- What the seeded graph is analysed FOR -------------------------------------
#
# The aspect names a fresh deployment starts with (`mpa_corpus.aspects`). Here
# rather than in the engine's catalogue for the reason `_SEED_FIELDS` is here: a
# seed is what a deployment STARTS with, a catalogue is what it is stuck with.
#
# Annotated on the ENDS only. Everything above them inherits, which is the whole
# reason the gate is computed backwards — nobody has to name a step's
# descendants, and forgetting one cannot silently cut thirteen thousand crops
# nobody describes.
#
# The one exception is the VLM arm, and it is the exception the rule was written
# for: it sits in the MIDDLE, and an annotation there is a CAP, so it can be
# switched off while the composition below it keeps running. A file without
# `full` still gets a text — the cheap one its own layer carries. That is
# the difference between a corpus that is poorer and a corpus that is silent.

#: Four TIERS, cheapest first, and a file wants ONE of them. Six names — text,
#: metadata, figures, vectors, scans, searchable copies — were accurate and
#: nobody could use them: the question a person has about a report is "how
#: much", not "which", and a primary document with six chips on it is a
#: settings page, not an answer.
#:
#: Ordered by construction, not by a comparison in the engine: every step lists
#: every tier that includes it (`_UP_FROM_*`), so a file wanting `standard`
#: opens everything `minimal` opens and more. The gate stays a set intersection
#: (`mpa_corpus.aspects`), which is why nothing below this line had to change.
#:
#: `minimal` — the text a file already carries, published and searchable, and
#: what is known about it. No vision model, no embedding. The tier a project
#: cannot sensibly do without.
TIER_MINIMAL = "minimal"
#: `minimal-plus` — minimal, and the vector of every text minimal publishes:
#: pages, sections, sheets, slides, drawings. Nothing else — no passages, no
#: figures, no vision model. Its own tier (2026-12-19) because the vector is
#: an ASPECT and not a parameter: aspects are not in the step key, so raising a
#: corpus from `minimal` to here computes the vectors and publishes nothing
#: again. Until then `minimal` embedded what a node's flat annotation let
#: through and `embed: false` on the page projection stopped pages at every
#: level, so neither "text only" nor "every text with its vector" could be
#: asked for.
TIER_MINIMAL_PLUS = "minimal-plus"
#: `standard` — plus the passages and the figures, cut out and described.
TIER_STANDARD = "standard"
#: `full` — plus what is expensive per page: a vision model reading the pages
#: a text layer could not be lifted from, and the searchable copy of a scan.
TIER_FULL = "full"

TIERS = (TIER_MINIMAL, TIER_MINIMAL_PLUS, TIER_STANDARD, TIER_FULL)
_UP_FROM_MINIMAL = [TIER_MINIMAL, TIER_MINIMAL_PLUS, TIER_STANDARD, TIER_FULL]
_UP_FROM_MINIMAL_PLUS = [TIER_MINIMAL_PLUS, TIER_STANDARD, TIER_FULL]
_UP_FROM_STANDARD = [TIER_STANDARD, TIER_FULL]
_UP_FROM_FULL = [TIER_FULL]

def aspect_order(names) -> list[str]:
    """Names in the order a person reads them: the tiers cheapest first, then
    everything else alphabetically. Storage stays sorted (`_aspects_json`, so
    `graph_key` does not move); this is for display — `full, minimal, standard`
    reads as three unrelated words, `minimal, standard, full` as a scale."""
    rank = {name: i for i, name in enumerate(TIERS)}
    return sorted({str(n) for n in names or ()},
                  key=lambda n: (rank.get(n, len(rank)), n))


def aspect_runs(pipeline: dict, aspects) -> dict:
    """What a chosen set of aspects would keep alive in this graph.

    Three states per node: `runs` (its gate meets the set), `off` (it does
    not) and `always` (nothing gates it — the node somebody forgot to
    annotate, and what eats the saving). Plus the two coverage answers that
    look right and are wrong: `unserved`, an aspect in the set NO node serves,
    and `uncovered`, a node whose input cannot deliver an aspect it is gated
    for (`warnings`, code `aspect_uncovered`).

    A lookup over the graph and nothing else: no corpus row is read, so the
    answer is the same for every project and costs nothing per file."""
    wanted = frozenset(str(a).strip() for a in aspects or () if str(a).strip())
    graph_nodes = pipeline.get("nodes") or []
    graph_edges = pipeline.get("edges") or []
    gates = aspect_gates.gates(graph_nodes, graph_edges)
    catalog = aspect_gates.catalog(graph_nodes)
    nodes, totals = [], {"runs": 0, "off": 0, "always": 0}
    for node in graph_nodes:
        gate = gates.get(node["node_id"], aspect_gates.ALWAYS)
        if gate == aspect_gates.ALWAYS:
            state = "always"
        elif aspect_gates.wants(gate, wanted):
            state = "runs"
        else:
            state = "off"
        totals[state] += 1
        nodes.append({
            "node_id": node["node_id"], "kind": node["kind"],
            "state": state,
            "gate": (None if gate == aspect_gates.ALWAYS
                     else aspect_order(gate)),
        })
    return {
        "aspects": sorted(wanted),
        "catalog": aspect_order(catalog),
        # Chosen, but nothing in this graph serves it. The dangerous half of
        # the two: it looks like analysis was asked for and no step will ever
        # answer.
        "unserved": sorted(wanted - catalog - {aspect_gates.ALL}),
        "nodes": nodes,
        "totals": totals,
        "uncovered": [w for w in warnings(graph_nodes, graph_edges)
                      if w["code"] == "aspect_uncovered"],
    }


#: What a project gets when nobody chooses: the cheap tier.
SEED_BASE_ASPECTS = (TIER_MINIMAL,)

#: The levels a project, folder or file picks from. A level IS an aspect (its
#: id); what it adds is the words a person reads and the place in the order the
#: picker offers them. "Everything" is not one of them — `aspects.ALL` is
#: offered by every picker on its own, and also takes in what a later step or
#: plugin declares.
#:
#: What a deployment STARTS with, like `_SEED_FIELDS`: an operator renames,
#: rewords, adds, removes and reorders levels at runtime
#: (`aspects.LEVELS_SETTING`), and until somebody does, these are the answer.
#: The words are here and not in the interface's catalogue for the same reason
#: the field names are — they are data a person edits, and a label the browser
#: owns is one nobody can change.
SEED_LEVELS = (
    {"id": TIER_MINIMAL, "name_de": "Minimal", "name_en": "Minimal",
     "hint_de": "Der Text, den die Datei schon trägt, im Bestand, und ihre"
                " Metadaten. Kein Sehmodell, kein Vektor.",
     "hint_en": "The text the file already carries, in the corpus, and its"
                " metadata. No vision model, no vector."},
    {"id": TIER_MINIMAL_PLUS, "name_de": "Minimal mit Vektoren",
     "name_en": "Minimal with vectors",
     "hint_de": "Dazu der Vektor jedes Textes, den Minimal veröffentlicht,"
                " Seiten eingeschlossen, für die Suche nach Bedeutung. Kein"
                " Sehmodell, keine Passagen, keine Abbildungen.",
     "hint_en": "Plus the vector of every text minimal publishes, pages"
                " included, for searching by meaning. No vision model, no"
                " passages, no figures."},
    {"id": TIER_STANDARD, "name_de": "Standard", "name_en": "Standard",
     "hint_de": "Dazu Passagen mit eigenem Vektor und die Abbildungen,"
                " ausgeschnitten und beschrieben.",
     "hint_en": "Plus passages with a vector of their own and the figures,"
                " cut out and described."},
    {"id": TIER_FULL, "name_de": "Vollständig", "name_en": "Full",
     "hint_de": "Dazu, was je Seite teuer ist: ein Sehmodell liest Scans, und"
                " es entsteht die durchsuchbare Kopie.",
     "hint_en": "Plus what is expensive per page: a vision model reads scans,"
                " and the searchable copy is made."},
)


#: 8, and it cost three places that had to agree: a German JSON schema in
#: `prompts.META_PROMPT`, a mapping of those keys onto ten ids in
#: `metadata.save_meta`, and the registrations themselves. A department that
#: reads contracts rather than test reports now edits ONE table in a form.
#:
#: Here rather than in the engine's catalogue for exactly the reason the
#: document types and the register mapping are here: a seed is what a
#: deployment STARTS with, and a catalogue is what it is stuck with.
_SEED_FIELDS = (
    {"id": "customer", "type": "string", "name_de": "Kunde",
     "name_en": "Customer", "aliases": "auftraggeber", "facet": True,
     "display": "line"},
    {"id": "test_date", "type": "date", "name_de": "Prüfdatum",
     "name_en": "Test date"},
    {"id": "year", "type": "int", "name_de": "Jahr", "name_en": "Year",
     "aliases": "jahre", "facet": True, "display": "line"},
    {"id": "test_object", "type": "string", "name_de": "Prüfgegenstand",
     "name_en": "Test object", "display": "summary"},
    {"id": "summary", "type": "text", "name_de": "Zusammenfassung",
     "name_en": "Summary", "display": "summary"},
    {"id": "material", "type": "multi", "name_de": "Werkstoff",
     "name_en": "Material", "aliases": "werkstoff,werkstoffe"},
    {"id": "material_group", "type": "multi", "name_de": "Werkstoffgruppe",
     "name_en": "Material group", "aliases": "wsgruppe,materialgroup",
     "vocabulary": "Werkstoffgruppe", "facet": True},
    # The two complementary halves of one MDB group. The split was a frozen set
    # in the store and a branch in the executor; it is two vocabulary specs,
    # and the model is told what each half IS instead of being asked once and
    # sorted afterwards.
    {"id": "process", "type": "multi", "name_de": "Verfahren",
     "name_en": "Process", "aliases": "prozess", "facet": True,
     "vocabulary": f"VerfahrenHauptgruppe:+{_JOINING}"
                   f"|VerfahrenUntergruppe:+FSW,BS,RS,PS,TOR"},
    {"id": "topic", "type": "multi", "name_de": "Thema", "name_en": "Topic",
     "aliases": "themen",
     "vocabulary": f"VerfahrenHauptgruppe:-{_JOINING}"},
    {"id": "standard", "type": "multi", "name_de": "Norm",
     "name_en": "Standard", "aliases": "normen,standards", "facet": True},
)

#: What the seeded extraction ASKS a model for — the other half of the table
#: above, split off it on 2026-08-31 (`fields.Ask`). Nine rows and not ten:
#: `year` is not asked for, it is derived (`_SEED_DERIVATIONS`).
#:
#: `type` and `vocabulary` are spelled exactly as they are declared, because
#: they are copies and `graph.validate` compares them. They cannot be read off
#: the declaration instead: this table is in the extraction's FINGERPRINT — it
#: is the prompt — and the declaration sits on the projection downstream, where
#: an edit would change the question and re-key nothing.
_SEED_ASK = (
    {"field": "customer", "type": "string",
     "describe": "Auftraggeber/Kunde (Firma oder Institution) oder null."
                 " Bei Forschungsvorhaben der Fördergeber (z.B. 'AiF',"
                 " 'DFG'), bei studentischen Arbeiten null."},
    {"field": "test_date", "type": "date",
     "describe": "Datum des Berichts bzw. der Prüfung als 'YYYY-MM-DD',"
                 " 'YYYY-MM' oder 'YYYY', sonst null"},
    {"field": "test_object", "type": "string",
     "describe": "was geprüft/untersucht wurde, ein Satzfragment,"
                 " max. 120 Zeichen"},
    {"field": "summary", "type": "text",
     "describe": "2 bis 3 Sätze: Gegenstand, Vorgehen, zentrales Ergebnis"},
    {"field": "material", "type": "multi",
     "describe": "konkrete Werkstoffe/Legierungen wie im Text benannt,"
                 " z.B. 'S355J2', 'AlMgSi0,5', 'X5CrNi18-10', 'CuCrZr'"
                 " — nur die untersuchten"},
    {"field": "material_group", "type": "multi",
     "vocabulary": "Werkstoffgruppe"},
    {"field": "process", "type": "multi",
     "vocabulary": f"VerfahrenHauptgruppe:+{_JOINING}"
                   f"|VerfahrenUntergruppe:+FSW,BS,RS,PS,TOR"},
    {"field": "topic", "type": "multi",
     "vocabulary": f"VerfahrenHauptgruppe:-{_JOINING}"},
    {"field": "standard", "type": "multi",
     "describe": "zitierte Normen/Regelwerke, z.B. 'DIN EN ISO 6892-1',"
                 " 'DIN EN 1992-1-1'"},
)

#: The one value this archive computes rather than reads. It was a `COALESCE`
#: over a test date and a column in seven places of the search ladder until
#: 2026-08-25, then a two-line slice in `save_meta`, then a `from` cell on the
#: field declaration resolved inside the model executor — which meant only the
#: step that spent a model derived a year, and a filename rule that read a
#: perfectly good date derived nothing. It is a rule on a step now, downstream
#: of whoever states the date.
_SEED_DERIVATIONS = (
    {"to": "year", "op": "year", "from": "test_date"},
)


class _SeedDrawing:
    """The graph `_seed_graph` draws, node by node and edge by edge."""

    def __init__(self) -> None:
        self.nodes: list[dict] = []
        self.edges: list[dict] = []

    def node(self, node_id: str, kind: str, pos: tuple[int, int],
             params: dict | None = None, aspects: object = None) -> str:
        self.nodes.append({"node_id": node_id, "kind": kind,
                           "params": params or {}, "pos_x": pos[0],
                           "pos_y": pos[1], "label": None,
                           "aspects": aspects})
        return node_id

    def cap(self, node_id: str, names: list[str]) -> None:
        """Annotate a node already drawn. Only used for the VLM arm, whose cap
        depends on something decided after it is made: whether the format offers
        a per-part switch, and so whether there is a SECOND arm to fall back on.
        Capping a lone arm would take the corpus's only text away."""
        for n in self.nodes:
            if n["node_id"] == node_id:
                n["aspects"] = list(names)
                return

    def edge(self, a: str, b: str, port: str = "out", into: str = "") -> None:
        # `into` is only ever given for a projection, which is the one kind
        # with more than one in-port. Everything else has `in` and says so by
        # not saying anything.
        self.edges.append({"from_node": a, "from_port": port, "to_node": b,
                           "to_port": into or "in"})


class _SeedBranch:
    """One branch of the seeded graph while it is drawn: the part type it
    works on, where it hangs off, and the nodes drawn so far."""

    def __init__(self, part_type: str, slug: str, divider: str, entry: str,
                 port: str, top: int) -> None:
        self.part_type = part_type
        self.slug = slug
        self.divider = divider
        self.entry = entry
        self.port = port
        self.top = top
        self.divide = ""
        self.project = ""

    def at(self, role: str) -> tuple[int, int]:
        x, y = _SEED_BRANCH[role]
        return (x, y + self.top)


def _seed_graph(vlm_model: str, meta_model: str, embed_model: str,
                ) -> tuple[list[dict], list[dict]]:
    """The default graph: what the enabled plugins make possible, drawn.

    ONE BRANCH PER KIND OF FILE somebody divides. Until 2026-08-24 this
    function named `application/pdf` twice and everything else hung off that
    answer, which made the default pipeline of every deployment a PDF pipeline
    — a host with a spreadsheet plugin and no PDF plugin got a source, an
    attribute row, and eight steps waiting for pages that nothing produced.
    Nothing in the architecture says the first format somebody wrote a plugin
    for is the normal one.

    Nothing here NAMES a plugin's step either. Each is found through a
    declaration that already exists: who divides this kind of file
    (`plugins.subdivides`), who reads a part as a picture (`_text_maker`), who
    cuts the pictures out of one (`_picture_maker`), who makes a searchable
    copy (`_rendition_maker`) and who sorts the unreadable files out
    (`_scan_router`). An ambiguous answer is left undrawn rather than guessed
    at — two plugins offering the same service over the same holdings is a
    choice the operator makes on the canvas.

    Only the parameters that come from the configuration are set; everything
    else stays at the node defaults, which are the module constants the
    existing results were produced with. That is what makes the fingerprints
    match the holdings.
    """
    from mpa_corpus import plugins as contract

    # The registry is per PROCESS, and this is drawn exactly once per
    # deployment — so a caller that has not loaded the plugins does not draw a
    # smaller graph, it fixes a smaller graph as the instance's default for
    # good (`ensure_seeded` returns early ever after). It is worth a line in
    # the log, because a graph that ignores a kind of file is still a VALID
    # graph: nothing downstream can notice, `graph.validate` has no complaint,
    # and the only symptom is analysis that never happens.
    if not contract.enabled():
        _log.warning(
            "seeding the default pipeline with no plugins loaded — it will"
            " have no divider and no analysis, and it is seeded only once."
            " Load the plugins first (backend: services.corpus.load_plugins).")

    d = _SeedDrawing()

    # What each kind of file is divided into, and by which media types — the
    # branch is per PART TYPE, because that is what its steps work on. A plugin
    # that claims five raster formats and turns each into one picture draws one
    # branch, not five.
    by_part: dict[str, list[str]] = {}
    for media, part_type in contract.subdivided_types():
        by_part.setdefault(part_type, []).append(media)
    slugs = _branch_slug(sorted(by_part))
    branches = _branch_name(by_part, slugs)
    #: The extractions, collected as the branches are drawn, so the one step
    #: that computes a value out of their values can be wired behind all of
    #: them.
    stating: list[str] = []

    _seed_file_nodes(d)
    entry = _seed_entry(d, by_part, branches)

    for row, part_type in enumerate(sorted(by_part)):
        divider = contract.produces(part_type)
        if not divider:
            continue
        slug = slugs[part_type]
        # What this branch hangs off, and by which port. The port is named
        # after the kind of FILE that takes it (`pdf`), the nodes after the
        # part type they work on (`divide_page`) — the router asks the first
        # question, everything behind it answers the second. With one kind of
        # file there is no router and the answer is the source, as it was.
        port = branches[part_type] if entry != "source" else "out"
        top = (row + 1) * _SEED_ROW
        branch = _SeedBranch(part_type, slug, divider, entry, port, top)
        meta = _seed_branch(d, branch, by_part, slugs, vlm_model,
                            meta_model, embed_model)
        if meta:
            stating.append(meta)

    _seed_derive(d, stating)
    return d.nodes, d.edges


def _seed_file_nodes(d: _SeedDrawing) -> None:
    """The nodes over the whole file that every seeded graph has, whatever
    kinds of file it divides: the source, and the attributes read off a
    file's name."""
    d.node("source", "source.documents", _SEED_FIXED["source"])
    # What may be read out of a file's name, and against which register, is the
    # archive's own vocabulary — it belongs in these parameters and not in the
    # engine that runs them (until 2026-08-21 it was a table of German document
    # types compiled into the importer). A rule list nobody has filled in
    # derives nothing and costs nothing. Wired and EMPTY.
    #
    # Hangs off the source, not off any branch: a name is readable before a
    # single part has been, whatever kind of file it is on.
    d.node("name", "attr.regex", _SEED_FIXED["name"])
    d.node("register", "attr.lookup", _SEED_FIXED["register"])
    d.node("attributes", "store.attributes", _SEED_FIXED["attributes"],
           {"fields": [dict(f) for f in _SEED_FIELDS]},
           aspects=list(_UP_FROM_MINIMAL))
    d.edge("source", "name")
    d.edge("name", "register")
    d.edge("register", "attributes")
    # The projection sees the filename step too: a file whose number the
    # register does not know still has a document type worth showing.
    d.edge("name", "attributes")


def _seed_entry(d: _SeedDrawing, by_part: dict[str, list[str]],
                branches: dict[str, str]) -> str:
    """Where the branches hang off: the source, or the file router in front
    of them when there is more than one kind of file."""
    # Two branches means two dividers over the same source, and nothing about
    # a node says which files it is for: every step over a file is declared
    # `input_type=mpa/file` and would be handed the whole corpus. So where
    # there is more than one kind of file, the seed draws the router that
    # makes the split TRUE rather than intended — `route.file` gives each file
    # exactly one outcome, which is also the proof `_routed_apart` looks for
    # when it decides whether two dividers really collide.
    #
    # Routed on the recorded media type and not on the claiming plugin: a
    # plugin may declare two kinds of file that divide differently, and then
    # its name does not say which branch a file belongs in.
    entry = "source"
    if len(by_part) > 1:
        rules = [{"id": branches[part_type], "field": "content_type",
                  "op": "==", "value": media}
                 for part_type in sorted(by_part)
                 for media in sorted(by_part[part_type])]
        entry = d.node("kind", "route.file", _SEED_FIXED["kind"],
                       {"rules": rules})
        d.edge("source", entry)
    return entry


def _seed_branch(d: _SeedDrawing, b: _SeedBranch, by_part: dict[str, list[str]],
                slugs: dict[str, str], vlm_model: str, meta_model: str,
                embed_model: str) -> str:
    """One branch of the seeded graph, for the parts of one type; the
    metadata extraction it drew, empty for none."""
    slug, divider = b.slug, b.divider
    # The divider, wired WHERE THE DEPENDENCY IS: between the source and
    # everything that works on a part. It hung BESIDE the source for one
    # day, because `step_key` hashes a node's predecessors and putting a
    # node in front of one changes its key — which re-keys every result a
    # running corpus has. Drawn properly now that a corpus may be re-keyed;
    # a seed graph that does not draw the one dependency the whole pipeline
    # rests on teaches the wrong thing to everybody who opens it.
    b.divide = d.node(f"divide_{slug}", divider, b.at("divide"))
    d.edge(b.entry, b.divide, b.port)

    # The text end. Two channels, two aspects: publishing is what makes a
    # report findable at all, embedding is what it costs to rank it by
    # meaning, and a deployment that wants only the first should not pay for
    # the second. The vector aspect NARROWS the text one — there is no
    # embedding of a text that was never published. Never at `minimal`: the
    # tier above it is that same text with its vector, and nothing else.
    b.project = d.node(f"project_{slug}", "store.item", b.at("project"),
                       {"model": embed_model},
                       aspects={"text": list(_UP_FROM_MINIMAL),
                                "vector": list(_UP_FROM_MINIMAL_PLUS)})

    # WHAT this projection publishes is not drawn at all any more: a
    # reading names the item it is a reading of, so the single edge below
    # says both. It had a second edge from the divider until 2026-09-04,
    # on a port of its own, and that was the same fact twice — the pages
    # a reading is of are the pages the divider made.

    # Whoever reads a part as a PICTURE — the step that makes a scan
    # readable at all. `vlm.page_transcribe` stood here by name until
    # 2026-08-24; it is a plugin's now, and the seed can no more name it
    # than it can name the divider.
    #
    # It used to get EVERY part. That is what a corpus of scans looks like
    # and it is not what a corpus of PDFs looks like: a report with a
    # perfectly good text layer was read again by a vision model, page by
    # page, to arrive at the words the divider had already handed over —
    # the most expensive step in the graph spent on the pages that needed
    # it least, while the cheap reading sat one rank down in the
    # precedence and was published nowhere. So the seed asks whoever owns
    # the format for the per-part SWITCH (`_text_router`) and draws the
    # two arms it names: a part whose own letters can be trusted goes
    # straight on, and only the rest costs a model.
    reader = _text_maker(b.part_type)
    if reader:
        spine = _seed_read_arms(d, b, reader, vlm_model)
    elif (content.is_visual(b.part_type)
          and not node_types.writes_text(node_types.get(divider))):
        spine = ""
        _seed_picture_reading(d, b, vlm_model)
    else:
        # No reader, so the divider's own text is the only candidate.
        spine = ""
        d.edge(b.divide, b.project, into=node_types.P_TEXT)

    # What GROUNDS a step that needs a part's text without working on
    # parts: the branch's LAST TEXT PRODUCER, never the projection.
    #
    # The projection stood here until 2026-08-28, and it was wrong three
    # ways. It is what a graph calls an END — the corpus's answer about an
    # item — so drawing anything out of it reads as though publishing fed
    # further analysis, which it does not. It puts the WRONG STEP in the
    # fingerprint: `store.item` carries the embedding model, so changing
    # it re-keyed the metadata extraction and every figure description,
    # neither of which has ever read a vector. And it FLATTENS the
    # precedence: `work.statement_steps` is breadth-first, and the detour
    # through the projection put the reader at the same distance as the
    # divider, so a crop on a page with a text layer was described with
    # the text LAYER while the corpus published the transcription — which
    # of the two won came down to the order the edges happened to be
    # stored in.
    #
    # Nothing is lost with it. What a step reads is the nearest upstream
    # producer and, failing that, what its own branch published
    # (`Ctx.item_text`, `metadata._parts` — both find the projection
    # through `work.projection_step`, which asks the pipeline and not the
    # wiring). And the edge never carried arrival: from a page to a crop
    # `_bridge_clause` is structural and returns nothing.
    grounds = spine if reader else b.divide

    meta = _seed_metadata(d, b, reader, grounds, meta_model)
    _seed_searchable_copy(d, b, by_part)
    _seed_pictures(d, b, slugs, reader, grounds, vlm_model, embed_model)
    return meta


def _seed_read_arms(d: _SeedDrawing, b: _SeedBranch, reader: str,
                    vlm_model: str) -> str:
    """The arms that read a part as a picture, and the one reading that
    covers every part; returns that reading's node (the spine)."""
    slug, part_type, divider = b.slug, b.part_type, b.divider
    divide, project = b.divide, b.project
    transcribe = d.node(f"transcribe_{slug}", reader, b.at("transcribe"),
                        {"model": vlm_model})
    router, native_port, vlm_port = _text_router(part_type)
    if router:
        page_route = d.node(f"pages_{slug}", router, b.at("page_route"))
        # Both ways out of the divider: what it could read, and what
        # it could not (`empty` is a port and not a failure — a scan's
        # parts exist, they simply carry no letters). Either way the
        # switch is what decides whether a model is spent.
        d.edge(divide, page_route)
        if "empty" in node_types.get(divider).outputs:
            d.edge(divide, page_route, "empty")
        d.edge(page_route, transcribe, vlm_port)

        # ONE reading covering all parts, whichever arm produced it.
        # `text.compose` exists for exactly this shape and the seed
        # draws it for the first time now that the graph has a second
        # arm: everything downstream — the projection, the grounding
        # of the metadata and of the descriptions — needs a text for
        # EVERY part, and neither arm alone has one. Hung off the
        # transcription, the metadata of a digital report would wait
        # for pages nothing ever transcribes; hung off the switch, a
        # crop on a scanned page would be described with the empty
        # text layer it was routed away from.
        spine = d.node(f"compose_{slug}", "text.compose", b.at("compose"))
        d.edge(page_route, spine, native_port)
        d.edge(transcribe, spine)
        d.edge(spine, project, into=node_types.P_TEXT)
        # The one annotation the seed puts anywhere but on an end, and
        # the case the cap rule exists for: this arm is a MODEL reading
        # of every page a text layer could not be lifted from, and it is
        # the most expensive step in the graph. Capped, it runs only
        # where somebody asked for it — while `compose` below it, and the
        # projection below that, keep running for every file.
        #
        # Only in this branch. Without a per-part switch this arm is the
        # ONLY text producer (`spine = transcribe` further down), and
        # capping it would mean a file without the aspect has no text at
        # all. A corpus that is poorer is the point; a corpus that is
        # silent is the failure.
        d.cap(transcribe, list(_UP_FROM_FULL))
    else:
        # One arm, so a composition would restate it. The divider is
        # a candidate too, reached THROUGH the reader one level
        # further out — which is exactly the precedence:
        # `work.statement_steps` is breadth-first, so a transcription
        # beats the text layer it was routed away from.
        spine = transcribe
        d.edge(divide, transcribe)
        d.edge(transcribe, project, into=node_types.P_TEXT)
    return spine


def _seed_picture_reading(d: _SeedDrawing, b: _SeedBranch,
                          vlm_model: str) -> None:
    """A part that IS a picture and carries no words — a photograph,
    a screenshot. Its description is the only reading it will ever
    have (2026-10-14), and it is a vision model's: so from the
    standard level up, never at the lowest, which promises no
    vision model (2026-11-03, `vision_at`). The projection of the
    branch goes with it — at the lowest level a picture is a file in
    the holdings with nothing to publish. A picture dropped into a
    chat is read on demand (`request_analysis`), which is no level."""
    # On the text row, where a transcription would stand: it is this
    # branch's reading, not a picture cut out of a part — so with the
    # prompt that transcribes what is printed on it, and the room to.
    looked = d.node(f"describe_{b.slug}", "vision.describe",
                    b.at("compose"),
                    {"model": vlm_model,
                     "prompt": prompts.PICTURE_READING_PROMPT,
                     "max_tokens": PICTURE_READING_MAX_TOKENS},
                    aspects=list(_UP_FROM_STANDARD))
    d.edge(b.divide, looked)
    d.edge(looked, b.project, into=node_types.P_TEXT)
    for n in d.nodes:
        if n["node_id"] == b.project:
            n["aspects"] = {"text": list(_UP_FROM_STANDARD),
                            "vector": list(_UP_FROM_STANDARD)}


def _seed_metadata(d: _SeedDrawing, b: _SeedBranch, reader: str,
                   grounds: str, meta_model: str) -> str:
    """The metadata extraction of a branch whose parts have words; the
    node drawn, empty for none."""
    slug, divider, entry, port = b.slug, b.divider, b.entry, b.port
    # Metadata out of the document's OWN WORDS — drawn only where the
    # branch has some. `llm.extract` reads a file's first parts and its
    # last and asks a model for customer, test date, materials and
    # standards; a branch whose parts carry no text hands it an empty
    # string and records that nothing was found, once per file, for ever.
    # That is exactly a picture branch: `image:extract` declares no text
    # and nothing reads a photograph as a page, so every deployment with
    # an image plugin was seeded a second "extract metadata" that could
    # only ever produce nothing — which is what made the default graph
    # read as a template with holes.
    #
    # A DESCRIPTION deliberately does not count. What a model says ABOUT a
    # picture is not what the document says, and reading a report's test
    # date out of it is the same mistake one level along.
    if reader or node_types.writes_text(node_types.get(divider)):
        meta = d.node(f"meta_{slug}", "llm.extract", b.at("meta"),
                      {"model": meta_model,
                       "ask": [dict(f) for f in _SEED_ASK]})
        # Its ITEMS come from the file side, by the branch's own port.
        # This step works on a FILE, and its only edge used to come from
        # the page projection — so a file-level step was drawn as being
        # fed by a subdivision, which is not where its items come from and
        # not how anybody reads a graph. Nothing about the derivation
        # changed with the edge: several inbound edges are OR-ed
        # (`work._branch_filters`), and what makes this step wait is the
        # TEXT of the parts (`work._kind_scope`), which is found by
        # walking upstream rather than by following one edge.
        d.edge(entry, meta, port)
        # And its GROUNDING from the branch's text producer, on the port
        # that says so: THIS is the reading whose words the extraction
        # reads. A file-level step fed by a page-level one looked like a
        # subdivision feeding a file until the port could say otherwise
        # (2026-09-04) — the items arrive on the edge above, this one
        # names the words.
        d.edge(grounds, meta, into=node_types.P_TEXT)
        # What the model read out of the report is an ATTRIBUTE like any
        # other (2026-08-25), so the projection has to see this step or it
        # cannot be the live answer for `customer` and the four tag
        # facets. One edge per BRANCH into the single `store.attributes` —
        # it is a singleton per pipeline, and two branches cover disjoint
        # files.
        #
        # It beats the filename rules, and by DEPTH rather than by an edge
        # from them: `work.attribute_steps` ranks by `topo_order` over the
        # whole graph and takes the latest first, and this step cannot be
        # ready before the projection it hangs off. An edge from
        # `attr.lookup` would say it more plainly and would be wrong twice
        # — a file its register does not know leaves by `unmatched` and
        # would never be read at all, and that node belongs to no branch,
        # so it would let one branch's files arrive at another's step.
        return meta
    return ""


def _seed_searchable_copy(d: _SeedDrawing, b: _SeedBranch,
                          by_part: dict[str, list[str]]) -> None:
    """The step that makes a searchable copy of a branch's files, and the
    router that sends it only the scans."""
    from mpa_corpus import plugins as contract

    slug, part_type, entry, port = b.slug, b.part_type, b.entry, b.port
    # Whoever makes a searchable copy of the whole file — what lets a
    # reader highlight a hit in an old scan at all. `ocr.tesseract` stood
    # here by name until 2026-08-24, and with it went the clause that
    # decided which files were pending: the engine asked a column it had
    # measured at import (`files.native_chars`) against one threshold,
    # which is a condition only a built-in step could have. Drawn as what
    # it always was — an EDGE. The router says per file whether its text
    # layer is worth reading, and only what leaves by `scan` is OCR'd.
    # Asked of the plugin that CLAIMS this kind of file, not of the whole
    # registry: a searchable copy is made by whoever can open the format.
    # Unscoped, the one plugin that offers OCR would get a step under every
    # branch in the graph, including the branches of formats it cannot
    # read — two nodes doing the same work, one of them on files it has to
    # refuse one by one.
    owner = contract.claimant_of(by_part[part_type][0], "") or slug
    ocr = _rendition_maker(content.FILE, renditions.SEARCHABLE, owner)
    if ocr:
        router, scan_port = "", ""
        for media in by_part[part_type]:
            router, scan_port = _scan_router(media)
            if router:
                break
        # Named after the PLUGIN, not after the part type: both steps work
        # on the whole file, and which files they get is decided by who
        # claims the format. `ocr_page` would read as "OCR the pages".
        # The searchable copy of a scan: a whole-file form somebody opens
        # and reads, which is a different thing to want than a text in the
        # index — and expensive enough (Tesseract over every page) to be
        # worth saying so.
        d.node(f"ocr_{owner}", ocr, b.at("ocr"), aspects=list(_UP_FROM_FULL))
        if router:
            d.node(f"route_{owner}", router, b.at("route"))
            d.edge(entry, f"route_{owner}", port)
            d.edge(f"route_{owner}", f"ocr_{owner}", scan_port)
        else:
            d.edge(entry, f"ocr_{owner}", port)


def _seed_pictures(d: _SeedDrawing, b: _SeedBranch, slugs: dict[str, str],
                   reader: str, grounds: str, vlm_model: str,
                   embed_model: str) -> None:
    """The pictures cut out of a branch's parts, described and projected."""
    divide = b.divide
    # And whoever cuts the PICTURES out of those parts. The engine had two
    # nodes here, `graphics.gate` and `graphics.detect`; they are the PDF
    # plugin's since 2026-08-24 and the seed can no more name them than it
    # can name the divider.
    #
    # The gate is not seeded even where the plugin has one. It existed to
    # keep a text-only part from being RENDERED — the detection cut a PNG
    # per rectangle while it worked, and a part with nothing on it was one
    # rasterised for nothing. Nothing is rendered at detection time any
    # more, so a gate in front of it opens the same document and asks it
    # the same question twice. It stays available as a ROUTING decision,
    # for a graph that wants to send text-only parts somewhere; the default
    # one does not.
    maker = _picture_maker(b.part_type)
    if not maker:
        return
    picture = node_types.get(maker).output_type
    shot = slugs.get(picture) or picture.rsplit("/", 1)[-1]
    detect = d.node(f"detect_{shot}", maker, b.at("detect"))
    d.edge(divide, detect)
    describe = d.node(f"describe_{shot}", "vision.describe", b.at("describe"),
                      {"model": vlm_model})
    d.edge(detect, describe)
    # The description is grounded in the part text, so a change of the
    # reading DOES invalidate it. The detection above it is not: it reads
    # geometry and never looks at the text, which is why it hangs off the
    # divider and a switched text version does not re-cut 13.131 crops for
    # nothing.
    #
    # Only where there is a reader. Without one the divider is already an
    # ancestor by way of the detection, so the edge would restate a
    # dependency the graph has and move a fingerprint for it.
    if reader:
        d.edge(grounds, describe, into=node_types.P_TEXT)
    d.node(f"project_{shot}", "store.item", b.at("pictures"),
           {"model": embed_model},
           aspects={"text": list(_UP_FROM_STANDARD),
                    "vector": list(_UP_FROM_STANDARD)})
    # The words, and with them the crops they are words about.
    d.edge(describe, f"project_{shot}", into=node_types.P_TEXT)


def _seed_derive(d: _SeedDrawing, stating: list[str]) -> None:
    """The one step that computes a value out of the extractions' values."""
    # What is computed rather than read. Drawn only where something states the
    # value it computes FROM — without an extraction nothing says a test date,
    # so a derivation of the year would be a card with a permanent backlog of
    # files it can say nothing about, which is the "template with holes" this
    # function stopped drawing on 2026-08-28.
    #
    # Behind the extractions and in front of the projection, so it beats what
    # it derives from by depth (`work.attribute_steps` takes the latest first)
    # and the projection reaches the extractions THROUGH it — the walk is
    # transitive, so one edge each is the whole wiring.
    if stating:
        derive = d.node("derive", "attr.derive", _SEED_FIXED["derive"],
                        {"derivations": [dict(r) for r in _SEED_DERIVATIONS]})
        for meta in stating:
            d.edge(meta, derive)
        d.edge(derive, "attributes")


def _text_maker(part_type: str) -> str:
    """The node kind that reads a part as a PICTURE, empty for none.

    Three declarations, all of which already exist: the step works on this part
    type, it spends a MODEL (`model_param`) and it produces a text READING of
    what it worked on (`nodes.writes_text`, which is the `derived` tier by
    definition — the projection's own write is not a reading). That is
    exactly "somebody looks at the page and tells us what it says", and it is
    what the seed wants a scan to go through.

    A step that reads the text LAYER — `pdf:blocks` — is not one of these: it
    spends no model, which is the whole difference between reading a page and
    reading a file. Neither is one that PRODUCES something while it reads:
    `pdf:blocks_vlm` spends a model over a page and offers the page's text, but
    what it is for is the blocks, and its text is the by-product. Without that
    fourth condition the two of them are indistinguishable here and the seed,
    finding two candidates, draws neither. Ambiguity is left alone, as in
    `_picture_maker`.
    """
    found = [kind for kind, nt in sorted(node_types.NODE_TYPES.items())
             if nt.plugin and nt.input_type == part_type and nt.model_param
             and node_types.writes_text(nt) and not nt.output_type]
    return found[0] if len(found) == 1 else ""


def _rendition_maker(file_type: str, kind: str, owner: str = "") -> str:
    """The node kind that makes a `kind` copy of a whole file, empty for none.

    Off the declaration a node already carries: a step over the FILE that says
    it produces this rendition (`NodeType.renditions`). "Who OCRs a scan" was
    a name in this function — `ocr.tesseract` — and a name is what a seed
    cannot have once the step belongs to whoever claimed the format.

    `owner` narrows it to one plugin, which is what the seed passes: a step
    over `mpa/file` is offered every file in the corpus, so the plugin that
    OCRs scanned reports would otherwise be drawn under the branch of a format
    it cannot open — twice the work and a step that refuses its input one file
    at a time.

    Ambiguity is left alone, as everywhere else here: two plugins offering a
    searchable copy of the same holdings is a choice the operator makes on the
    canvas, and a seed that picked one would be making it for them silently.
    """
    found = [k for k, nt in sorted(node_types.NODE_TYPES.items())
             if nt.plugin and nt.input_type == file_type and kind in nt.renditions
             and (not owner or nt.plugin.split("@", 1)[0] == owner)]
    return found[0] if len(found) == 1 else ""


def _scan_router(media_type: str) -> tuple[str, str]:
    """The node kind that sorts files of this media type by whether they can be
    read, and the port the unreadable ones leave by. Empty pair for none.

    A step over the FILE, contributed by whoever CLAIMS this kind of file, that
    routes rather than produces — no `output_type`, no text, no model — and has
    a port called `scan`. The port name is the declaration here: a router with
    two nameless outputs says nothing about which side is which, and a seed
    cannot guess.
    """
    from mpa_corpus import plugins as contract

    owner = contract.claimant_of(media_type, "")
    if not owner:
        return "", ""
    found = [k for k, nt in sorted(node_types.NODE_TYPES.items())
             if nt.plugin and nt.plugin.split("@", 1)[0] == owner
             and nt.input_type == content.FILE and not nt.output_type
             and "scan" in nt.outputs]
    return (found[0], "scan") if len(found) == 1 else ("", "")


#: The two arms a per-part text switch has to name to be recognised as one.
#: The port names ARE the declaration, exactly as `scan` is in `_scan_router`:
#: a router with two nameless outputs says nothing about which side is which,
#: and a seed that guessed would send every good page to a vision model or
#: every scan past one.
_NATIVE_PORT, _VLM_PORT = "native", "vlm"


def _text_router(part_type: str) -> tuple[str, str, str]:
    """The node kind that sorts PARTS by whether their own text is worth
    reading, with the two ports it sorts them into. Empty triple for none.

    The per-part sibling of `_scan_router`, and the difference between the two
    is the unit rather than the question. `_scan_router` asks whether a FILE
    needs a searchable copy made, which is a property of the file. This asks
    whether THIS part's letters can be trusted, which is a property of the
    part — a scanned annex in an otherwise digital report needs a model
    although its report does not.

    Recognised off declarations that already exist: contributed, works on this
    part type, ROUTES rather than produces (no `output_type`, no text of its
    own, no model to spend) and offers both arms by name. A step that spent a
    model would not be a switch — it would be the reading itself, and putting
    one in front of the reader is paying twice for the same page.

    Ambiguity is left alone, as everywhere else in the seed: two plugins
    offering a switch over the same parts is a choice the operator makes on
    the canvas.
    """
    found = [k for k, nt in sorted(node_types.NODE_TYPES.items())
             if nt.plugin and nt.input_type == part_type and not nt.output_type
             and not nt.model_param and not node_types.writes_text(nt)
             and _NATIVE_PORT in nt.outputs and _VLM_PORT in nt.outputs]
    if len(found) != 1:
        return "", "", ""
    return found[0], _NATIVE_PORT, _VLM_PORT


def _picture_maker(part_type: str) -> str:
    """The node kind that cuts pictures out of a part of a file, empty for none.

    The same shape of question as `plugins.produces`, one level down: not "who
    makes the pages" but "who makes the things ON a page that the corpus can
    describe". Answered off the two declarations that already exist — a type
    that says it is a subject (`ContentType.described`) and hangs off this part
    type, and the node whose `output_type` is that type.

    Ambiguity is left alone rather than guessed at: two plugins contributing a
    picture type over the same parts is a graph the operator draws, because the
    seed cannot know which of them the holdings want.
    """
    from mpa_corpus import content as types
    from mpa_corpus import plugins as contract

    made = [t for t in types.described_types()
            if types.get(t).parent == part_type]
    return contract.produces(made[0]) if len(made) == 1 else ""


def ensure_seeded(conn=None) -> None:
    """Draw the default pipeline on an instance that has none, and start it.

    Idempotent and cheap after the first run (one COUNT). What it draws is a
    branch per part type some enabled plugin produces, so it has to run after
    the plugins are loaded; on a host with none it draws the file line and
    nothing else. See `_seed_graph`.

    It also STARTS the version it drew and adopts it as the data state. A
    saved graph does not start itself since a run is a version of the
    pipeline, which is what makes "run this version" something an operator
    asks for — but a pipeline the seeding just drew is nobody's draft, and an
    instance that answered its first upload with silence would be waiting on a
    button whose reason has not happened yet.
    """
    own = conn is None
    conn = conn or connect()
    try:
        if conn.execute("SELECT COUNT(*) FROM pipelines").fetchone()[0]:
            return
        settings = app_settings.get_settings(conn)
        graph_nodes, edges = _seed_graph(
            settings["vlm_model"], settings["meta_model"],
            runtime.config().embed_model)
        now = _now()
        conn.execute(
            """INSERT INTO pipelines (name, description, retrieval,
                                      created_at, updated_at)
               VALUES (?,?,?,?,?)""", (DEFAULT_NAME, None, "hybrid", now, now))
        pipeline_id = conn.execute(
            "SELECT id FROM pipelines WHERE name = ?", (DEFAULT_NAME,)
        ).fetchone()[0]
        save_graph(conn, pipeline_id, graph_nodes, edges)

        from mpa_corpus import runs
        run = runs.start(conn, get_pipeline(conn, pipeline_id))
        app_settings.set_setting("active_pipeline_id", str(pipeline_id), conn)
        if run:
            app_settings.set_setting("active_run_id", str(run["id"]), conn)
        _log.info("pipeline %r seeded and started", DEFAULT_NAME)
        conn.commit()
    finally:
        if own:
            conn.close()


def _live_keys(conn) -> set[str]:
    """Every step key something still holds on to: the nodes of the current
    graphs, plus the steps a selectable run pinned. A finished data state holds
    its results exactly like a pipeline does — that is what keeps it choosable
    once the graph it came out of has moved on."""
    from mpa_corpus import runs
    keys = {r[0] for r in conn.execute(
        "SELECT DISTINCT step_key FROM pipeline_nodes")}
    return keys | runs.pinned_keys(conn)


def _computed_keys(conn, pipeline_id: int) -> dict[str, str]:
    """The keys the machine is actually computing for this pipeline: those of
    its newest run, and the draft's only while it has never been started.

    Not the stored head. The head IS the draft since the editor writes as it is
    edited, so comparing against it answered "what has changed since your last
    keystroke" — always nothing. The question the number is for is what
    STARTING this version would cost, and the version before it is a run."""
    from mpa_corpus import runs
    listed = runs.list_runs(conn, pipeline_id)
    for run in listed:
        graph = run.get("graph")
        if isinstance(graph, dict) and graph.get("nodes"):
            return {n["node_id"]: n.get("step_key") or ""
                    for n in graph["nodes"]}
    return {n["node_id"]: n["step_key"]
            for n in graph_of(conn, pipeline_id)["nodes"]}


def cost_preview(conn, pipeline_id: int, graph_nodes: list[dict],
                 edges: list[dict], count=None) -> dict:
    """What starting this draft would cost: per node whose fingerprint moves
    against the running version, how many items the new step has no result
    for.

    This is the number that decides whether a prompt gets touched, and it is
    only computable because the results are step-keyed.

    Two numbers per step, because one alone misled a real decision:

      * `recompute` is the ESTIMATE — the items in the analysis scope, counted
        with the clause the scheduler itself applies (`work.cost_sql`, through
        `work._aspect_clause`): the node's EFFECTIVE gate (`aspects.gates`,
        inherited along the edges, never the raw `pipeline_nodes.aspects`)
        against what the files want (`file_aspects`, resolved from project,
        source, folder and file), minus paused projects and projects outside
        the pipeline's domain.
      * `recompute_ungated` is the UPPER BOUND — every current item of the
        type, as if no scope had been chosen. It was the only number until
        2026-12-16 and read as a forecast: it priced a deep reading of every
        page for a corpus whose gates keep that step to `full`.

    Both count the items there are now, and neither follows a router's
    branches: a step that only sees scans is priced over every page in scope.

    `count(sql, params)` is the host's counter (`backend.data.counts`, "a page
    does not wait for its numbers"): a statement it has not counted yet
    answers None, the row then carries None and the answer `counting`, and
    the page asks again. Without one every statement is counted here, now.
    """
    from mpa_corpus import work
    if count is None:
        def count(sql: str, params: list) -> int | None:
            return int(conn.execute(sql, list(params)).fetchone()[0])
    asked: dict[tuple, int | None] = {}

    def counted(built: tuple[str, list]) -> int | None:
        # The gated and the ungated statement are the same text wherever
        # nothing narrows a step (an unannotated graph): counted once.
        key = (built[0], tuple(built[1]))
        if key not in asked:
            asked[key] = count(built[0], list(built[1]))
        return asked[key]

    domain = _domain_of_pipeline(conn, pipeline_id)
    new_keys = compute_keys(graph_nodes, edges, holdings.sentence(domain))
    old = _computed_keys(conn, pipeline_id)
    still_used = _live_keys(conn)
    # The proposed graph, not the stored one: a visual node's item type comes
    # from its predecessors, the gate of an unannotated node from its
    # consumers, and the preview is asked about wiring that has not been saved
    # yet. The domain because the scope clause keeps to its projects.
    proposed = {"id": pipeline_id, "domain": domain,
                "nodes": graph_nodes, "edges": edges}
    changed = []
    for n in graph_nodes:
        node_id = n["node_id"]
        new_key = new_keys[node_id]
        if old.get(node_id) == new_key:
            continue
        nt = node_types.get(n["kind"])
        node = dict(n)
        gated = work.cost_sql(proposed, node, new_key, gated=True)
        upper = work.cost_sql(proposed, node, new_key, gated=False)
        recompute = total = recompute_ungated = total_ungated = 0
        if gated is not None and upper is not None:
            recompute, total = counted(gated[0]), counted(gated[1])
            recompute_ungated = counted(upper[0])
            total_ungated = counted(upper[1])
        orphan_done: int | None = 0
        old_key = old.get(node_id)
        if old_key:
            before = work.cost_sql(proposed, node, old_key, gated=False)
            if before is not None:
                owed, scope = counted(before[0]), counted(before[1])
                orphan_done = (None if owed is None or scope is None
                               else max(0, scope - owed))
        changed.append({
            "node_id": node_id, "kind": n["kind"],
            "label": n.get("label"),
            "old_key": old_key, "new_key": new_key,
            "recompute": recompute,
            "total": total,
            "recompute_ungated": recompute_ungated,
            "total_ungated": total_ungated,
            # Results of the old step that no other pipeline holds on to.
            "orphaned": orphan_done if old_key not in still_used - {old_key} else 0,
            "has_model": nt.model_param is not None,
        })
    return {"changed": changed,
            "recompute_total": sum(c["recompute"] or 0 for c in changed),
            "recompute_ungated_total": sum(c["recompute_ungated"] or 0
                                           for c in changed),
            "model_steps": sum(1 for c in changed
                               if c["has_model"] and c["recompute"]),
            # Some statement is still being counted (`count` answered None):
            # the sums are partial and the page asks again.
            "counting": any(v is None for v in asked.values())}


# --- Cleanup ------------------------------------------------------------------

#: How long a retired step's results are kept before the sweep takes them.
#: A day, because the point of keeping them at all is that an edit can be
#: undone the same afternoon it was made — not that a corpus carries every
#: fingerprint it ever had.
RETIRED_GRACE_S = 24 * 3600


#: Every surface a step's own key stands on, and so exactly what `gc` collects
#: and `note_retired` has to be able to see. `item_text` is NOT in it because
#: it is deleted a row at a time — `items_fts` is external content over it and
#: a row must leave the index with the text it was indexed under — but it is
#: read alongside when noticing keys.
_STEP_KEYED = (
    # What a step said about a FILE, and what a projection made of it. Both
    # step-keyed since 2026-08-26, so a pipeline that is deleted takes its
    # facets with it instead of leaving them to be filtered on by a data state
    # that no longer exists.
    "file_attributes", "file_field_values", "file_text",
    # The whole file said again — an OCR'd scan, a preview. Was `doc_ocr`, one
    # format's step's own table; the general one holds a plugin's forms too and
    # is cleaned by the same rule.
    "file_renditions", "step_results",
    "item_links", "doc_sections",
    "doc_graphs", "doc_evidence_vectors",
    # The general trio (stage 9). Step-keyed like everything else here, so a
    # plugin's items are cleaned by the same rule as a crop's — no list of
    # types anywhere.
    "item_statements", "item_vectors", "item_visual_vectors",
    # And what a person switched off under that step. It names an answer, so it
    # goes when the answer does. So does the mark that a request computed it.
    "item_exclusions", "item_demands",
)


def note_retired(conn) -> None:
    """Start (or stop) the clock on the steps no pipeline references.

    The clock is needed because nothing else answers "orphaned since when".
    Every derived row carries the time it was WRITTEN, and deleting on that
    would take a year-old result the moment an edit retires its key — which is
    exactly the grace this is supposed to give.

    Reconciled rather than appended, and from the live set rather than from
    whatever the caller thinks changed: a key that comes back — an edit undone,
    a pipeline restored — has its clock removed, and a key nobody noted is
    noted the next time anyone looks. So a path that forgets to call this loses
    the caller a day of grace and nothing else.

    WHAT THE SWEEP CAN COLLECT IS WHAT IT HAS TO BE ABLE TO NOTICE. This asked
    two tables — `step_results` and `items` — and `gc` deletes from sixteen, so
    a key living only in one of the other fourteen was collectable by the
    button and invisible to the timed sweep for ever. That is not a theoretical
    gap: neither a PROJECTION nor an embedding has a completion row
    (`store.item` writes `item_text` and `item_vectors` and nothing else), and
    the fold of the two into one step on 2026-08-28 left every corpus with
    vectors under a key no graph names. They never aged, so they were never
    swept, so a figure went on offering a second vector beside its one text
    with nothing anywhere able to say whose it was.
    """
    live = _live_keys(conn)
    seen: set[str] = set()
    for table in (*_STEP_KEYED, "item_text"):
        seen |= {r[0] for r in conn.execute(
            f"SELECT DISTINCT step_key FROM {table}")}
    seen |= {r[0] for r in conn.execute(
        "SELECT DISTINCT step_key FROM items WHERE step_key IS NOT NULL")}
    seen.discard("")
    noted = {r[0] for r in conn.execute("SELECT step_key FROM retired_steps")}
    for key in sorted(noted & live):
        conn.execute("DELETE FROM retired_steps WHERE step_key = ?", (key,))
    now = _now()
    for key in sorted(seen - live - noted):
        conn.execute("INSERT OR IGNORE INTO retired_steps (step_key,"
                     " retired_at) VALUES (?, ?)", (key, now))
    conn.commit()


def sweep_retired(conn, grace_s: int = RETIRED_GRACE_S,
                  dry_run: bool = False) -> dict[str, int]:
    """Collect what has been orphaned for longer than the grace.

    The automatic half of the cleanup: what a CURRENT pipeline produced is kept
    for ever, intermediates included, and what no pipeline has any more goes a
    day after it stopped being referenced. The button collects the same set
    without waiting.
    """
    note_retired(conn)
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                           time.gmtime(time.time() - max(0, grace_s)))
    aged = {r[0] for r in conn.execute(
        "SELECT step_key FROM retired_steps WHERE retired_at <= ?", (cutoff,))}
    if not aged:
        return {}
    return gc(conn, dry_run=dry_run, keys=aged)


def gc(conn, dry_run: bool = False, keys: set[str] | None = None,
       live: set[str] | None = None) -> dict[str, int]:
    """Delete the results of steps no pipeline references any more. Same
    contract as the former configs.gc(): a change never destroys a state that
    somebody still holds on to.

    Order matters — what was SAID about an item hangs off the item, and
    `items_fts` is external-content over `item_text`, so its rows must go in
    lockstep or the index corrupts.

    `dry_run` counts the same rows and touches none of them, which is what the
    operator is shown before pressing the button. It is the same predicates
    rather than an estimate: a preview that could disagree with the run is
    worse than no preview.

    `keys` narrows the collection to those steps — what the timed sweep passes,
    having decided which orphans are old enough. It never widens: a key that is
    live is not collectable however it got into that set.

    `live` replaces the keys something holds, for a dry run only: what a
    change that has not been written yet would collect (`runs.revise_preview`)."""
    if conn.execute("SELECT COUNT(*) FROM pipelines").fetchone()[0] == 0:
        return {}       # without a pipeline everything would look orphaned
    if live is not None and not dry_run:
        raise ValueError("`live` is for counting what a change would collect")
    live = _live_keys(conn) if live is None else set(live)
    if not live:
        return {}
    ph = ",".join("?" for _ in live)
    params = tuple(sorted(live))
    only, only_params = "", ()
    if keys is not None:
        collect = sorted(set(keys) - live)
        if not collect:
            return {}
        only = f" AND step_key IN ({','.join('?' for _ in collect)})"
        only_params = tuple(collect)
    removed: dict[str, int] = {}
    args = (*params, *only_params)
    removed.update(_gc_step_keyed(conn, ph, only, args, dry_run))
    removed["item_text"] = _gc_item_text(conn, ph, only, args, dry_run)
    # Handed over right before the items are chosen, and again right before
    # they go: a divider may adopt while the text above is dropped, which on
    # a live corpus takes minutes, and an adoption that lands in between
    # would otherwise lose its parts all the same.
    held = _hand_over_divisions(conn, ph, only, args, live, dry_run)
    removed["items"] = _gc_items(
        conn, ph, only, args, dry_run,
        again=lambda: _hand_over_divisions(conn, ph, only, args, live, False)
    ) - (held if dry_run else 0)
    if dry_run:
        return removed
    # The clock stops with the rows it was counting for.
    conn.execute(f"DELETE FROM retired_steps WHERE step_key NOT IN ({ph}){only}",
                 args)
    conn.commit()
    if any(removed.values()):
        _log.info("pipelines cleaned up: %s",
                  ", ".join(f"{k}={v}" for k, v in removed.items() if v))
    return removed


def _gc_step_keyed(conn, ph: str, only: str, args: tuple,
                   dry_run: bool) -> dict[str, int]:
    """`gc` over the step-keyed tables that need no more than a DELETE."""
    removed: dict[str, int] = {}
    for table in _STEP_KEYED:
        # The projection surfaces know an EMPTY key — a row no step claims,
        # read by every data state (`mpa_corpus.projection`). It outlives every
        # pipeline by construction, so it must not be swept as orphaned.
        keeps_unclaimed = table in ("file_field_values", "file_text")
        where = (f" WHERE step_key NOT IN ({ph})"
                 + (" AND step_key != ''" if keeps_unclaimed else "") + only)
        if dry_run:
            removed[table] = conn.execute(
                f"SELECT COUNT(*) FROM {table}{where}", args).fetchone()[0]
            continue
        removed[table] = conn.execute(f"DELETE FROM {table}{where}",
                                      args).rowcount
    return removed


def _hand_over_divisions(conn, ph: str, only: str, args: tuple,
                         live: set[str], dry_run: bool) -> int:
    """Give a retired maker's division to the live step that holds it; the
    number of items that change hands (or would).

    A file is divided once, and a divider arriving at a file already divided
    the same way ADOPTS the parts (`items._adopt`): the ids stay, and the rows
    keep the key of the step that first wrote them. Deleting by that key alone
    took a division a live step had adopted and answered `out` for, leaving a
    file counted as divided with no parts — 1,521 files on 2026-12-20, when a
    re-keyed divider adopted the old sections while `revise` was collecting the
    old key. So before the items go, every part of a file's current division
    whose maker is collected is handed to a live divider of that type with an
    answer for the file; what no live step holds goes as before."""
    from mpa_corpus import copies
    producers = live_dividers(conn, live)
    if not producers:
        return 0
    rows = conn.execute(
        f"SELECT i.id, i.file_id, i.type FROM items i JOIN files f"
        f" ON f.id = i.file_id AND i.file_version = f.content_version"
        f" WHERE i.parent_id IS NULL AND i.step_key IS NOT NULL"
        f" AND i.step_key NOT IN ({ph}){only.replace('step_key', 'i.step_key')}",
        args).fetchall()
    by_type: dict[str, dict[int, list[int]]] = {}
    for row in rows:
        if row["type"] in producers:
            by_type.setdefault(row["type"], {}).setdefault(
                int(row["file_id"]), []).append(int(row["id"]))
    target = content.target_kind(content.FILE)
    bad = ",".join("?" for _ in copies.NOT_AN_ANSWER)
    handed = 0
    for type_id, files in by_type.items():
        keys = sorted(producers[type_id])
        kph = ",".join("?" for _ in keys)
        ids = sorted(files)
        for start in range(0, len(ids), _HAND_OVER_CHUNK):
            chunk = ids[start:start + _HAND_OVER_CHUNK]
            holder: dict[int, str] = {}
            for r in conn.execute(
                    f"SELECT target_id, step_key FROM step_results"
                    f" WHERE step_key IN ({kph}) AND target_kind = ?"
                    f" AND outcome NOT IN ({bad})"
                    f" AND target_id IN ({','.join('?' for _ in chunk)})"
                    f" ORDER BY step_key",
                    (*keys, target, *copies.NOT_AN_ANSWER, *chunk)):
                holder.setdefault(int(r["target_id"]), r["step_key"])
            for file_id, key in holder.items():
                handed += len(files[file_id])
                if not dry_run:
                    _restamp(conn, files[file_id], key)
    if handed and not dry_run:
        _log.info("pipelines cleaned up: %d parts handed to the live step"
                  " that adopted them", handed)
    return handed


#: Files asked about per statement while handing divisions over.
_HAND_OVER_CHUNK = 2000


def _restamp(conn, item_ids: list[int], step_key: str) -> None:
    for start in range(0, len(item_ids), _HAND_OVER_CHUNK):
        chunk = item_ids[start:start + _HAND_OVER_CHUNK]
        conn.execute(
            f"UPDATE items SET step_key = ?"
            f" WHERE id IN ({','.join('?' for _ in chunk)})",
            (step_key, *chunk))


def live_dividers(conn, live: set[str] | None = None) -> dict[str, set[str]]:
    """Part type -> the live step keys of the nodes that divide a file into
    it, from the current graphs and every run's graph alike."""
    live = _live_keys(conn) if live is None else live
    out: dict[str, set[str]] = {}
    for key, kind in _live_kinds(conn).items():
        if key not in live:
            continue
        try:
            nt = node_types.get(kind)
        except KeyError:
            continue        # a kind whose plugin is not loaded makes nothing here
        made = nt.output_type
        if nt.input_type == content.FILE and made and _is_part(made):
            out.setdefault(made, set()).add(key)
    return out


def _live_kinds(conn) -> dict[str, str]:
    """Step key -> node kind, over the current graphs and every run's graph."""
    kinds: dict[str, str] = {r["step_key"]: r["kind"] for r in conn.execute(
        "SELECT step_key, kind FROM pipeline_nodes")}
    for row in conn.execute("SELECT graph FROM pipeline_runs"):
        try:
            graph = json.loads(row["graph"] or "null")
        except ValueError:
            continue
        for n in (graph.get("nodes") or ()) if isinstance(graph, dict) else ():
            if n.get("step_key") and n.get("kind"):
                kinds.setdefault(str(n["step_key"]), str(n["kind"]))
    return kinds


def unknown_kinds(conn) -> set[str]:
    """The node kinds the graphs and runs name that this process does not
    know: a plugin's, while the plugin is not loaded here.

    What a tool asks before it answers about steps. `live_dividers` skips a
    kind it cannot resolve, so a repair run in a process without the plugins
    found no plugin-contributed divider and reported nothing to repair, which
    read as a clean bill rather than as blindness (2026-12-20)."""
    out: set[str] = set()
    for kind in set(_live_kinds(conn).values()):
        try:
            node_types.get(kind)
        except KeyError:
            out.add(kind)
    return out


def _is_part(type_id: str) -> bool:
    try:
        return content.is_part(type_id)
    except (KeyError, LookupError):
        return False


def _gc_item_text(conn, ph: str, only: str, args: tuple,
                  dry_run: bool) -> int:
    """`gc` over the projected text; the number of rows it (would) drop."""
    # The projected text of a step no pipeline has any more. Not in the loop
    # above, because `items_fts` is external-content over `item_text`: a row
    # has to leave the index WITH THE TEXT IT WAS INDEXED UNDER, which is what
    # `projection.drop_item_text` is for. The empty key survives — it belongs
    # to no pipeline and is read by all of them.
    from mpa_corpus import projection
    stale_text = conn.execute(
        f"SELECT item_type, item_id, step_key FROM item_text"
        f" WHERE step_key != '' AND step_key NOT IN ({ph}){only}",
        args).fetchall()
    if not dry_run:
        for row in stale_text:
            projection.drop_item_text(conn, row["item_type"],
                                      int(row["item_id"]), row["step_key"])
    return len(stale_text)


def _gc_items(conn, ph: str, only: str, args: tuple, dry_run: bool,
              again=None) -> int:
    """`gc` over the items dead steps produced; the number it (would) drop."""
    from mpa_corpus import projection
    # Blocks stood here as `page_blocks` and evidence units as
    # `evidence_units`, both with children keyed by ID rather than by step, so
    # both had a chunked read-then-delete of their own. Both are ITEMS since
    # 2026-08-25 — the item cleanup below takes them, their vectors are in the
    # general trio above, and their membership is a step-keyed `item_links` row
    # like every other link. Nothing is left that names an id here.

    # Items a dead step produced, and their projection. Children before
    # parents, for the reason above: `items_fts` is external-content
    # over `item_text`, so a row leaves the index WITH THE TEXT IT WAS INDEXED
    # UNDER before its owner goes. Deleting them the other way round strands
    # entries the search keeps matching, and SQLite only says so much later, as
    # "database disk image is malformed".
    #
    # `step_key IS NOT NULL` is the whole safety of this: a structural item —
    # one that came with the file rather than out of a step — has none, and
    # must survive every pipeline it has never belonged to.
    stale_items = conn.execute(
        f"SELECT id, type FROM items WHERE step_key IS NOT NULL"
        f" AND step_key NOT IN ({ph}){only}",
        args).fetchall()
    if dry_run:
        return len(stale_items)
    for row in stale_items:
        projection.drop_item_text(conn, row["type"], int(row["id"]))
    if again is not None:
        again()
    return conn.execute(
        f"DELETE FROM items WHERE step_key IS NOT NULL"
        f" AND step_key NOT IN ({ph}){only}",
        args).rowcount
