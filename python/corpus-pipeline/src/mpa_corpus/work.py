"""Which items are still open for a step — the queue that is not a queue.

Work stays DERIVED from the index state, exactly as the fixed chain derived it
(`_next_meta_doc`, `_next_figure_page`, `pending_pages`): open is what has no
result row yet. Nothing is pre-materialised, so the worker keeps being
idempotent and resumable, a crash loses nothing, and there is no broker to
operate.

Three things narrow "all items of the unit" down to what a step may actually
touch:

  * **the unit** — a content type, from the node type or from the topology,
  * **the scope of the kind** — a blank page is not embeddable, a report with a
    text layer needs no OCR. Without this the counters would show permanent
    phantom backlogs (359 blank pages, 190 non-scans) and the worker would
    re-examine them forever. The scope reads the step's OWN text version where
    it has one — the projection in `pages.char_count` belongs to the active
    pipeline and says nothing about another pipeline's transcription,
  * **the branch it arrived through** — an edge leaving a non-default port only
    carries the items the upstream step actually routed there. This is what
    makes a conditional graph work at all: the quality analysis sees the
    figures the classifier called difficult, and nothing else.

A unit change on an edge is a real dependency, not a formality: a
document-unit step fed by a page-unit step (metadata off the transcription)
may only see documents whose pages have ALL been settled — otherwise it
extracts from half a transcription and stores the result as final (found on
the live Advanced run 2026-08-17: extracted metadata grounded in partial
qwen-transcriptions). A page-unit step fed by a document-unit one waits for
that document's row. The boundary of a DERIVED item stays structural: a crop
exists only for the detection step that produced it, which the step column its
type declares (`content.ItemStorage.step_column`) already enforces — so a
crop-unit node only ever sees the crops of ITS pipeline's detection, and two
pipelines with different detection parameters do not tread on each other.

Projection steps (`store.item`, `store.attributes`) derive their work here
too: their pending set is "projected value differs from the wanted one", which
makes activation converge through the ordinary scheduler instead of needing a
special pass. Every pipeline runs them — the projection is step-keyed like
everything else derived (`mpa_corpus.projection`), so each holds its own answer
and a research can be pointed at any of them. `active` no longer decides
WHETHER a projection runs, only whether it also refreshes the handful of
COLUMNS on `files`, which are the primary pipeline's copy and are what the
search ladder sorts and lists by.
"""
from __future__ import annotations

from dataclasses import dataclass

from mpa_corpus import aspects, content, domains, exclusions
from mpa_corpus import nodes as node_types

# --- What ONE item of a node is ----------------------------------------------

def item_type(pipeline: dict, node: dict) -> str:
    """The content type of one item of work for THIS node instance.

    For nearly every kind that is the type the catalogue declares. A kind that
    declared a FACET — "anything with a picture" (`ANY_VISUAL`), "any
    subdivision of a file" (`ANY_PART`) — takes it from the topology instead:
    whatever the nearest upstream node produces. So one `vision.describe` on
    the crops of a PDF and another on standalone photographs are the same kind,
    different types, and different steps, because `step_key` hashes a node's
    predecessors.

    Cached into the node dict on first ask. The graphs are twenty nodes and the
    walk is cheap, but this is asked once per node per scheduler tick and the
    answer cannot change without the graph being reloaded.

    Falls back when nothing upstream answers the facet — `mpa/page` for a part
    and `mpa/file` for a picture. That is not a guess about intent: a node with
    no producing predecessor has no items at all (`item_source_key` returns
    None and the derivation stops), so the fallback only has to be a REGISTERED
    type for the SQL builders to stay total.

    The two are different because the engine's own types are. It still declares
    a PART — `mpa/page`, whose name is in citations that have been handed out —
    so a part facet has a built-in of the right shape to name. It declares no
    PICTURE any more: the crops went to the PDF plugin with the detection that
    makes them (2026-08-24), and a picture type only exists while some plugin
    contributing one is enabled. Naming one here would be the host holding an
    opinion about whose pictures are the default kind, so it names the type
    every host has instead.
    """
    cached = node.get("item_type")
    if cached:
        return cached
    try:
        nt = node_types.get(node["kind"])
    except KeyError:
        # A kind nobody registered — a graph naming a plugin's node while that
        # plugin is disabled. It has no items either way.
        return content.FILE
    resolved = nt.input_type
    if resolved in node_types.FACETS:
        found = upstream_item_types(pipeline, node)
        resolved = found[0] if found else facet_fallback(resolved)
    node["item_type"] = resolved
    return resolved


def facet_fallback(facet: str) -> str:
    """A registered type of the right shape for a facet nothing answers.

    Its own function because three callers need the same answer and used to
    each carry it: the derivation, the cost preview and the run view. They
    disagreed the moment the engine stopped owning a picture type, and the
    disagreement is invisible — a step reports 0 % done instead of failing.
    """
    if facet in (node_types.ANY_PART, node_types.ANY_ITEM):
        return content.PAGE
    return content.FILE


def upstream_item_types(pipeline: dict, node: dict) -> list[str]:
    """Every type ANSWERING THIS NODE'S FACET that reaches it, nearest first.

    Usually one, and then that is the node's item type. More than one is an
    AMBIGUOUS graph — a describe step fed both a detection's crops and an
    extraction's photographs — and the honest answer is not to pick: a step
    works on one type, `step_results` is keyed by (kind, id), and resolving it
    silently would settle one type's items against the other's ids. So the
    list is returned whole and `graph.validate` refuses the graph with a
    reason; `item_type` takes the first only so that the SQL builders stay
    total on a draft that is still being wired.

    **A node that MAKES items beats one that merely works on them**, and that
    is not a tiebreak — it is the difference between the two kinds of edge a
    graph has. The established wiring runs the page projection into the
    describe step, because a crop is described with the text of the page it was
    cut from: that edge carries GROUNDING, not items. Under `ANY_DESCRIBED` a
    page did not answer this question at all, so the edge was invisible here;
    under the widest facet it answers, and in the Advanced graph it answers
    from exactly the same distance as the detection that made the crops
    (describe <- structure <- detect, describe <- project <- transcribe). So
    distance cannot tell them apart and does not have to: `detect` produces a
    type it did not read and `transcribe` does not, which is the same
    definition of "made" that `item_source_key` uses one function down.

    Two PRODUCERS is still ambiguity and still refused — that is the case this
    rule exists to keep refusing.

    A node whose predecessor is itself polymorphic keeps walking — a chain of
    describe -> review -> classify resolves to whatever produced the items at
    the head of it.
    """
    try:
        facet = node_types.facet_of(node["kind"])
    except KeyError:
        return []
    answers = {node_types.ANY_PART: content.is_part,
               node_types.ANY_DESCRIBED: content.is_described,
               node_types.ANY_VISUAL: content.is_visual,
               node_types.ANY_ITEM: content.is_indexed_item}[facet]
    made: list[str] = []       # answered by a node that PRODUCES the type
    worked: list[str] = []     # answered by a node that only works on it
    seen = {node["node_id"]}
    frontier = _from_nodes(pipeline, node["node_id"], node_types.P_ITEMS)
    while frontier:
        nxt = []
        for current in frontier:
            if current in seen:
                continue
            seen.add(current)
            n = _node(pipeline, current)
            if n is None:
                continue
            nt = _kind_of(n)
            if nt is None:
                continue
            produced = nt.output_type or nt.input_type
            if produced not in node_types.FACETS and answers(produced):
                into = made if (nt.output_type
                                and nt.output_type != nt.input_type) else worked
                if produced not in into:
                    into.append(produced)
                continue      # its own upstream is behind a producer already
            nxt.extend(_from_nodes(pipeline, current, node_types.P_ITEMS))
        frontier = nxt
    return made or worked


def item_source_key(pipeline: dict, node_id: str,
                    unit: str | None = None) -> str | None:
    """step_key of the step that MADE the items this node reads.

    A crop exists because a detection produced it and a picture exists
    because an extraction did; either way a
    node downstream of one detection must not see the other's items, and the
    filter that enforces it is the `step_column` the content type declared.

    "Made" is "produced a different type than it read" — which is what a
    producer IS, and which needs no list of kind names to recognise. Without
    one upstream a node of a produced type has no items, and the derivation
    says so by returning None.

    Say WHICH type you are asking about wherever you know it — see
    `item_source_node`.
    """
    node = item_source_node(pipeline, node_id, unit)
    return node["step_key"] if node else None


def item_source_node(pipeline: dict, node_id: str,
                     unit: str | None = None) -> dict | None:
    """The node that MADE the items this one reads, or None.

    The same walk `item_source_key` wants its answer out of, handed back whole
    because one caller needs the node and not only its key: a vector channel
    has to say WHICH TYPE it holds, and for a step that works over a file and
    embeds what was made inside it (`embed.evidence`) the type is not the one
    the step declares — it is the one the maker above it declares.

    `unit` is the type whose items are being asked about, and a caller that
    knows it should pass it: then only a step that makes THAT type answers,
    and the walk goes past the others. Without it the answer is the nearest
    producer of anything, which is only safe in a graph where there is one.

    The standard graph stopped being one on 2026-08-24, when the divider moved
    into a plugin: from `describe_figure` the walk reaches `divide_page`
    (a file into pages) through the priming edge that comes from the page
    projection, and returned it. Every step of the figure branch then asked
    for crops carrying the DIVIDER's step_key, of which there are none. Live
    on the first Postgres deployment (2026-08-25): 32 crops detected and
    stored, `describe_figure`, `project_figure` and `embed_figure` each with a
    scope of zero, no error anywhere, and the branch simply never ran.
    """
    seen, stack = set(), [node_id]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        n = _node(pipeline, current)
        if n is None:
            continue
        if current != node_id:
            try:
                nt = node_types.get(n["kind"])
            except KeyError:
                nt = None
            if (nt is not None and nt.output_type
                    and nt.output_type != nt.input_type
                    and (unit is None or _makes_unit(pipeline, n, nt, unit))):
                return n
        stack.extend(_from_nodes(pipeline, current, node_types.P_ITEMS))
    return None


def _makes_unit(pipeline: dict, node: dict, nt, unit: str) -> bool:
    """Does this producer make items of `unit`?

    A concrete output type answers itself; a facet (`*item`, `*described`) is
    resolved the way every other question about a node's type is."""
    if nt.output_type == unit:
        return True
    if nt.output_type not in node_types.FACETS:
        return False
    try:
        return item_type(pipeline, node) == unit
    except Exception:      # noqa: BLE001 — an unresolvable node makes nothing
        return False


def _produced_by(pipeline: dict, node: dict, unit: str, alias: str = "u"
                 ) -> tuple[str, list]:
    """Restriction to the items of `unit` that THIS node's branch produced.

    Two facts, and the second one is easy to miss. A DERIVED item — a crop, a
    picture an extraction made — carries the step that made it, and a node
    downstream of one producer must not see another producer's items. A
    STRUCTURAL item carries no step at all: it came with the file, nobody
    derived it, and it belongs to every pipeline equally.

    So the clause is "mine or nobody's", and a node with no producer upstream
    sees only the structural ones. For a crop, whose step column is never null,
    that second branch selects nothing — which is exactly what the figure-only
    rule this replaces did by returning no query at all.
    """
    store = content.storage(unit)
    if not store.step_column:
        return "", []
    source_key = item_source_key(pipeline, node["node_id"], unit)
    column = f"{alias}.{store.step_column}"
    if source_key is None:
        return f" AND {column} IS NULL", []
    return f" AND ({column} IS NULL OR {column} = ?)", [source_key]


def _from(type_id: str, alias: str = "u") -> tuple[str, str, str, list]:
    """(table, id column, extra WHERE, params) for the items of a content type.

    The type declares this now (`content.ItemStorage`), so the derivation no
    longer knows that exactly three kinds exist. The three built-ins name their
    own narrow tables and everything else names `items` with a type filter —
    which is what a plugin type gets without saying anything at all."""
    store = content.storage(type_id)
    where = store.where.format(alias=alias) if store.where else ""
    return store.table, store.id_column, where, list(store.params)

# completion predicate -> (table, id column).
#
# **These are NARROW FAST PATHS, not the general mechanism.** The general
# one is C_GENERIC: the step writes a `step_results` row and the derivation asks
# whether that row exists. Every kind added from here on — every plugin kind —
# uses it and needs nothing in this map.
#
# The plan wanted these collapsed into the generic predicate at stage 2, with
# the narrow ones kept "only where a measurement says the generic one is too
# slow". The measurement was run (2026-08-21, a synthetic corpus of 2 280 files
# / 91 200 pages / 131 000 figures, an order of magnitude over the real one):
#
#     steady state, all pages done   narrow  19 ms   generic  49 ms
#     half a run in flight           narrow  30 ms   generic  38 ms
#
# 2.6x, and both are tens of milliseconds — on speed alone the collapse would
# be fine. It is the OTHER finding that settles it: these steps do not write
# `step_results` rows at all, they write their own table and nothing else.
# Collapsing the predicate without changing the writers makes every narrow step
# report its whole corpus as pending; changing the writers means recording a
# second copy of a fact the narrow table already holds, one row per (item,
# step), for every item in the corpus and every pipeline variant of it.
#
# Two are left of the twelve. Everything else that had one — the pages, the
# crops, the OCR marker, the metadata twins — became an item, a statement or an
# attribute and settles through `step_results` like a plugin's step does.
#
# So they stay. What was actually wrong was that the derivation KNEW the list —
# that part is gone (see `_from`), and a new kind never touches this map.
_COMPLETION = {
    node_types.C_DOC_GRAPH: ("doc_graphs", "file_id"),
    node_types.C_DOC_EVIDENCE: ("doc_evidence_vectors", "file_id"),
}

#: The three predicates a VISUAL step completes into. They are absent from the
#: map above because they do not name a table: an item's TYPE does
#: (`content.DerivedStorage`), and a type is free to declare tables of its own.
_BY_TYPE = {
    node_types.C_STATEMENT: "statements",
    # A merge writes a reading like any other producer, so ARRIVAL and the
    # final-error lookup resolve exactly as they did. Only its PENDING set is
    # different, and that is handled in `pending_sql` — see `_composed_sql`.
    node_types.C_COMPOSED: "statements",
    node_types.C_VECTORS: "vectors",
    node_types.C_VISUAL_VECTORS: "visual_vectors",
}


def _completion_of(predicate: str, type_id: str
                   ) -> tuple[str, str, str, list] | None:
    """(table, id column, extra ON clause, params) for a completion predicate.

    The extra clause is what a general table needs and a narrow one does not:
    `item_statements` holds every type's statements, so a row only counts when
    its `item_type` matches. `{alias}` is the row alias of the completion
    table."""
    channel = _BY_TYPE.get(predicate)
    if channel is not None:
        table, id_col = getattr(content.derived(type_id), channel)
        return table, id_col, "{alias}.item_type = ?", [type_id]
    entry = _COMPLETION.get(predicate)
    if entry is None:
        return None
    return entry[0], entry[1], "", []


def _incoming(pipeline: dict, node_id: str) -> list[dict]:
    return [e for e in pipeline["edges"] if e["to_node"] == node_id]


def _through(pipeline: dict, node_id: str, port: str) -> list[dict]:
    """The inbound edges a walk asking about `port` may follow.

    Every walk over a node's upstream used to take all of them, because every
    kind had one in-port and the question "what reaches me" had one answer.
    Two questions arrive at a step (`nodes.P_IN` / `nodes.P_TEXT`), and what
    reaches it by one is no answer at all to the other: the divider that made
    the pages is not a candidate reading of them, and the transcription is not
    what says which items exist.

    A walk about the SUBJECT (`in`, `items`) takes everything except what
    arrived on `text`. That is the half a port list alone cannot express: a
    kind declaring `in` and `text` is asked about `items`, which it does not
    have, and answering "then take everything" would walk the reading edge as
    if it delivered the items — which is exactly the confusion the ports were
    added to end.

    A node without the port at all answers with everything, and so does a node
    that has the port with NOTHING on it. Both want the old answer rather than
    no answer: a graph being drawn is half-wired for as long as somebody is
    drawing it, and an edge left on `in` means both. Answering with an empty
    list there would resolve a type to the facet fallback and report a step
    with no backlog, which is the failure mode this whole area keeps
    producing.
    """
    node = _node(pipeline, node_id)
    nt = _kind_of(node) if node is not None else None
    inbound = _incoming(pipeline, node_id)
    if nt is None:
        return inbound
    if port not in nt.inputs:
        if port in (node_types.P_IN, node_types.P_ITEMS) \
                and node_types.P_TEXT in nt.inputs:
            # The subject, asked of a kind that names its subject port
            # differently: everything the reading port did not bring.
            return [e for e in inbound
                    if (e.get("to_port") or "in") != node_types.P_TEXT] or inbound
        return inbound
    return [e for e in inbound
            if (e.get("to_port") or "in") == port] or inbound


def _from_nodes(pipeline: dict, node_id: str, port: str) -> list[str]:
    """`_through`, as the node ids a frontier is seeded with — in the order
    of the edges' precedence (`_ranked`)."""
    return [e["from_node"] for e in _ranked(_through(pipeline, node_id, port))]


def _ranked(edges: list[dict]) -> list[dict]:
    """Edges into one node, the one with the higher `precedence` first, the
    rest in the order the graph keeps them.

    Which reading a merge takes is the nearest one that says something
    (`statement_steps`). Two readings of the same page one edge away from it
    are equally near — Tesseract's for every scanned page and a model's for
    the weak ones — and breadth-first distance cannot rank them. What ranked
    them was the order the edges were loaded in, which is their node ids
    sorted: renaming a card changed the text of the holdings (2026-09-13,
    6.8 of the design of the analysis scope). The graph says it now, on the
    edge: higher first, 0 for no preference, ties as before.

    Not in any step key. A merge, a projection and a cut compare what they
    hold with what their inputs offer (`C_COMPOSED`, `_projection_sql`), so a
    changed precedence re-composes exactly the items whose winner changed and
    nothing else; `runs.graph_key` carries it so the draft reads as a new
    version."""
    return sorted(edges, key=lambda e: -int(e.get("precedence") or 0))

def _node(pipeline: dict, node_id: str) -> dict | None:
    return next((n for n in pipeline["nodes"] if n["node_id"] == node_id), None)


def _kind_of(node: dict):
    """The declaration of a node's kind, or None where nobody registered it.

    Every walk over a node's UPSTREAM goes through this. A stale node — a
    disabled plugin's, or one whose kind was renamed under a graph that was not
    re-saved — must not decide anything about the live steps below it: the
    walks ask "did this produce a text", "does this write attributes", and the
    honest answer for a kind nobody can describe is no. Raising instead took
    the whole derivation down, which is a graph that cannot run because of a
    node that was not going to run either way.
    """
    try:
        return node_types.get(node["kind"])
    except KeyError:
        return None


def projection_step(pipeline: dict, unit: str) -> str:
    """The step that PUBLISHES items of this type in this pipeline — the
    `step_key` every projected row of that type is written under.

    Asked of the pipeline and not of the topology above a node, because there
    is at most one per type in a graph (`NodeType.singleton`) and because the
    callers are not all downstream of it: a divider projects the text it found
    while dividing, and it does so on behalf of the step that owes the row.
    That is what keeps a part a search hit from the moment it exists, and it is
    the same row `store.item` later rewrites rather than a second one beside it.

    Empty when the graph has no projection for that type. Then nobody claims
    the rows, which every data state can read — see `mpa_corpus.projection`."""
    for node in pipeline.get("nodes") or []:
        if node.get("kind") != "store.item":
            continue
        try:
            if item_type(pipeline, node) == unit:
                return node.get("step_key") or ""
        except Exception:      # noqa: BLE001 -- an unresolvable node is not it
            continue
    return ""


def projection_steps(pipeline: dict) -> list[str]:
    """Every step this graph publishes text under — what a data state scopes a
    keyword search by, the way `graph.vector_channels` scopes the dense arms."""
    return [n["step_key"] for n in (pipeline.get("nodes") or [])
            if n.get("kind") == "store.item" and n.get("step_key")]


def attribute_projection_steps(pipeline: dict) -> list[str]:
    """The same for what is KNOWN about a file: the steps whose rows in
    `file_field_values` a filter on a field reads."""
    return [n["step_key"] for n in (pipeline.get("nodes") or [])
            if n.get("kind") == "store.attributes" and n.get("step_key")]


def statement_step(pipeline: dict, node_id: str) -> str | None:
    """step_key of the text feeding this node — the nearest upstream step that
    declares it offers one (breadth-first, so the closest wins)."""
    steps = statement_steps(pipeline, node_id)
    return steps[0] if steps else None


def upstream_part_type(pipeline: dict, node_id: str) -> str:
    """The PART type a file-level step reads its text in — pages for a PDF,
    sheets for a spreadsheet, sections for a Word document.

    Asked of the topology and not of the word `pages`, because a file divided
    into sheets has no pages and a metadata step over one would otherwise wait
    forever for rows that cannot exist.

    Two kinds of node answer, nearest first. One that WORKS on parts — a
    reader, a composition, a projection a graph hung the step off. And one
    that MAKES them: a divider works on the file, and in a branch with no
    second reader it is the only text producer there is, so the metadata step
    hangs straight off it (`graph._seed_graph`, "no reader"). Until 2026-10-04
    only the first counted, the walk went past the divider to the file router,
    and the step fell back to `mpa/page` — for a Word document or a workbook
    that is a type it has none of, and the step's backlog was silently zero.

    `mpa/page` when nothing upstream answers, as before: a step with no part
    anywhere above it has no text to read either way."""
    seen, frontier = {node_id}, [e["from_node"]
                                 for e in _incoming(pipeline, node_id)]
    while frontier:
        nxt = []
        for current in frontier:
            if current in seen:
                continue
            seen.add(current)
            n = _node(pipeline, current)
            if n is None:
                continue
            works_on = item_type(pipeline, n)
            if content.is_part(works_on):
                return works_on
            nt = _kind_of(n)
            if nt is not None and nt.output_type \
                    and content.is_part(nt.output_type):
                return nt.output_type
            nxt.extend(e["from_node"] for e in _incoming(pipeline, current))
        frontier = nxt
    return content.PAGE


def merges(pipeline: dict) -> dict[str, list[str]]:
    """{step key of a merge: its own candidate steps, nearest first}.

    A merge is a node whose answer is a copy of one of its inputs — its
    completion says so (`C_COMPOSED`: done when it matches what its inputs
    offer). What `statements.origin_of` walks through to find whose words a
    published text is.
    """
    out: dict[str, list[str]] = {}
    for node in pipeline.get("nodes") or []:
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            continue
        if nt.completion == node_types.C_COMPOSED and node.get("step_key"):
            out[node["step_key"]] = statement_steps(pipeline, node["node_id"])
    return out


def statement_steps(pipeline: dict, node_id: str) -> list[str]:
    """Every upstream step that offers a text for this node's items, NEAREST
    FIRST — the precedence a projection publishes by and an embedding embeds by.

    Breadth-first distance is the precedence, and among readings at the same
    distance the `precedence` of the edge they arrive by (`_ranked`): at the
    projection of the Advanced graph the human decision (one edge away) beats
    the quality analysis (two),
    which beats the first interpretation (four); on the text spine the OCR pass
    beats the text layer it was routed away from. Derived from the wiring and
    from `nodes.writes_text`, never from a role or a list of kinds — a graph
    without a review simply resolves to its describe step, and a plugin's step
    takes part by declaring `text=True`.

    This was two functions, `text_step_keys` here and `statement_steps` below
    it, differing in nothing but which membership test they applied. Branch
    routing is why it returns all of them rather than the nearest: routed
    producers cover disjoint items and each has rows only for its share.
    """
    order: list[str] = []
    seen = {node_id}
    frontier = _from_nodes(pipeline, node_id, node_types.P_TEXT)
    while frontier:
        level, nxt = [], []
        for current in frontier:
            if current in seen:
                continue
            seen.add(current)
            n = _node(pipeline, current)
            if n is None:
                continue
            nt = _kind_of(n)
            if nt is not None and node_types.writes_text(nt) \
                    and n["step_key"] not in order:
                level.append(n["step_key"])
            nxt.extend(_from_nodes(pipeline, current, node_types.P_TEXT))
        order.extend(level)
        frontier = nxt
    return order


def reading_steps(pipeline: dict, node_id: str) -> list[tuple[str, str]]:
    """`statement_steps`, with the item type each reading is OF.

    The keys alone are enough for a step that reads the readings of its own
    items — it asks for its own type and gets the row or does not. A step that
    PAIRS a text with a part has to know the level the words come from: the
    same type is adopted, a type below is assembled out of its pieces, a type
    above is inherited. Which is a question about the producing node, so it
    travels with the key rather than being asked again by id.
    """
    out: list[tuple[str, str]] = []
    for key in statement_steps(pipeline, node_id):
        node = next((n for n in pipeline["nodes"]
                     if n.get("step_key") == key), None)
        if node is None:
            continue
        try:
            out.append((key, item_type(pipeline, node)))
        except Exception:      # noqa: BLE001 — an unresolvable node reads nothing
            continue
    return out


def layout_steps(pipeline: dict, node_id: str) -> list[tuple[str, str]]:
    """The upstream block-producing steps as `(step_key, block type)`, nearest
    first — where the semantic step and the assembly read a page's blocks from.
    Branch-routed producers cover disjoint pages, so per page the first step
    that has rows wins.

    Found by DECLARATION (`nodes.writes_blocks`), not by name. It was a tuple
    of two kinds here — `("layout.native", "layout.paddle")` — which is the
    same shortcut `_STATEMENT_KINDS` was: a plugin contributing a block
    producer would have written perfectly good items that neither the link
    step nor the assembly would ever look at. The type comes with the step
    because ids are per type and the reader has to say which one it is asking
    about."""
    order: list[tuple[str, str]] = []
    seen = {node_id}
    keys: set[str] = set()
    frontier = [e["from_node"] for e in _ranked(_incoming(pipeline, node_id))]
    while frontier:
        level, nxt = [], []
        for current in frontier:
            if current in seen:
                continue
            seen.add(current)
            n = _node(pipeline, current)
            if n is None:
                continue
            nt = _kind_of(n)
            if (nt is not None and node_types.writes_blocks(nt)
                    and nt.output_type and n["step_key"] not in keys):
                keys.add(n["step_key"])
                level.append((n["step_key"], nt.output_type))
            nxt.extend(e["from_node"]
                       for e in _ranked(_incoming(pipeline, current)))
        order.extend(level)
        frontier = nxt
    return order


def find_upstream(pipeline: dict, node_id: str, kind: str) -> dict | None:
    """Nearest upstream node of a kind (breadth-first) — the graph lookup the
    document-graph executors resolve their producing steps with."""
    seen, queue = {node_id}, [e["from_node"]
                              for e in _incoming(pipeline, node_id)]
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        n = _node(pipeline, current)
        if n is None:
            continue
        if n["kind"] == kind:
            return n
        queue.extend(e["from_node"] for e in _incoming(pipeline, current))
    return None


def attribute_steps(pipeline: dict, node_id: str) -> list[str]:
    """The attribute-writing steps upstream of a node, LATEST FIRST.

    The last word wins: a lookup that refines what a filename rule guessed
    sits downstream of it, so its `project` beats the rule's — without either
    node naming the other, and without this function knowing what a lookup is.
    Membership comes off the node type's `writes_attributes` flag, so a
    plugin's derivation is projected like a built-in one.

    Precedence is the graph's own TOPOLOGY, not breadth-first distance the way
    `statement_steps` reads it. The difference matters here because the
    sensible wiring gives the projection an edge from every attribute step
    (a file whose number the register does not know still has a document type
    worth showing), which puts them all one edge away and would leave the
    order to however the edges came out of the database.
    """
    from mpa_corpus.graph import topo_order

    found: set = set()
    seen = {node_id}
    frontier = [e["from_node"] for e in _incoming(pipeline, node_id)]
    while frontier:
        nxt = []
        for current in frontier:
            if current in seen:
                continue
            seen.add(current)
            n = _node(pipeline, current)
            if n is None:
                continue
            nt = _kind_of(n)
            if nt is not None and nt.writes_attributes:
                found.add(current)
            nxt.extend(e["from_node"] for e in _incoming(pipeline, current))
        frontier = nxt
    if not found:
        return []
    order = topo_order([n["node_id"] for n in pipeline["nodes"]],
                       pipeline["edges"])
    rank = {nid: i for i, nid in enumerate(order)}
    latest = sorted(found, key=lambda nid: rank.get(nid, 0), reverse=True)
    keys, out = {n["node_id"]: n["step_key"] for n in pipeline["nodes"]}, []
    for nid in latest:
        key = keys.get(nid)
        if key and key not in out:
            out.append(key)
    return out


def _embeddable_clause(pipeline: dict, node: dict, params: dict
                       ) -> tuple[str, list]:
    """The items of this step that have a text worth a vector.

    A `store.item` with its vector half on still PUBLISHES every item
    it is responsible for; what this narrows is only which of them it
    embeds. That separation is the point of merging the two steps: as
    two nodes the threshold was a scope, so an item under it vanished
    from the embedding step entirely, and the two steps disagreed about
    how many items there even were.

    An item with nothing worth embedding — a blank page, a stamp, a crop
    with no caption and no description yet — would otherwise sit in
    pending forever: always scheduled, never done. Judged against what
    THIS step would embed and not against the active projection, so a
    second pipeline is not held to the first one's decisions.
    """
    # Two clauses, because there are two places a text can come from, and
    # they were a node apiece before the merge: `embed.pages` looked at the
    # candidate its OWN branch produced, `embed.figures` at what the item's
    # maker had already published. Both are true of both, and keeping them
    # apart is what keeps the first one honest — the projection is the
    # ACTIVE pipeline's text, so a second pipeline judged against it would
    # embed a page its own transcription came back empty for.
    min_chars = int(params.get("min_chars") or 0)
    unit = item_type(pipeline, node)
    steps = statement_steps(pipeline, node["node_id"])
    # What the MAKER already knew — a crop's caption, a table's exact cell
    # text. It is in the projection from the moment the item exists and no
    # step of any pipeline republishes it. It used to be two columns on
    # `figures`, so the clause was written for one type and every other
    # picture with a caption and no description sat in pending for good.
    published = projection_step(pipeline, unit)
    alternatives = ["EXISTS (SELECT 1 FROM item_text it"
                    " WHERE it.item_type = ? AND it.item_id = u.id"
                    " AND it.step_key = ? AND LENGTH(it.label) >= ?)"]
    params_out: list = [unit, published, min_chars]
    if steps:
        table, id_col = content.derived(unit).statements
        ph = ",".join("?" for _ in steps)
        # No threshold, no length: `LENGTH` detoasts every reading it asks.
        long_enough = " AND LENGTH(COALESCE(ts.text, '')) >= ?" \
            if min_chars > 0 else ""
        alternatives.append(
            f"EXISTS (SELECT 1 FROM {table} ts WHERE ts.{id_col} = u.id"
            f" AND ts.item_type = ? AND ts.step_key IN ({ph}){long_enough})")
        params_out.extend([unit, *steps, *([min_chars] if min_chars > 0 else [])])
    else:
        # Nothing upstream offers a text: what the item ARRIVED with is the
        # only one there is. A divider projects its parts' text there and
        # then, so there is no candidate step to point at.
        alternatives.append(
            "EXISTS (SELECT 1 FROM item_text it WHERE it.item_type = ?"
            " AND it.item_id = u.id AND it.step_key = ?"
            " AND LENGTH(it.text) >= ?)")
        params_out.extend([unit, published, min_chars])
    return " AND (" + " OR ".join(alternatives) + ")", params_out


def _kind_scope(pipeline: dict, node: dict, params: dict) -> tuple[str, list]:
    """Extra WHERE fragment on the unit table for kinds that cannot touch every
    item. Empty string = the whole unit is in scope."""
    kind = node["kind"]
    if kind == "embed.evidence":
        # Only documents whose assembly produced at least one unit — a report
        # that yielded none has nothing to embed and must not sit in pending
        # forever. (The assembly marker itself is the arrival condition.)
        n = find_upstream(pipeline, node["node_id"], "docgraph.assemble")
        if n is None:
            return " AND 1=0", []
        return (" AND EXISTS (SELECT 1 FROM items i"
                " WHERE i.file_id = u.id AND i.type = ? AND i.step_key = ?)"), \
            [content.EVIDENCE, n["step_key"]]
    if kind == "llm.extract":
        # Needs text to read — the text version this step actually reads, in
        # the PARTS that produced it. Which parts those are comes from the
        # upstream text step, not from the word `pages`: a file divided into
        # sheets has its text in sheets, and a metadata step over one would
        # otherwise wait forever for pages that do not exist.
        step = statement_step(pipeline, node["node_id"])
        unit = upstream_part_type(pipeline, node["node_id"])
        table, id_col, type_where, type_params = _from(unit, alias="p")
        # An unknown type has no table to ask about — no clause, not a guess
        # at a column name.
        file_col = content.storage(unit).file_column if content.known(unit) else ""
        if not file_col:
            return "", []
        belongs = f"p.{file_col} = u.id"
        if type_where:
            belongs += f" AND {type_where}"
        if step:
            text_table, text_id = content.derived(unit).statements
            return (f" AND EXISTS (SELECT 1 FROM {table} p"
                    f" JOIN {text_table} ts ON ts.{text_id} = p.id"
                    f" AND ts.step_key = ? AND ts.item_type = ?"
                    f" WHERE {belongs} AND ts.text_key IS NOT NULL)"), \
                [step, unit, *type_params]
        # No text step upstream: what this branch published is the only text
        # there is. Its own branch's, not whatever the primary pipeline shows
        # — the same reason the clause above is judged against this step's
        # candidates and not against the projection.
        return (f" AND EXISTS (SELECT 1 FROM {table} p"
                " JOIN item_text it ON it.item_type = ? AND it.item_id = p.id"
                " AND it.step_key = ?"
                f" WHERE {belongs} AND it.text_key IS NOT NULL)"), \
            [unit, projection_step(pipeline, unit), *type_params]
    return "", []


def _branch_filters(pipeline: dict, node_id: str) -> tuple[str, list]:
    """Restriction to the items that have actually ARRIVED at this node.

    An item reaches a step only when its predecessor finished it — through the
    port this edge leaves by. Two cases:

      * a branch port (`schwierig`, `conflict`, …) requires the recorded outcome,
      * the default `out` port requires the predecessor's own completion.

    Without the second half every downstream node would claim the entire corpus
    as pending: a cross-check would report 13.131 open figures before the
    quality analysis it hangs off had produced a single one.

    Pass-through nodes (sources, merges, the projections) have no per-item state
    of their own, so the search continues through them to the steps that do.
    Several inbound edges are OR-ed — a step reached by two branches sees the
    union, which is what makes a merge behave like a merge.
    """
    node = _node(pipeline, node_id)
    if node is None:
        return "", []
    unit = item_type(pipeline, node)
    clauses, params = [], []
    for e in _through(pipeline, node_id, node_types.P_TEXT):
        clause, p = _arrival_clause(pipeline, e["from_node"],
                                    e.get("from_port") or "out", unit, set())
        if clause:
            clauses.append(clause)
            params.extend(p)
    if not clauses:
        return "", []
    return " AND (" + " OR ".join(clauses) + ")", params


def _aspect_clause(pipeline: dict, node: dict, unit: str,
                   channel: str = aspects.BASE, alias: str = "u",
                   ungated: bool = False) -> tuple[str, list]:
    """Restriction to the files this step is analysed FOR (`mpa_corpus.aspects`).

    ONE function, called from all four places that derive a step's work, and
    that is the point of it existing rather than being written out four times:

      * `pending_sql`      — the numerator,
      * `scope_sql`        — the DENOMINATOR of every progress bar,
      * `_projection_sql`  — both of the above for a publish, via `_base`,
      * `_vector_pending_sql` — the vector half, on its own channel.

    Gate the numerator alone and a switched-off file stays in the denominator
    for ever: the run reads 40 %, closes, and nothing it counts can be trusted
    again. `test_a_gate_counts_on_both_sides.py` is the guard.

    A node nothing gates produces no clause, so a graph without annotations pays
    nothing at all for this.

    The column reaching the file is a DECLARATION (`ItemStorage.file_column`),
    never spelled here — a type hanging off another item reaches its file
    through the same one, which is the lesson `_bridge_clause` already carries.

    `ungated` is the one way past it and it belongs to exactly one caller: a
    DEMAND (`mpa_corpus.demand`) names a thing and asks for the chain to it,
    which is a different question from "what is this corpus analysed for". It is
    a parameter and not a second derivation so that a demand runs the SAME query
    the scheduler runs — same completion, same generation, same branch filters,
    same kind scope — with this one clause left out and nothing else.

    A project whose analysis is switched off (`projects.analysis_enabled`) is
    kept out here as well, and for every node rather than only the gated ones
    (`aspects.paused_sql`). A demand passes that too: switching a project off
    stops the regular runs, not a question somebody asks about one thing in it.
    """
    if ungated:
        return "", []
    file_col = ""
    if content.known(unit):
        store = content.storage(unit)
        file_col = "" if store.table == "files" else store.file_column
    clause, params = aspects.paused_sql(alias, file_col), []
    # Only the projects the pipeline's domain analyses (`mpa_corpus.domains`).
    held, held_params = domains.analysed_sql(pipeline, alias, file_col)
    clause += held
    params.extend(held_params)
    wanted = aspects.gates_for(pipeline, node, channel)
    # A CONJUNCTION: one EXISTS per gate. The vector half of a publish has two —
    # the base aspect that puts the text in the corpus and the one that pays for
    # the embedding — and they cannot be folded into a single set without turning
    # "both" into "in both lists", which is the empty set.
    for gate in wanted:
        part, gate_params = aspects.wanted_sql(gate, alias, file_col)
        clause += part
        params.extend(gate_params)
    return clause, params


def _arrival_clause(pipeline: dict, src_id: str, port: str, unit: str,
                    seen: set, alias: str = "u") -> tuple[str, list]:
    """The condition that an item (row `alias` of the unit table) arrived from
    `src_id` through `port`."""
    if src_id in seen:
        return "", []
    seen = seen | {src_id}
    src = _node(pipeline, src_id)
    if src is None:
        return "", []
    src_type = _kind_of(src)
    if src_type is None:
        return "", []
    src_unit = item_type(pipeline, src)
    if src_unit != unit:
        return _bridge_clause(pipeline, src, port, unit, seen, alias)
    target_kind = content.target_kind(src_unit)

    if port != "out":
        return ("EXISTS (SELECT 1 FROM step_results sr WHERE sr.step_key = ?"
                " AND sr.target_kind = ? AND sr.target_id = " + alias + ".id"
                " AND sr.outcome = ?)",
                [src["step_key"], target_kind, port])

    if src_type.completion in (node_types.C_NONE, node_types.C_PROJECTION):
        subs, params = [], []
        for e in _through(pipeline, src_id, node_types.P_TEXT):
            clause, p = _arrival_clause(pipeline, e["from_node"],
                                        e.get("from_port") or "out", unit,
                                        seen, alias)
            if clause:
                subs.append(clause)
                params.extend(p)
        if not subs:
            return "", []
        return "(" + " OR ".join(subs) + ")", params

    if src_type.completion == node_types.C_GENERIC:
        # An `attempt` row is a stumble, not a result; a final `error` never
        # routed the item anywhere — neither is an arrival.
        return ("EXISTS (SELECT 1 FROM step_results sr WHERE sr.step_key = ?"
                " AND sr.target_kind = ? AND sr.target_id = " + alias + ".id"
                " AND sr.outcome NOT IN ('attempt', 'error'))",
                [src["step_key"], target_kind])

    entry = _completion_of(src_type.completion, src_unit)
    if entry is None:
        return "", []
    ctable, cid, extra, extra_params = entry
    clause = (f"EXISTS (SELECT 1 FROM {ctable} c WHERE c.{cid} = {alias}.id"
              f" AND c.step_key = ?")
    params = [src["step_key"]]
    if extra:
        clause += " AND " + extra.format(alias="c")
        params.extend(extra_params)
    return clause + ")", params


def _bridge_clause(pipeline: dict, src: dict, port: str, unit: str,
                   seen: set, alias: str) -> tuple[str, list]:
    """Arrival across a unit change — a file and one of its PARTS.

    A part is a subdivision of a file: a PDF's pages, a picture's single unit,
    a spreadsheet's sheets. Which types are parts and which column points at
    the file are declarations (`content.is_part`, `ItemStorage.file_column`),
    not names written here — this function used to spell `pages` and `doc_id`
    in both directions, so the crossing worked for exactly one type and
    silently delivered nothing for every other, which is the hardest kind of
    broken graph to see.

    PART feeding a FILE step: the file has arrived when at least one of its
    parts did AND every part is settled — arrived, or finally failed at a
    concrete upstream step (one poisoned page must not hold a report's metadata
    hostage, and a report of blank pages must not arrive at all).

    A FILE feeding a PART step: the part has arrived when its file did.

    Everything else stays structural: a figure hangs off a page, not off the
    file, and exists only once its detection produced it — which the step_key
    filter enforces.
    """
    src_unit = item_type(pipeline, src)

    if unit == node_types.FILE and content.is_part(src_unit):
        table, id_col, type_where, type_params = _from(src_unit, alias="bp")
        file_col = content.storage(src_unit).file_column
        inner, inner_params = _arrival_clause(
            pipeline, src["node_id"], port, src_unit, seen - {src["node_id"]},
            alias="bp")
        if not inner:
            return "", []
        belongs = f"bp.{file_col} = {alias}.id"
        if type_where:
            belongs += f" AND {type_where}"
        settled, settled_params = _settled_part_clause(
            pipeline, src, src_unit, inner, inner_params, seen)
        clause = (f"(EXISTS (SELECT 1 FROM {table} bp WHERE {belongs}"
                  f" AND {inner})"
                  f" AND NOT EXISTS (SELECT 1 FROM {table} bp WHERE"
                  f" {belongs} AND NOT ({settled})))")
        params = ([*type_params, *inner_params]
                  + [*type_params, *settled_params])
        return clause, params

    if content.is_part(unit) and src_unit == node_types.FILE:
        return _file_to_part_clause(pipeline, src, port, unit, seen, alias)

    return "", []       # figure boundaries: structural, enforced via step_key


def _settled_part_clause(pipeline: dict, src: dict, src_unit: str, inner: str,
                         inner_params: list, seen: set) -> tuple[str, list]:
    """When a part (`bp`) counts as settled for its file: arrived, or finally
    failed at a concrete upstream step."""
    error_steps = _concrete_part_steps(pipeline, src, seen)
    settled = f"({inner})"
    settled_params = list(inner_params)
    if error_steps:
        ph = ",".join("?" for _ in error_steps)
        # The kind an error row is FILED under is the type's own stored
        # word, not the string "page".
        settled += (" OR EXISTS (SELECT 1 FROM step_results bf WHERE"
                    f" bf.step_key IN ({ph}) AND bf.target_kind = ?"
                    " AND bf.target_id = bp.id AND bf.outcome IN ('error', 'empty'))")
        settled_params.extend([*error_steps,
                               content.target_kind(src_unit)])
        if any(n["step_key"] in error_steps and
               _kind_of(n).completion == node_types.C_COMPOSED
               for n in pipeline["nodes"]):
            reading_table, reading_id = content.derived(src_unit).statements
            settled += (f" OR EXISTS (SELECT 1 FROM {reading_table} br WHERE"
                        f" br.step_key IN ({ph}) AND br.item_type = ?"
                        f" AND br.{reading_id} = bp.id AND TRIM(br.text) = '')")
            settled_params.extend([*error_steps, src_unit])
    return settled, settled_params


def _file_to_part_clause(pipeline: dict, src: dict, port: str, unit: str,
                         seen: set, alias: str) -> tuple[str, list]:
    """A FILE feeding a PART step: the part has arrived when its file did."""
    # ...unless the predecessor MADE these parts. Then arrival is
    # structural and already enforced: the item exists because that step
    # produced it, and `_produced_by` filters on exactly the step column
    # the type declared. Asking for the file's outcome row on top of it
    # would demand the same fact twice — and the old code got this right by
    # accident, because a producer's output type could only ever be
    # `mpa/figure`, which is not a part and never reached this function.
    if _makes(pipeline, src["node_id"], unit, seen):
        return "", []
    file_col = content.storage(unit).file_column
    inner, inner_params = _arrival_clause(
        pipeline, src["node_id"], port, node_types.FILE,
        seen - {src["node_id"]}, alias="bd")
    if not inner:
        return "", []
    return (f"EXISTS (SELECT 1 FROM files bd WHERE"
            f" bd.id = {alias}.{file_col} AND {inner})"), inner_params


def _makes(pipeline: dict, node_id: str, unit: str, seen: set) -> bool:
    """Does this step, or a pass-through in front of it, produce items of
    `unit`? Walks back through the nodes that have no per-item state of their
    own, the same way `_arrival_clause` does."""
    node = _node(pipeline, node_id)
    if node is None:
        return False
    try:
        nt = node_types.get(node["kind"])
    except KeyError:
        return False
    if nt.output_type == unit:
        return True
    if nt.completion not in (node_types.C_NONE, node_types.C_PROJECTION):
        return False
    return any(_makes(pipeline, e["from_node"], unit, seen | {node_id})
               for e in _through(pipeline, node_id, node_types.P_ITEMS)
               if e["from_node"] not in seen)


def _concrete_part_steps(pipeline: dict, src: dict, seen: set) -> list[str]:
    """The concrete (non-pass-through) part-unit steps whose completion the
    arrival from `src` resolves to — where a final `error` row would live."""
    out: list[str] = []
    stack = [src["node_id"]]
    visited: set = set()
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        n = _node(pipeline, current)
        if n is None:
            continue
        nt = _kind_of(n)
        if nt is None or item_type(pipeline, n) != node_types.PAGE:
            continue
        if nt.completion in (node_types.C_NONE, node_types.C_PROJECTION):
            stack.extend(e["from_node"] for e in _incoming(pipeline, current))
            continue
        if n["step_key"] not in out:
            out.append(n["step_key"])
        if nt.completion == node_types.C_COMPOSED:
            stack.extend(e["from_node"] for e in _through(pipeline, current, node_types.P_TEXT))
    return out


def _attribute_pick_sql(steps: list[str], alias: str = "u") -> str:
    """The subselect yielding the live value of one attribute key.

    Binds `[*steps, key, *steps]`, in that order — the step list appears twice
    because precedence is spelled as an ORDER BY over the keys rather than as N
    LEFT JOINs: an attribute has one row per (file, step, key, ordinal) and the
    winner is simply the first one in that order."""
    cases = " ".join(f"WHEN ? THEN {i}" for i, _ in enumerate(steps))
    marks = ",".join("?" for _ in steps)
    return (f"SELECT a.value FROM file_attributes a WHERE a.file_id = {alias}.id"
            f" AND a.step_key IN ({marks}) AND a.key = ?"
            f" ORDER BY CASE a.step_key {cases} ELSE 99 END, a.ordinal LIMIT 1")


def _attribute_values_sql(steps: list[str], alias: str = "u") -> str:
    """Every live value of one attribute key — the whole list of the winning
    step, not just its first entry (`_attribute_pick_sql`). A multi-valued
    field is a set, and the projection has to notice when a member leaves it.

    Binds `[key, *steps, key, *steps]`."""
    cases = " ".join(f"WHEN ? THEN {i}" for i, _ in enumerate(steps))
    marks = ",".join("?" for _ in steps)
    return (f"SELECT a.value FROM file_attributes a"
            f" WHERE a.file_id = {alias}.id AND a.key = ?"
            f" AND a.step_key = (SELECT a2.step_key FROM file_attributes a2"
            f" WHERE a2.file_id = {alias}.id AND a2.step_key IN ({marks})"
            f" AND a2.key = ? ORDER BY CASE a2.step_key {cases} ELSE 99 END,"
            f" a2.ordinal LIMIT 1)")


def _vector_pending_sql(pipeline: dict, node: dict, unit: str,
                        within: Within | None = None
                        ) -> tuple[str, list] | None:
    """The items of a `store.item` that still owe a VECTOR, None when its
    vector half is switched off.

    The same shape every non-projection step's pending set has — no row in the
    completion table under this key, no final error row — narrowed to the
    items whose text is worth a vector at all (`_embeddable_clause`). It is
    written out here rather than reached through `pending_sql` because this
    node's completion is the projection's: one node, one pending set, and the
    vector is the half of it that reads a table.

    Always gated, a demand included. A demand asks for a TEXT — the reading of
    a page, the words about a figure — and reads it back by address; the vector
    beside it is what the regular run pays for where a file wants it, and the
    executor embeds exactly there (`gate_open`). Ungated here, a demand on a
    file without the vector aspect would plan an embedding the executor then
    refuses, and the same item would read as open on every demand after it.
    """
    params = node_types.effective_params(node["kind"], node["params"])
    if not params.get("embed"):
        return None
    table, _id_col, type_where, type_params = _from(unit)
    vectors, vec_id = content.derived(unit).vectors
    target = content.target_kind(unit)
    sql = (f"SELECT u.id FROM {table} u WHERE NOT EXISTS (SELECT 1 FROM"
           f" {vectors} d WHERE d.{vec_id} = u.id AND d.step_key = ?"
           " AND d.item_type = ?)"
           " AND NOT EXISTS (SELECT 1 FROM step_results f WHERE"
           " f.step_key = ? AND f.target_kind = ? AND f.target_id = u.id"
           " AND f.outcome = 'error')")
    out: list = [node["step_key"], unit, node["step_key"], target]
    if type_where:
        sql += f" AND {type_where.format(alias='u')}"
        out.extend(type_params)
    sql += _current_generation(unit)
    produced_sql, produced_params = _produced_by(pipeline, node, unit)
    sql += produced_sql
    out.extend(produced_params)
    branch_sql, branch_params = _branch_filters(pipeline, node["node_id"])
    sql += branch_sql
    out.extend(branch_params)
    scope_sql_, scope_params = _embeddable_clause(pipeline, node, params)
    sql += scope_sql_
    out.extend(scope_params)
    # The vector's own channel, which NARROWS the text's gate rather than
    # standing beside it (`aspects.channel_gate`): publishing is the
    # precondition of embedding, so "embed but do not publish" must not be
    # expressible. Undeclared, it follows the text — today's behaviour.
    gate_sql, gate_params = _aspect_clause(pipeline, node, unit,
                                           channel=exclusions.VECTOR)
    sql += gate_sql
    out.extend(gate_params)
    within_sql, within_params = _within_sql(unit, within)
    sql += within_sql
    out.extend(within_params)
    return sql, out


def _composed_sql(pipeline: dict, node: dict, ungated: bool = False,
                  within: Within | None = None) -> tuple[str, list] | None:
    """The items a MERGE still owes — where what it composed differs from what
    its inputs now offer.

    Row existence is the wrong completion for a step that merges, and dynamic
    analysis is what made it matter. `text.compose` takes "per part the nearest
    upstream step that has something to say" (`statements.pick_sql`), so it
    writes the baseline reading of a page and settles. Grant the aspect that
    switches on a better arm a week later, and the better reading lands in
    `item_statements` while the derivation sees a settled row and leaves it: the
    improvement is in the corpus and nothing reads it.

    Compared by VALUE instead, which is the shape `_projection_sql` already has
    for the same reason one level down. It heals itself the moment any arm says
    something new — no invalidation bookkeeping, and nothing for the granting
    side to know about.

    A LEFT JOIN on this step's own row, so an item it has never composed is
    pending (NULL != wanted) and an item whose arms all say nothing is not
    ('' == ''): a blank page must not sit in the backlog for ever.
    """
    from mpa_corpus import statements
    unit = item_type(pipeline, node)
    steps = statement_steps(pipeline, node["node_id"])
    if not steps:
        # Nothing upstream offers a reading. There is nothing to merge and
        # nothing to be pending about — the same answer the projection gives.
        return None
    table, _, type_where, base_params = _from(unit)
    stmt_table, stmt_id = content.derived(unit).statements \
        if content.known(unit) else content.GENERIC_DERIVED.statements
    joins, wanted, join_params = statements.pick_sql(unit, steps, keyed=True)
    sql = (f"SELECT u.id FROM {table} u{joins}"
           f" LEFT JOIN {stmt_table} mine ON mine.item_type = ?"
           f" AND mine.{stmt_id} = u.id AND mine.step_key = ?"
           f" WHERE {wanted} != COALESCE(mine.text_key, '')")
    params: list = [unit, node["step_key"]]
    out = list(join_params) + params
    if type_where:
        sql += f" AND {type_where.format(alias='u')}"
        out.extend(base_params)
    sql += _current_generation(unit)
    produced_sql, produced_params = _produced_by(pipeline, node, unit)
    sql += produced_sql
    out.extend(produced_params)
    branch_sql, branch_params = _branch_filters(pipeline, node["node_id"])
    sql += branch_sql
    out.extend(branch_params)
    gate_sql, gate_params = _aspect_clause(pipeline, node, unit,
                                           ungated=ungated)
    sql += gate_sql
    out.extend(gate_params)
    within_sql, within_params = _within_sql(unit, within)
    sql += within_sql
    out.extend(within_params)
    # An item that exhausted its attempts carries a final error row and is
    # failed, not pending — the same guard every other completion applies.
    sql += (" AND NOT EXISTS (SELECT 1 FROM step_results f WHERE"
            " f.step_key = ? AND f.target_kind = ? AND f.target_id = u.id"
            " AND f.outcome = 'error')")
    out.extend([node["step_key"], content.target_kind(unit)])
    return sql, out


def _projection_sql(pipeline: dict, node: dict, pending_only: bool,
                    active: bool = False, ungated: bool = False,
                    within: Within | None = None) -> tuple[str, list] | None:
    """The items a projection step still has to write — derived exactly like
    every other step's work: the projected value differs from the wanted one.
    With `pending_only=False` this is the scope (everything the projection is
    responsible for)."""
    kind = node["kind"]
    if kind == "store.item":
        return _item_projection_sql(pipeline, node, pending_only, ungated,
                                    within)
    if kind == "store.attributes":
        return _attribute_projection_sql(pipeline, node, pending_only, active,
                                         ungated, within)
    return None


def _item_projection_sql(pipeline: dict, node: dict, pending_only: bool,
                         ungated: bool,
                         within: "Within | None") -> tuple[str, list] | None:
    """`_projection_sql` of a `store.item`: the text it owes, and the vector."""
    # What the step OWES, in two halves that are two ways of not being
    # finished. TEXT: for every item in this branch, the text of record
    # differs from what is published — `wanted` is the nearest upstream
    # step that has something to say (`statements.pick_sql`), published is
    # `item_text.text`, for every type. VECTOR: no row under this key for
    # an item whose text is worth one.
    #
    # The text half was two branches — one that INNER JOINed a page's
    # candidate table and one that LEFT JOINed a picture's statements —
    # and the LEFT JOIN is the general form: an item nobody has read yet
    # wants '' and has '' published, so it is in scope and not pending.
    from mpa_corpus import statements
    unit = item_type(pipeline, node)
    steps = statement_steps(pipeline, node["node_id"])
    table, _, type_where, base_params = _from(unit)

    def _base(joins: str = "") -> tuple[str, list]:
        """This branch's items, with nothing said yet about being done."""
        sql = f"SELECT u.id FROM {table} u{joins} WHERE 1=1"
        produced_sql, produced_params = _produced_by(pipeline, node, unit)
        out = list(produced_params) + list(base_params)
        sql += produced_sql
        if type_where:
            sql += f" AND {type_where.format(alias='u')}"
        branch_sql, branch_params = _branch_filters(pipeline,
                                                    node["node_id"])
        sql += branch_sql
        out.extend(branch_params)
        # In `_base` and so in BOTH halves: the scope of a publish and the
        # text it owes are gated by one clause, and its vector half adds
        # its own channel on top (`_vector_pending_sql`).
        gate_sql, gate_params = _aspect_clause(pipeline, node, unit,
                                               ungated=ungated)
        sql += gate_sql
        out.extend(gate_params)
        within_sql, within_params = _within_sql(unit, within)
        sql += within_sql
        out.extend(within_params)
        return sql, out

    if not pending_only:
        # The SCOPE is every item of the branch, whether or not anything
        # upstream offers a reading of it and whether or not its text is
        # long enough to embed. The vector threshold narrows what this
        # step EMBEDS, not what it is answerable for — as two nodes those
        # were one number and the pair disagreed about how many items
        # there were.
        return _base()

    halves: list[tuple[str, list]] = []
    if steps:
        # Nothing upstream offers a reading: what the item arrived with is
        # the only text there is, its maker published it, and there is
        # nothing for this half to choose between.
        joins, wanted, join_params = statements.pick_sql(unit, steps,
                                                         keyed=True)
        sql, params = _base(joins)
        sql += (f" AND {wanted} != COALESCE((SELECT it.text_key FROM"
                " item_text it WHERE it.item_type = ?"
                " AND it.item_id = u.id AND it.step_key = ?), '')")
        halves.append((sql, join_params + params + [unit,
                                                    node["step_key"]]))
    vector = _vector_pending_sql(pipeline, node, unit, within)
    if vector is not None:
        halves.append(vector)
    if not halves:
        return None
    if len(halves) == 1:
        return halves[0]
    # A UNION and not a third clause on the join above: the vector half
    # asks about rows in another table under another condition, and ORing
    # it into the text comparison would make either half's absence look
    # like the other's.
    return (f"{halves[0][0]} UNION {halves[1][0]}",
            halves[0][1] + halves[1][1])


def _attribute_projection_sql(pipeline: dict, node: dict, pending_only: bool,
                              active: bool, ungated: bool,
                              within: "Within | None") -> tuple[str, list] | None:
    """`_projection_sql` of a `store.attributes`: the columns on `files` and
    the field rows it owes."""
    from mpa_corpus import fields
    steps = attribute_steps(pipeline, node["node_id"])
    columns = fields.columns()
    contributed = sorted(f.id for f in fields.contributed(pipeline))
    # The one place this branch does not reach `_from`, so it asks the
    # declaration by hand rather than spelling "and not a folder" a second
    # time.
    table, _id_col, not_a_folder, folder_params = _from(content.FILE)
    sql = f"SELECT u.id FROM {table} u WHERE {not_a_folder}"
    params: list = list(folder_params)
    # Here too, and it was missing: the other projection gates inside
    # `_base` and so on both sides, this one returned every file in the
    # corpus as its scope. The numerator was gated by accident — nothing
    # upstream speaks about a file whose aspect is not granted, so the
    # `file_attributes` guard below excludes it — and an accidentally right
    # numerator over a wrong denominator is exactly the shape 6.1 warns
    # about: a metadata step reading 40 % for ever on files it was never
    # asked to read.
    gate_sql, gate_params = _aspect_clause(pipeline, node, content.FILE,
                                           ungated=ungated)
    sql += gate_sql
    params.extend(gate_params)
    within_sql, within_params = _within_sql(content.FILE, within)
    sql += within_sql
    params.extend(within_params)
    if not pending_only:
        return sql, params
    if not steps or not (columns or contributed):
        # Nothing upstream states anything: the projection owes nothing.
        # (Not "clear every column" — a pipeline mid-edit would wipe the
        # facets of the whole corpus between two saves.)
        return None
    wanted = _attribute_pick_sql(steps)
    # Only files an upstream step has actually spoken about — see the
    # executor for why silence must not clear a column.
    marks = ",".join("?" for _ in steps)
    sql += (" AND EXISTS (SELECT 1 FROM file_attributes a2"
            f" WHERE a2.file_id = u.id AND a2.step_key IN ({marks}))")
    params.extend(steps)
    clauses = []
    # The live half only for the files of a project the pipeline's domain
    # holds (`mpa_corpus.domains`): a project shared into it stays live
    # in its own.
    own, own_params = domains.own_condition(pipeline, "u")
    if active:
        # The columns on `files` are the PRIMARY pipeline's copy —
        # what the document list sorts and displays out of — so only the
        # primary pipeline owes them. Filtering reads the ROWS, on both
        # dialects, since `doc_type` gave up its own predicate.
        #
        # They stay in the pending set
        # rather than being written blind, because that is what makes
        # ACTIVATION converge: the pipeline that has just become primary
        # has its own rows already and would otherwise leave the columns
        # showing its predecessor's answer for ever.
        for field_id, column in sorted(columns.items()):
            clauses.append(f"({own} AND COALESCE(CAST(u.{column} AS TEXT),"
                           f" '') != COALESCE(({wanted}), ''))")
            params.extend([*own_params, *steps, field_id, *steps])
    # The rows are every pipeline's, one set per projection step, so the
    # comparison is a set difference in both directions rather than a
    # scalar `!=` — a multi-valued field has to notice a member leaving.
    # Every field, not only the contributed ones: a filter on `doc_type`
    # scoped to a run reads these rows too, or a research pointed at a
    # second pipeline would be filtered by the primary one's facets.
    live = _attribute_values_sql(steps)
    projected = ("SELECT v.value FROM file_field_values v"
                 " WHERE v.file_id = u.id AND v.field = ? AND v.step_key = ?")
    # This step's own rows, and — when it is the primary pipeline — the
    # unclaimed LIVE row beside them, which is what a read that names no
    # data state sees. Both are written in the same pass, and both have to
    # be in the pending set or an activation would leave the live answer
    # showing the previous primary's extraction for ever.
    keys = [node["step_key"]] + ([""] if active else [])
    for field_id in sorted({*columns, *contributed}):
        for key in keys:
            guard, guard_params = (f"{own} AND ", own_params) if key == "" \
                else ("", [])
            clauses.append(f"({guard}EXISTS ({projected} EXCEPT {live}))")
            params.extend([*guard_params, field_id, key, field_id, *steps,
                           field_id, *steps])
            clauses.append(f"({guard}EXISTS ({live} EXCEPT {projected}))")
            params.extend([*guard_params, field_id, *steps, field_id,
                           *steps, field_id, key])
    return sql + " AND (" + " OR ".join(clauses) + ")", params


@dataclass(frozen=True)
class Within:
    """A derivation narrowed to some files, or to some items.

    What makes open work incremental (`mpa_corpus.backlog`): the scheduler
    asks again only about the files that changed, and a slice only takes its
    items from the files known to have any. A clause on the unit row inside
    every shape (`_within_sql`) rather than a wrap around the built SQL like
    `_only_file`: a wrap is a join after the fact, and on a compound shape —
    `store.item` owes a text OR a vector — Postgres computes the whole union
    before it joins."""
    files: tuple[int, ...] | None = None
    items: tuple[int, ...] | None = None
    #: Files with ids from..to (inclusive): a sweep's chunk, said in two
    #: parameters however many files it covers.
    file_range: tuple[int, int] | None = None


def _within_sql(unit: str, within: "Within | None",
                alias: str = "u") -> tuple[str, list]:
    """(clause, params) narrowing the rows of `unit` as `within` says."""
    if within is None:
        return "", []
    clause, params = "", []
    if within.items is not None:
        marks = ",".join("?" for _ in within.items) or "NULL"
        clause += f" AND {alias}.id IN ({marks})"
        params.extend(within.items)
    if within.files is not None or within.file_range is not None:
        column = file_column(unit)
        if column is None:
            raise ValueError(f"{unit} does not say which file it belongs to")
        if within.files is not None:
            marks = ",".join("?" for _ in within.files) or "NULL"
            clause += f" AND {alias}.{column} IN ({marks})"
            params.extend(within.files)
        if within.file_range is not None:
            clause += f" AND {alias}.{column} BETWEEN ? AND ?"
            params.extend(within.file_range)
    return clause, params


def file_column(unit: str) -> str | None:
    """The column of a unit row naming its file — `id` for the file itself,
    None for a type that does not say (it cannot be narrowed to files)."""
    if not content.known(unit):
        return None
    store = content.storage(unit)
    if store.table == "files":
        return "id"
    return store.file_column or None


def files_of(conn, unit: str, item_ids: list[int]) -> set[int] | None:
    """The files these items of `unit` belong to; None for a type that does
    not say (`file_column`)."""
    column = file_column(unit)
    if column is None:
        return None
    store = content.storage(unit)
    out: set[int] = set()
    for start in range(0, len(item_ids), 500):
        chunk = [int(i) for i in item_ids[start:start + 500]]
        marks = ",".join("?" for _ in chunk)
        out.update(int(r[0]) for r in conn.execute(
            f"SELECT {column} FROM {store.table}"
            f" WHERE {store.id_column} IN ({marks})", chunk) if r[0] is not None)
    return out


def _current_generation(type_id: str) -> str:
    """The clause that keeps a step off a generation the corpus has moved past.

    Two generations of a file stand side by side while the newer one is being
    derived (`mpa_corpus.retention`), and only the newer one is what the corpus
    holds bytes for. A step that read the older one would open the CURRENT
    bytes at the OLD item's address — page 3 of a report that has since gained
    a page — and record the answer as done.

    Only where the type carries a generation, which is every type in `items`.
    `mpa/file` is the file and is always its own current one.
    """
    store = content.storage(type_id)
    if store.table == "files" or not store.file_column:
        return ""
    return (f" AND u.file_version = (SELECT g.content_version FROM files g"
            f" WHERE g.id = u.{store.file_column})")


def _only_file(built: tuple[str, list] | None, unit: str,
               file_id: int | None) -> tuple[str, list] | None:
    """The same work, narrowed to one file.

    A wrap and not a clause spliced into the built SQL: three shapes reach here
    (a plain step, a text projection, an attribute projection) and only one of
    them is built in this function. What they agree on is the SELECT — the ids
    of `unit` — so restricting them is a join back to where that unit lives,
    which is the one thing the type already declares (`_from`).

    This is what the per-file step list asks. It used to count with SQL of its
    own: how many items of the type exist for the file, against how many rows
    carry this step's key. Both halves went wrong the moment a second pipeline
    detected its own crops — the denominator counted every pipeline's items and
    the numerator only this one's, so a finished step read 110/330 — and
    neither half knew about a branch the file never took, so every step of the
    other branch stood at 0/1 for ever. The scheduler had all of that right the
    whole time; the list simply was not asking it."""
    if built is None or file_id is None:
        return built
    sql, params = built
    table, _id_col, _where, _params = _from(unit)
    if table == "files":
        return f"SELECT s.id FROM ({sql}) s WHERE s.id = ?", [*params, file_id]
    return (f"SELECT s.id FROM ({sql}) s JOIN {table} t ON t.id = s.id"
            f" WHERE t.file_id = ?", [*params, file_id])


def pending_sql(pipeline: dict, node: dict, active: bool = False,
                file_id: int | None = None, ungated: bool = False,
                within: Within | None = None) -> tuple[str, list] | None:
    """(SQL selecting the open item ids, params) for one node, or None when the
    node has no work of its own (sources, merges — and projections of a
    non-active pipeline: only the active one may write the projected state).

    `ungated` drops the aspect restriction and nothing else — what a DEMAND
    asks (`mpa_corpus.demand`): one named thing, whether or not the corpus is
    being analysed for it. See `_aspect_clause`.

    `within` narrows the same derivation to some files or items (`Within`).
    """
    nt = node_types.get(node["kind"])
    if nt.completion == node_types.C_NONE:
        return None
    if nt.completion == node_types.C_COMPOSED:
        return _only_file(_composed_sql(pipeline, node, ungated=ungated,
                                        within=within),
                          item_type(pipeline, node), file_id)
    if nt.completion == node_types.C_PROJECTION:
        # Every pipeline, not only the primary one. The projection is
        # step-keyed like everything else derived, so a second graph writing
        # its own answer displaces nothing; `active` reaches the derivation
        # only to say whether those columns are this pipeline's to keep.
        return _only_file(
            _projection_sql(pipeline, node, pending_only=True, active=active,
                            ungated=ungated, within=within),
            item_type(pipeline, node), file_id)
    unit = item_type(pipeline, node)
    table, id_col, type_where, params = _from(unit)
    target_kind = content.target_kind(unit)
    where = f" AND {type_where}" if type_where else ""
    where += _current_generation(unit)

    produced_sql, produced_params = _produced_by(pipeline, node, unit)
    where += produced_sql
    params.extend(produced_params)

    scope_sql, scope_params = _kind_scope(
        pipeline, node, node_types.effective_params(node["kind"], node["params"]))
    where += scope_sql
    params.extend(scope_params)

    branch_sql, branch_params = _branch_filters(pipeline, node["node_id"])
    where += branch_sql
    params.extend(branch_params)

    gate_sql, gate_params = _aspect_clause(pipeline, node, unit,
                                           ungated=ungated)
    where += gate_sql
    params.extend(gate_params)

    within_sql, within_params = _within_sql(unit, within)
    where += within_sql
    params.extend(within_params)

    settled = _done_clause(nt, node, unit, target_kind)
    if settled is None:
        return None
    done, done_params = settled
    sql = (f"SELECT u.id FROM {table} u WHERE {done}{where}")
    return _only_file((sql, done_params + params), unit, file_id)


def _done_clause(nt, node: dict, unit: str,
                 target_kind: str) -> tuple[str, list] | None:
    """When an item of a node's unit is done for it (`pending_sql`); None when
    its completion has no table for that unit."""
    if nt.completion == node_types.C_GENERIC:
        # An `attempt` row means the item stumbled and stays pending; anything
        # else (an outcome, a final error) settles it.
        done = ("NOT EXISTS (SELECT 1 FROM step_results d WHERE"
                " d.step_key = ? AND d.target_kind = ? AND d.target_id = u.id"
                " AND d.outcome != 'attempt')")
        done_params = [node["step_key"], target_kind]
    else:
        # An item that exhausted its attempts carries a final 'error' row
        # (runner._attempt) — it is failed, not pending, or the scheduler
        # would retry it forever. Transient 'attempt' rows do NOT match here,
        # those items stay pending on purpose. An 'unseen' row is a picture no
        # vision model accepts (`visuals.UNSEEN`): settled without anything
        # to store, and not a failure.
        entry = _completion_of(nt.completion, unit)
        if entry is None:
            return None
        ctable, cid, extra, extra_params = entry
        done = (f"NOT EXISTS (SELECT 1 FROM {ctable} d WHERE d.{cid} = u.id"
                f" AND d.step_key = ?")
        done_params = [node["step_key"]]
        if extra:
            done += " AND " + extra.format(alias="d")
            done_params.extend(extra_params)
        done += (") AND NOT EXISTS (SELECT 1 FROM"
                 " step_results f WHERE f.step_key = ? AND f.target_kind = ?"
                 " AND f.target_id = u.id AND f.outcome IN ('error', 'unseen'))")
        done_params.extend([node["step_key"], target_kind])
    return done, done_params


def _count_rows(conn, sql: str, params, node: dict, file_id: int | None) -> int:
    from mpa_corpus import runtime
    optimized = getattr(conn, 'count_rows', None)
    if (file_id is None and node['kind'] in runtime.config().bulk_count_kinds
            and callable(optimized)):
        return optimized(sql, params)
    return conn.execute(sql, params).fetchone()[0]


def pending_count(conn, pipeline: dict, node: dict, active: bool = False,
                  file_id: int | None = None, ungated: bool = False,
                  cap: int | None = None) -> int:
    """How many items this node still owes; with `cap`, at most that many.

    The scheduler counts every node of every run before it hands out any
    work, and all it does with a backlog is rank it — so it stops at `cap`
    rather than walk the whole of it on every pass."""
    built = pending_sql(pipeline, node, active=active, file_id=file_id,
                        ungated=ungated)
    if built is None:
        return 0
    sql, params = built
    if cap is not None:
        return int(conn.execute(
            f"SELECT COUNT(*) FROM ({sql} LIMIT ?) open_items",
            [*params, int(cap)]).fetchone()[0])
    # The alias is not decoration: Postgres rejects a derived table without one.
    return _count_rows(conn, f"SELECT COUNT(*) FROM ({sql}) open_items",
                       params, node, file_id)


def pending_total(conn, pipeline: dict, active: bool = False) -> int:
    """What this whole graph still has to compute.

    The same quantity the scheduler's ledger sums per run and `runs.reconcile`
    closes a run on, asked of a graph nobody is computing — which is the only
    way to know whether resuming a finished version would do anything at all.

    One kind of node is not in it and it is the one that completes nothing —
    a source, a merge. A REVIEW step is, since 2026-08-28: it decides every
    item it is given and it does so by itself, so its backlog is work the
    machine really will get to. What it leaves behind afterwards — decided,
    nobody has looked — is a queue for a person and is counted separately
    (`_open_reviews`), because waiting for somebody is not a run owing work.
    """
    from mpa_corpus import nodes as node_types
    total = 0
    for node in pipeline.get("nodes") or []:
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            continue        # a kind whose plugin is gone owes nothing here
        if nt.completion == node_types.C_NONE:
            continue
        total += pending_count(conn, pipeline, node, active=active)
    return total


def _priority_match(pipeline: dict, node: dict, alias: str = "o") -> tuple[str, list]:
    from mpa_corpus import runtime
    ids = runtime.config().priority_file_ids
    if not ids:
        return "", []
    table, _, _, _ = _from(item_type(pipeline, node))
    marks = ",".join("?" for _ in ids)
    if table == "files":
        return f"{alias}.id IN ({marks})", list(ids)
    return (f"EXISTS (SELECT 1 FROM {table} pf WHERE pf.id={alias}.id"
            f" AND pf.file_id IN ({marks}))", list(ids))


def has_priority_pending(conn, pipeline: dict, node: dict, active=False) -> bool:
    match, ids = _priority_match(pipeline, node)
    if not match:
        return False
    built = pending_sql(pipeline, node, active=active)
    if built is None:
        return False
    sql, params = built
    return conn.execute(f"SELECT 1 FROM ({sql}) o WHERE {match} LIMIT 1",
                        [*params, *ids]).fetchone() is not None


def next_items(conn, pipeline: dict, node: dict, limit: int,
               active: bool = False,
               files: list[int] | None = None) -> list[int]:
    """Ids of the next open items — an item that has already stumbled goes to
    the BACK, and the untouched ones are newest first, so a fresh upload is
    analysed promptly instead of queueing behind the backlog (the order the
    fixed chain used, `files.id DESC`).

    The back is not a punishment, it is what makes the attempt ceiling work at
    all. `runner._SliceGuard` charges an item only once something in the same
    slice has succeeded, because before that a failure cannot be told from a
    model that is down. Under a plain `id DESC` a poison item at the head was
    therefore handed to the model FIRST every single slice, forever: never
    charged (nothing had succeeded yet), so never reaching `max_attempts`,
    never settling as `error`, never leaving the queue — and if the batch began
    with three of them the slice raised, the step was held, and the same three
    came back when the hold ran out. One unreadable page could stop a step for
    good and nothing on the page said so.

    Behind the untouched ones, the two readings of "nothing has succeeded yet"
    come apart: the slice opens on an item nobody has failed on, so a failure
    there really is the model's, and the stumbler that comes later in the same
    slice really is charged. It climbs to `max_attempts`, settles as `error`
    and is gone from the queue for good.

    Among the stumblers the oldest attempt goes first (`step_results.created_at`
    of the `attempt` row), so they take turns rather than the same one being
    retried while the others wait behind it.

    `files` narrows the choice to the files the backlog knows to owe something
    (`backlog.files_for`). Without it this orders the step's whole open set on
    every slice, which on a large backlog is most of the corpus.
    """
    within = Within(files=tuple(files)) if files is not None else None
    built = pending_sql(pipeline, node, active=active, within=within)
    if built is None:
        return []
    sql, params = built
    kind = content.target_kind(item_type(pipeline, node))
    match, priority_ids = _priority_match(pipeline, node)
    priority_order = f" CASE WHEN {match} THEN 0 ELSE 1 END," if match else ""
    # Wrapped, because one of the shapes that reaches here is a compound
    # SELECT (`store.item` owes a text OR a vector) and neither dialect will
    # order a UNION by a column of one of its arms.
    #
    # An `attempt` row is the only kind that leaves an item pending (a result
    # settles it, a final `error` settles it), so its presence IS "has already
    # stumbled". The CASE separates the two groups before `created_at` is
    # looked at, which is what keeps this dialect-agnostic: it is NULL for
    # every row of the first group and never NULL in the second, so it never
    # decides anything and the two dialects' opposite ideas about where NULLs
    # sort cannot be felt.
    return [r[0] for r in conn.execute(
        f"SELECT o.id FROM ({sql}) o"
        " LEFT JOIN step_results a ON a.step_key = ? AND a.target_kind = ?"
        " AND a.target_id = o.id AND a.outcome = 'attempt'"
        " ORDER BY CASE WHEN a.target_id IS NULL THEN 0 ELSE 1 END,"
        + priority_order + " a.created_at, o.id DESC LIMIT ?",
        (*params, node["step_key"], kind, *priority_ids, limit))]


def open_by_file(conn, pipeline: dict, node: dict, within: Within,
                 active: bool = False) -> dict[int, tuple[int, int]]:
    """{file id: (open, stumbling)} for the files `within` names, files owing
    nothing left out. What the backlog keeps per step (`mpa_corpus.backlog`);
    `stumbling` counts the open items carrying an `attempt` row, so a slice
    can be given files with untouched work first (`next_items`)."""
    if within.files is not None and not within.files:
        return {}
    unit = item_type(pipeline, node)
    built = pending_sql(pipeline, node, active=active, within=within)
    if built is None:
        return {}
    sql, params = built
    column = file_column(unit)
    table, _id_col, _where, _params = _from(unit)
    owner = "o.id" if column == "id" else f"t.{column}"
    joined = "" if column == "id" else f" JOIN {table} t ON t.id = o.id"
    rows = conn.execute(
        f"SELECT {owner} AS file_id, COUNT(*) AS open,"
        " COUNT(a.target_id) AS stumbling"
        f" FROM ({sql}) o{joined}"
        " LEFT JOIN step_results a ON a.step_key = ? AND a.target_kind = ?"
        " AND a.target_id = o.id AND a.outcome = 'attempt'"
        f" GROUP BY {owner}",
        [*params, node["step_key"], content.target_kind(unit)]).fetchall()
    return {int(r["file_id"]): (int(r["open"]), int(r["stumbling"]))
            for r in rows if r["file_id"] is not None}


def scope_by_file(conn, pipeline: dict, node: dict, within: Within,
                  active: bool = False) -> dict[int, int]:
    """{file id: items this step is responsible for} for the files `within`
    names — the denominator `open_by_file` is the numerator of."""
    if within.files is not None and not within.files:
        return {}
    unit = item_type(pipeline, node)
    built = scope_sql(pipeline, node, active=active, within=within)
    if built is None:
        return {}
    sql, params = built
    column = file_column(unit)
    table, _id_col, _where, _params = _from(unit)
    owner = "o.id" if column == "id" else f"t.{column}"
    joined = "" if column == "id" else f" JOIN {table} t ON t.id = o.id"
    rows = conn.execute(
        f"SELECT {owner} AS file_id, COUNT(*) AS scope FROM ({sql}) o{joined}"
        f" GROUP BY {owner}", params).fetchall()
    return {int(r["file_id"]): int(r["scope"])
            for r in rows if r["file_id"] is not None}


def open_among(conn, pipeline: dict, node: dict, items: list[int],
               active: bool = False) -> int:
    """How many of these items the step still owes — what a slice in flight
    has not settled yet, asked of its own few items instead of the corpus."""
    if not items:
        return 0
    built = pending_sql(pipeline, node, active=active,
                        within=Within(items=tuple(items)))
    if built is None:
        return 0
    sql, params = built
    return int(conn.execute(f"SELECT COUNT(*) FROM ({sql}) open_items",
                            params).fetchone()[0])


def pending_items(conn, pipeline: dict, node: dict, active: bool = False,
                  file_id: int | None = None,
                  ungated: bool = False) -> list[int]:
    """Every open item id for one node, in id order — no batch, no ranking.

    `next_items` is what the SCHEDULER asks and its order is the whole point of
    it (a stumbler to the back, so the attempt ceiling can bite). A DEMAND asks
    a different question: not "what should I do next" but "what is missing for
    this thing", and it wants the complete answer because it runs all of it.
    Two callers, two questions, one derivation underneath.
    """
    built = pending_sql(pipeline, node, active=active, file_id=file_id,
                        ungated=ungated)
    if built is None:
        return []
    sql, params = built
    return [int(r[0]) for r in conn.execute(
        f"SELECT o.id FROM ({sql}) o ORDER BY o.id", params)]


def gate_open(conn, pipeline: dict, node: dict, unit: str, ids,
              channel: str = aspects.BASE) -> set[int]:
    """Which of these items one channel's gate lets through — the clause the
    derivation uses (`_aspect_clause`), asked of an explicit id list.

    For an executor holding a slice it was handed for ONE reason and about to
    do a second thing with it. `store.item` gets an item because its text is
    owed and then embeds what it published; whether the file wants the vector
    is a separate question, and the slice does not answer it — the pending set
    is a union of both halves, and a demand's is ungated on the text half.
    """
    wanted = [int(i) for i in ids]
    if not wanted:
        return set()
    clause, params = _aspect_clause(pipeline, node, unit, channel=channel)
    if not clause:
        return set(wanted)
    table, id_col, type_where, type_params = _from(unit)
    where = f" AND {type_where}" if type_where else ""
    out: set[int] = set()
    for start in range(0, len(wanted), 500):
        chunk = wanted[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        out.update(int(r[0]) for r in conn.execute(
            f"SELECT u.{id_col} FROM {table} u WHERE u.{id_col} IN ({marks})"
            f"{where}{clause}", (*chunk, *type_params, *params)))
    return out


def scope_sql(pipeline: dict, node: dict, active: bool = False,
              file_id: int | None = None,
              within: Within | None = None) -> tuple[str, list] | None:
    """(SQL selecting the ids this step is responsible for, params).

    Same filters as pending, without the done check — the denominator of the
    progress bar."""
    nt = node_types.get(node["kind"])
    if nt.completion == node_types.C_NONE:
        return None
    if nt.completion == node_types.C_PROJECTION:
        return _only_file(
            _projection_sql(pipeline, node, pending_only=False, active=active,
                            within=within),
            item_type(pipeline, node), file_id)
    unit = item_type(pipeline, node)
    table, _, type_where, params = _from(unit)
    where = type_where or "1=1"
    # The same generation clause the pending side applies. Without it a
    # re-imported file's superseded items count into `total` but never into
    # `pending`, and done = total - pending reports work that never happened.
    where += _current_generation(unit)
    produced_sql, produced_params = _produced_by(pipeline, node, unit)
    where += produced_sql
    params.extend(produced_params)
    kind_sql, kind_params = _kind_scope(
        pipeline, node, node_types.effective_params(node["kind"], node["params"]))
    where += kind_sql
    params.extend(kind_params)
    branch_sql, branch_params = _branch_filters(pipeline, node["node_id"])
    where += branch_sql
    params.extend(branch_params)
    # The same gate the pending side applies, for the reason the generation
    # clause above is here: a filter on one side only makes done = total -
    # pending describe work that was never owed.
    gate_sql, gate_params = _aspect_clause(pipeline, node, unit)
    where += gate_sql
    params.extend(gate_params)
    within_sql, within_params = _within_sql(unit, within)
    where += within_sql
    params.extend(within_params)
    return _only_file((f"SELECT u.id FROM {table} u WHERE {where}", params),
                      unit, file_id)


def cost_sql(pipeline: dict, node: dict, step_key: str, gated: bool = True
             ) -> tuple[tuple[str, list], tuple[str, list]] | None:
    """(owed, in scope) as two `SELECT COUNT(*)` statements: the current items
    of the node's unit, and those of them without a result under `step_key` —
    what `graph.cost_preview` prices a step at.

    Not `pending_sql`/`scope_sql`. Those follow how items ARRIVE (what an
    upstream step produced, which branch a router sent them down, a reading's
    kind), and in a draft whose upstream moved nothing has arrived yet: they
    would price a new chain at zero. What is kept is the one restriction that
    does not depend on anything having run — the analysis scope, the very
    clause the scheduler applies (`_aspect_clause`: the node's effective gate
    against `file_aspects`, paused projects, the domain's projects). With
    `gated=False` that goes too, and what is left is the upper bound: every
    current item of the type, as if nobody had chosen a scope.

    None where the completion keeps no per-item record (a source, a merge, a
    projection).
    """
    nt = node_types.get(node["kind"])
    if nt.completion in (node_types.C_NONE, node_types.C_COMPOSED,
                         node_types.C_PROJECTION):
        return None
    unit = item_type(pipeline, node) or (
        facet_fallback(nt.input_type) if nt.input_type in node_types.FACETS
        else nt.input_type)
    if not unit or not content.known(unit):
        return None
    settled = _done_clause(nt, {**node, "step_key": step_key}, unit,
                           content.target_kind(unit))
    if settled is None:
        return None
    done, done_params = settled
    table, _, type_where, params = _from(unit)
    where = (type_where or "1=1") + _current_generation(unit)
    if gated:
        clause, clause_params = _aspect_clause(pipeline, node, unit)
        where += clause
        params = params + clause_params
    return ((f"SELECT COUNT(*) FROM {table} u WHERE {done} AND {where}",
             done_params + params),
            (f"SELECT COUNT(*) FROM {table} u WHERE {where}", list(params)))


def files_in_scope(conn, pipeline: dict, node: dict,
                   active: bool = False) -> set[int]:
    """The files this step has any work for, done or not — `scope_sql` asked
    once for the whole pipeline instead of once per file.

    What it adds over the per-file count is the router: a step on the branch a
    file never takes has nothing for it, whatever the file is analysed for."""
    built = scope_sql(pipeline, node, active=active)
    if built is None:
        return set()
    sql, params = built
    table, _id_col, _where, _params = _from(item_type(pipeline, node))
    if table == "files":
        query = f"SELECT DISTINCT s.id AS file_id FROM ({sql}) s"
    else:
        query = (f"SELECT DISTINCT t.file_id AS file_id FROM ({sql}) s"
                 f" JOIN {table} t ON t.id = s.id")
    return {int(r["file_id"]) for r in conn.execute(query, params)
            if r["file_id"] is not None}


def scope_total(conn, pipeline: dict, node: dict, active: bool = False,
                file_id: int | None = None) -> int:
    """How many items this step is responsible for at all."""
    built = scope_sql(pipeline, node, active=active, file_id=file_id)
    if built is None:
        return 0
    sql, params = built
    # The alias is not decoration: Postgres rejects a derived table without one.
    return _count_rows(conn, f"SELECT COUNT(*) FROM ({sql}) scope_items",
                       params, node, file_id)


def progress(conn, pipeline: dict, node: dict, active: bool = False,
             file_id: int | None = None) -> dict:
    """done/total/pending for one node — what the graph shows live.

    With `file_id` the same three numbers for ONE file, which is what the
    holdings page shows per report. One derivation for both, because two of
    them drift: the graph knew a step had nothing to do on a file whose branch
    it is not on, and the per-file list did not.

    For the whole corpus the backlog answers first (`backlog.progress`), when
    it has swept the step: what it keeps is this, kept current."""
    if file_id is None:
        from mpa_corpus import backlog
        kept = backlog.progress(pipeline, node, active)
        if kept is not None:
            return kept
    total = scope_total(conn, pipeline, node, active=active, file_id=file_id)
    pending = pending_count(conn, pipeline, node, active=active,
                            file_id=file_id)
    return {"total": total, "done": max(0, total - pending), "pending": pending}
