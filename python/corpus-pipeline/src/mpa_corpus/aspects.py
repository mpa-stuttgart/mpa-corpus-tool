"""What a file is analysed FOR, and which steps that keeps alive.

A real project is hundreds of files, and the graph computes everything about
every one of them: divide, check the text layer, OCR what needs it, cut crops,
describe every picture, embed all of it. There was no way to say that a report
is in the corpus for its metadata and nothing else — the answer was always "for
whatever the graph can do", and it was nowhere stated because it was never a
choice.

An **aspect** is that choice, said on two sides:

* a NODE says which aspects what it produces is good for,
* a FILE says which of them are wanted (`projects.aspects` as the base — or
  the scope the file's source set, `files.source_aspects`, see `base_of` —
  plus what the file and every folder above it add; the resolved answer lives
  in `file_aspects`).

A step runs for a file when the two sets intersect. Union, never conjunction:
granting an aspect can therefore only ever ADD work, which is what makes a
finished run able to reopen (`runs.reconcile`) and what makes a demand safe.

**Not to be confused with `mpa_corpus.capabilities`**, which answers what a
step needs INSTALLED on the machine (`NodeType.requires`, `@plugin.readiness`,
scheduler reason `not_ready`). That is about the machine; this is about the
work. Two questions, two words, deliberately — see "One word for two
questions about an item".

Nor with `facet` (`mpa_corpus.fields`), which is a filterable FIELD. The two
words are synonyms in English and the collision is real, so: `facet` is
strictly the field, `aspect` is strictly the analysis scope.

## The one rule: an annotation is a cap

    gate(n) = declared(n)                          if n declares something
            = ⋃ { gate(m) | m consumes n }         otherwise
            = ALWAYS                               if that stays empty

    ALWAYS ∪ x = ALWAYS

Three cases doing three different things:

**Inherited — this is why only the ENDS get annotated.** The expensive steps
are the upper ones (dividing a 2000-page report), and nobody wants to annotate
them one by one: the annotation would have to name every descendant's aspects,
by hand, for ever, and forgetting one cuts thirteen thousand crops nobody
describes — silently, with a progress bar reading 100 %. So `store.item` on
`pdf/figure` is annotated `figures` and the whole crop branch inherits it,
because nothing on that branch has another consumer. A step feeding both text
and crops inherits both and runs when the file wants either, without anybody
writing it down.

**Cap — this is why an arm in the MIDDLE can be switched off.** A node that
says what it is for is for that and nothing else; it does not inherit. The VLM
transcription arm declares `vlm-text` and keeps `{vlm-text}` even though the
`text.compose` below it runs always. Without the cap, inheritance would be
monotone along the edges (`gate(arm) ⊇ gate(compose)`) and no arm feeding a
merge could ever be switched off — wanting the projection would want every arm
that feeds it. An earlier draft put a property on the EDGE for this; the cap
makes that unnecessary.

**ALWAYS — this is why today's corpus is a special case of tomorrow's.** A
graph with no annotation at all is ALWAYS everywhere and behaves exactly as it
does now. That is the whole migration, and it is also the smallest useful
configuration: annotate ONE node (the VLM arm) and everything else keeps
running, while pages without that aspect simply have no VLM reading.

ALWAYS absorbs in the union, and that is load-bearing rather than tidy: a node
feeding a consumer that always runs must always run too, even when a SECOND
consumer of it is gated. Treating ALWAYS as the empty set there would starve
the always-running consumer.

## What is NOT here

The gate says whether a step runs for a file. It does not say anything about
one item of that file — `item_exclusions` switches a single derived answer off,
and a `demand` computes a single artefact on request. Per-file is the whole
granularity of this module, on purpose: the two mechanisms either side of it
already cover finer, and a third spelling of "not this one" would be the
ambiguity this codebase keeps removing.
"""
from __future__ import annotations

from mpa_corpus import nodes as node_types

#: The gate of a step nothing has an opinion about: it runs for every file.
#: A sentinel and not `None`, because `None` is what a missing declaration
#: looks like on the way in and the two must not be one value — the whole
#: question this module answers is which of "nobody said" and "everybody" a
#: given node is.
ALWAYS = "always"

#: The one name a FILE may want that no step declares: every aspect there is,
#: including the ones a graph or a plugin adds later. What a person means by
#: "analyse this completely" — a list of today's names would quietly stop
#: meaning that the day a step with a new aspect is drawn. A gate nothing can
#: open (`[]`) stays shut; `ALL` opens what can be opened.
ALL = "*"


def levels(defined, served) -> list[dict]:
    """The levels a person picks from, restricted to what this graph serves.

    A level IS an aspect: its id is the name steps are annotated with, and the
    level adds only what a person reads — a name and a description in both
    languages (`LABEL_KEYS`), so the surface never names one itself — and its
    place in the order the picker offers. A level no step serves is dropped
    rather than shown: it would read as analysis asked for that never happens.

    "Everything" (`ALL`) is not among them. It is not an aspect anything is
    annotated with and nothing about it is an operator's to word or to remove;
    every picker offers it on its own."""
    served = frozenset(served)
    return [level for level in (_level(raw) for raw in defined)
            if servable(level, served)]


def servable(level: dict, served) -> bool:
    """Whether some step serves the aspect this level is."""
    return level["id"] in frozenset(served)


#: The words a level carries, in both languages the interface speaks. The
#: shape of the seeded fields (`name_de`/`name_en`) and for the same reason:
#: a person edits them in a form, and a pair of columns is what a form has.
LABEL_KEYS = ("name_de", "name_en", "hint_de", "hint_en")

#: Where an operator's levels are kept (`app_settings`). Empty means nobody has
#: changed them and the seed's apply — so a deployment that never opened the
#: dialog follows whatever the seed says in the next release.
LEVELS_SETTING = "aspect_levels"

#: How long an id, a name and a description may be. Generous; a limit at all
#: because the list travels with every project page.
_MAX_ID, _MAX_NAME, _MAX_HINT, _MAX_LEVELS = 80, 60, 400, 24

#: What an aspect name may be made of: what the seed and plugins write
#: (`semantic-search`, `pdf/figures`), and nothing that needs quoting.
_ID_CHARS = frozenset("-_./:")


def _level(raw: dict) -> dict:
    """One level in the shape everything downstream reads."""
    out = {"id": str(raw["id"]).strip()}
    for key in LABEL_KEYS:
        out[key] = str(raw.get(key) or "").strip()
    return out


def clean_levels(raw) -> list[dict]:
    """An operator's levels, checked. Raises `ValueError` with the reason.

    What is refused is what would make the picker lie: one aspect listed twice
    (a stored choice would match either), a name that is no aspect name, and
    the picker's own choices (`none`, `custom`, `*`) as levels. A name is not
    required — a level without one shows its aspect. An aspect need not be
    served today: a plugin that is down still declares its steps tomorrow, and
    its level is only hidden meanwhile."""
    if not isinstance(raw, (list, tuple)):
        raise ValueError("levels must be a list")
    if len(raw) > _MAX_LEVELS:
        raise ValueError(f"at most {_MAX_LEVELS} levels")
    out: list[dict] = []
    ids: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError("a level must be an object")
        level = _level({**entry, "id": entry.get("id") or ""})
        level_id = level["id"]
        if level_id in ("none", "custom", ALL):
            raise ValueError(f"reserved level id: {level_id!r}")
        if not level_id or len(level_id) > _MAX_ID \
                or not all(c.isalnum() or c in _ID_CHARS for c in level_id):
            raise ValueError(f"invalid aspect name: {level_id!r}")
        if level_id in ids:
            raise ValueError(f"aspect listed twice: {level_id!r}")
        for name_key in ("name_de", "name_en"):
            if len(level[name_key]) > _MAX_NAME:
                raise ValueError(f"level {level_id!r}: name too long")
        for hint_key in ("hint_de", "hint_en"):
            if len(level[hint_key]) > _MAX_HINT:
                raise ValueError(f"level {level_id!r}: description too long")
        ids.add(level_id)
        out.append(level)
    return out


def configured_levels(conn, seed, domain: int | None = None) -> list[dict]:
    """The levels a domain offers (`mpa_corpus.domains`, 2026-10-15: each
    group its own): the domain's, else the installation's, else the seed's.

    A stored value that no longer reads is treated as absent rather than as an
    empty list — "no levels at all" is a picker with nothing but "none",
    "everything" and "custom", which nobody chooses by writing broken JSON."""
    import json
    from mpa_corpus import domains
    from mpa_corpus import settings as engine_settings
    for where in ([domain, None] if domain is not None else [None]):
        raw = engine_settings.get_setting(
            domains.setting_key(LEVELS_SETTING, where), conn)
        if raw:
            try:
                return clean_levels(json.loads(raw))
            except (ValueError, TypeError):
                pass
    return as_levels(seed)


def as_levels(defined) -> list[dict]:
    """Levels as written (a seed, a stored list) in the shape everything reads,
    unfiltered."""
    return [_level(level) for level in defined]


def levels_customized(conn, domain: int | None = None) -> bool:
    """Whether the domain's own list is in force rather than the seed's."""
    from mpa_corpus import domains
    from mpa_corpus import settings as engine_settings
    return bool(engine_settings.get_setting(
        domains.setting_key(LEVELS_SETTING, domain), conn))


def store_levels(conn, raw, domain: int | None = None) -> list[dict] | None:
    """Keep a domain's levels, or forget them with `None` (the installation's,
    else the seed's apply again). Returns what is stored now, checked
    (`clean_levels`)."""
    import json
    from mpa_corpus import domains
    from mpa_corpus import settings as engine_settings
    key = domains.setting_key(LEVELS_SETTING, domain)
    if raw is None:
        engine_settings.set_setting(key, "", conn)
        return None
    levels_ = clean_levels(raw)
    engine_settings.set_setting(
        key, json.dumps(levels_, ensure_ascii=False), conn)
    return levels_

#: The channels a node's aspects may be keyed by, and what an unkeyed list
#: means. `store.item` publishes a text and embeds it under ONE step key, so
#: its two halves need two gates; every other kind has one. The vocabulary is
#: `exclusions.CHANNELS` deliberately — the same three words for the same three
#: things a publish produces.
BASE = "text"


def declared_of(node: dict, nt=None) -> dict[str, frozenset[str]]:
    """What this node DECLARES, per channel, resolved kind-then-instance.

    Two levels, and it is the shape `nodes.effective_params` already has: the
    KIND carries the default (from the built-in catalogue, or from a plugin's
    manifest via `plugin.node(aspects=...)`), the NODE overrides it. The kind
    cannot know everything — `store.item` is generic and publishes whatever it
    is wired to, so two instances in one graph serve `text` and `figures`.

    An empty declaration on the kind means "the kind does not say", NOT "no
    aspects". What follows from it is decided by the GRAPH, not here: such a
    node inherits the union of its consumers' gates (`gates`) and is ALWAYS
    only when nothing downstream gates it either — in isolation, or in an
    unannotated graph. So this is not the gate, and neither is the stored
    column `pipeline_nodes.aspects` it reads: an empty one in a wired graph
    usually means "runs for whatever the steps it feeds run for". The
    effective gate is `gates` (per channel `gates_for`), served per node as
    `gate` in the editor's payload; read that to know whether a step runs.
    """
    raw = node.get("aspects")
    if raw is None or raw == "" or raw == [] or raw == {}:
        if nt is None:
            try:
                nt = node_types.get(node["kind"])
            except KeyError:
                return {}
        raw = list(getattr(nt, "aspects", ()) or ())
    return normalise(raw)


def normalise(raw) -> dict[str, frozenset[str]]:
    """A declaration in either spelling, as {channel: aspects}.

    A bare list is the shorthand for the base channel and stays the normal way
    to write one — only `store.item` needs the keyed form, and a graph should
    not have to carry a map to say the ordinary thing.
    """
    if raw is None:
        return {}
    if isinstance(raw, dict):
        out: dict[str, frozenset[str]] = {}
        for channel, names in raw.items():
            clean = _clean(names)
            if clean:
                out[str(channel)] = clean
        return out
    clean = _clean(raw)
    return {BASE: clean} if clean else {}


def _clean(names) -> frozenset[str]:
    if names is None:
        return frozenset()
    if isinstance(names, str):
        names = [names]
    return frozenset(str(n).strip() for n in names if str(n).strip())


def _union(a, b):
    """Union in the gate lattice: ALWAYS absorbs."""
    if a is ALWAYS or b is ALWAYS or a == ALWAYS or b == ALWAYS:
        return ALWAYS
    return frozenset(a) | frozenset(b)


def gates(graph_nodes: list[dict], edges: list[dict]) -> dict[str, object]:
    """The gate per node id: a frozenset of aspect names, or `ALWAYS`.

    One reverse-topological pass — consumers are resolved before the nodes that
    feed them, which is what lets an unannotated node read its consumers'
    answers rather than recomputing them. Computed beside `graph.compute_keys`
    and served with the payload: the canvas must not recompute it, or there are
    two answers to "does this run".

    A cycle cannot happen in a publishable graph (`graph.topo_order` raises on
    one) and must not raise HERE — this is called from the scheduler's tick, and
    one bad draft must not stop the loop that would have scheduled every other
    pipeline. A node left unresolved by the walk falls back to ALWAYS, which is
    the safe direction: it computes too much, never too little.
    """
    by_id = {n["node_id"]: n for n in graph_nodes}
    consumers: dict[str, list[str]] = {n: [] for n in by_id}
    for e in edges:
        src, dst = e.get("from_node"), e.get("to_node")
        if src in by_id and dst in by_id:
            consumers[src].append(dst)

    declared: dict[str, dict[str, frozenset[str]]] = {}
    for node_id, node in by_id.items():
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            nt = None
        declared[node_id] = declared_of(node, nt)

    out: dict[str, object] = {}
    for node_id in reversed(_order(list(by_id), edges)):
        own = declared.get(node_id) or {}
        if own:
            # A cap: this node is for what it says and nothing else. The union
            # across its channels, because the gate of a node is "may it run at
            # all" and the vector half narrows the text half rather than
            # standing beside it (see `channel_gate`).
            gate: object = frozenset()
            for names in own.values():
                gate = _union(gate, names)
            out[node_id] = gate
            continue
        inherited: object = frozenset()
        for consumer in consumers.get(node_id) or ():
            inherited = _union(inherited, out.get(consumer, ALWAYS))
            if inherited == ALWAYS:
                break
        out[node_id] = ALWAYS if not inherited else inherited
    for node_id in by_id:
        out.setdefault(node_id, ALWAYS)
    return out


def _order(node_ids: list[str], edges: list[dict]) -> list[str]:
    """Dependency order, tolerant of a cycle. `graph.topo_order` is the strict
    one and belongs in validation; here a broken draft has to produce SOME
    order, because the scheduler's tick calls this."""
    from mpa_corpus import graph as graphs
    try:
        return graphs.topo_order(node_ids, edges)
    except ValueError:
        return list(node_ids)


def channel_gate(node: dict, channel: str, nt=None) -> object:
    """The gate of ONE channel of a node — what narrows a publish's vector half.

    The vector aspect is not a gate of its own, it NARROWS the text one:

        text published:  the node's base gate matches the file
        vector computed: the base gate matches AND this channel's gate does

    Three reasons, and the first is the one that makes it what a person means.
    Embedding without publishing does not exist ("publish first, then
    embed"), so an independent gate would allow a combination that yields
    no corpus; as a narrowing it cannot be expressed. Second, it is the shape
    the node already has — `work._embeddable_clause` says a `store.item` with
    its vector half on "still PUBLISHES every item it is responsible for; what
    this narrows is only which of them it embeds", and this is a coarser
    threshold of the same kind beside `min_chars`. Third, because the vector is
    a subset of the text, upstream inherits exactly one gate.

    An undeclared channel FOLLOWS the base, which is today's behaviour: a graph
    embeds what it publishes.
    """
    own = declared_of(node, nt)
    if not own:
        return ALWAYS
    if channel == BASE:
        return own.get(BASE) or ALWAYS
    named = own.get(channel)
    return named if named else (own.get(BASE) or ALWAYS)


def wants(gate: object, granted) -> bool:
    """Does a file with these aspects keep this gate open?"""
    if gate == ALWAYS:
        return True
    if not gate:
        return False
    granted = frozenset(granted or ())
    return ALL in granted or bool(frozenset(gate) & granted)


def catalog(graph_nodes: list[dict]) -> frozenset[str]:
    """Every aspect these nodes name. The registry is DERIVED, not kept: an
    aspect exists because a node declares it and stops existing when the last
    node stops naming it and nobody grants it any more.

    Names are free strings and global in the plain sense, because the demand
    side is not a pipeline's to own: `projects.aspects` and `files.aspects`
    hang off a project and a file and outlive every version of every graph. Two
    pipelines at once are the normal case, and if one spelled it `figures` and
    the other `bilder`, a file's annotation would work in only one of them and
    nothing would say so.
    """
    out: set[str] = set()
    for node in graph_nodes:
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            nt = None
        for names in declared_of(node, nt).values():
            out |= set(names)
    return frozenset(out)


# --- The wanted side: what a file is actually analysed for ---------------------
#
# Sources, and each keeps its own row in `file_aspects`: the base (the
# project's, or the scope the file's source set), every folder above the file,
# and the file itself. A row per source rather than one merged set, because
# taking a folder's annotation away must not silently remove what the base
# granted.

SRC_PROJECT = "project"
#: The base came from the file's source (`files.source_aspects`): a rule of a
#: directory agent said what this file is analysed for, in place of its
#: project's base.
SRC_SOURCE = "source"
SRC_FOLDER = "folder"
SRC_FILE = "file"
SOURCES = (SRC_PROJECT, SRC_SOURCE, SRC_FOLDER, SRC_FILE)


def _now() -> str:
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _decode(raw) -> list[str]:
    """A stored annotation as a flat list of names. Tolerates both spellings —
    the keyed form is a publish's two channels and the wanted side has no
    channels, so a project that somehow holds one is read as the union."""
    if not raw:
        return []
    if isinstance(raw, (list, tuple)):
        names = list(raw)
    elif isinstance(raw, dict):
        names = [n for v in raw.values() for n in (v or ())]
    else:
        import json
        try:
            return _decode(json.loads(raw))
        except (ValueError, TypeError):
            return []
    return sorted({str(n).strip() for n in names if str(n).strip()})


def _said(raw) -> bool:
    """Whether a stored set SAYS something — `[]` included, which says
    "analysed for nothing" — rather than being absent."""
    return raw is not None and raw != ""


def base_of(project_aspects, source_aspects, own) -> tuple[list[str], str, bool]:
    """The base a file's scope starts from: (names, label, whether the file's
    own set is already in it).

    THE seam between a file's source and its project, and the one place that
    decides it:

    * a file whose source set a scope (`files.source_aspects`, a rule of a
      directory agent) starts from THAT and not from its project's base —
      widening the project leaves it alone, because the person at the share
      said what this file is for;
    * on such a file the file's own set, where a person said one, REPLACES
      the source's (lower as well as higher; `[]` is analysed for nothing,
      NULL follows the source again) — the source gives a default, the
      platform keeps the last word, and the agent never writes that column,
      so the choice survives every restart and rule change;
    * every other file starts from its project's base and its own set ADDS,
      as it always did.

    Folders add on top in every case (`resolve_file`).
    """
    if _said(source_aspects):
        if _said(own):
            return _decode(own), SRC_FILE, True
        return _decode(source_aspects), SRC_SOURCE, True
    return _decode(project_aspects), SRC_PROJECT, False


def granted(conn, file_id: int) -> frozenset[str]:
    """What this file is analysed for, from the resolved table."""
    return frozenset(
        r[0] for r in conn.execute(
            "SELECT aspect FROM file_aspects WHERE file_id = ?", (int(file_id),)))


def resolve_file(conn, file_id: int) -> frozenset[str]:
    """Recompute one file's resolved set from its sources and store it.

    Returns what it wrote. The walk up `parent_id` happens HERE and exactly
    once per change, which is the whole reason the resolved table exists: the
    gating clause cannot afford it per item per tick.
    """
    row = conn.execute(
        "SELECT id, project_id, parent_id, aspects, source_aspects FROM files"
        " WHERE id = ?", (int(file_id),)).fetchone()
    if row is None:
        conn.execute("DELETE FROM file_aspects WHERE file_id = ?", (int(file_id),))
        return frozenset()

    wanted: dict[str, str] = {}          # aspect -> source
    project = conn.execute("SELECT aspects FROM projects WHERE id = ?",
                           (int(row["project_id"]),)).fetchone()
    names, label, own_in_base = base_of(project["aspects"] if project else None,
                                        row["source_aspects"], row["aspects"])
    for name in names:
        wanted[name] = label
    # The file's own wins the source label over a folder's, and a folder's over
    # the base's — the label answers "why", so the nearest reason is the
    # useful one.
    if not own_in_base:
        for name in _decode(row["aspects"]):
            wanted[name] = SRC_FILE
    parent_id = row["parent_id"]
    seen: set[int] = set()
    while parent_id is not None and int(parent_id) not in seen:
        seen.add(int(parent_id))
        up = conn.execute("SELECT parent_id, aspects FROM files WHERE id = ?",
                          (int(parent_id),)).fetchone()
        if up is None:
            break
        for name in _decode(up["aspects"]):
            wanted.setdefault(name, SRC_FOLDER)
        parent_id = up["parent_id"]

    conn.execute("DELETE FROM file_aspects WHERE file_id = ?", (int(file_id),))
    now = _now()
    for name, source in sorted(wanted.items()):
        conn.execute(
            "INSERT INTO file_aspects (file_id, aspect, source, granted_at)"
            " VALUES (?, ?, ?, ?)", (int(file_id), name, source, now))
    return frozenset(wanted)


def resolve_subtree(conn, file_id: int) -> int:
    """Re-resolve a folder and everything under it. What a folder annotation
    changes, and what a MOVE changes — a row that lands under a different
    parent inherits a different set, and nothing else would notice."""
    touched = 0
    frontier = [int(file_id)]
    while frontier:
        current = frontier.pop()
        resolve_file(conn, current)
        touched += 1
        frontier.extend(int(r[0]) for r in conn.execute(
            "SELECT id FROM files WHERE parent_id = ?", (current,)))
    return touched


def resolve_project(conn, project_id: int) -> int:
    """Re-resolve every file of a project. What changing the base costs."""
    ids = [int(r[0]) for r in conn.execute(
        "SELECT id FROM files WHERE project_id = ?", (int(project_id),))]
    for file_id in ids:
        resolve_file(conn, file_id)
    return len(ids)


def preview_change(conn, project_id: int, names, *, file_id: int | None = None,
                   pipeline: dict | None = None) -> dict:
    """What changing an annotation would TAKE AWAY, before anybody changes it.

    The project's base when `file_id` is None, otherwise that row's own set —
    which ADDS on most rows and REPLACES the source's scope on a file whose
    source set one (`base_of`); `names` None proposes "follow the source
    again" there. A project's base does not reach a file with a source scope,
    so changing it counts no such file.
    Nothing is written: the project's rows are read once and both answers —
    today's and the proposed one — are resolved in memory, the same walk
    `resolve_file` does, so a project of thousands of files costs one query.

    Counted over DOCUMENTS (folders are not analysed) and only where the
    analysis actually shrinks. Dropping a name is not by itself a loss: going
    from `minimal` to `standard` drops the name `minimal`, and every step it
    opened stays open because the tiers are annotated upwards. So with a
    pipeline at hand, a document counts only when some step — or one CHANNEL
    of one: the vector half of a publish is gated on its own (`gates_for`) —
    that has work for it (`work.files_in_scope`: the router decides that, not
    the gate) would stop; without one, every dropped name counts, which is the
    cautious answer.

    Returns `documents` (how many lose something), `aspects` (per dropped
    name, over those documents) and `steps` (per step and channel that stops,
    over those documents; `channel` is empty for the step as a whole). Nothing that was computed is deleted by the change itself —
    this is about what stops being computed, which is what a person lowering a
    level has to see before it happens to a whole project.
    """
    from mpa_corpus import tree
    project = conn.execute("SELECT aspects FROM projects WHERE id = ?",
                           (int(project_id),)).fetchone()
    if project is None:
        raise ValueError(f"no such project: {project_id}")
    proposed = None if names is None else _decode(list(names))
    if proposed is None and file_id is None:
        proposed = []
    rows = {int(r["id"]): r for r in conn.execute(
        "SELECT id, parent_id, aspects, source_aspects, content_type FROM files"
        " WHERE project_id = ?", (int(project_id),))}
    if file_id is not None and int(file_id) not in rows:
        raise ValueError(f"no such file in project {project_id}: {file_id}")

    resolved = _ProposedResolution(rows, project["aspects"], proposed,
                                   file_id).resolved
    gated = _gated_channels(pipeline)
    reach = _Reach(conn, pipeline, project_id)

    documents = 0
    per_aspect: dict[str, int] = {}
    per_step: dict[tuple[str, str], int] = {}
    for row_id, row in rows.items():
        if row["content_type"] == tree.FOLDER:
            continue
        before, after = resolved(row_id, False), resolved(row_id, True)
        dropped = before - after
        if not dropped:
            continue
        if pipeline is not None:
            stopped = _stopped_channels(gated, before, after, reach, row_id)
            if not stopped:
                continue
            for key in stopped:
                per_step[key] = per_step.get(key, 0) + 1
        documents += 1
        for name in dropped:
            per_aspect[name] = per_aspect.get(name, 0) + 1
    return {
        "documents": documents,
        "aspects": [{"aspect": name, "documents": n}
                    for name, n in sorted(per_aspect.items())],
        "steps": [{"node_id": node_id, "channel": channel, "documents": n}
                  for (node_id, channel), n in sorted(
                      per_step.items(), key=lambda kv: (-kv[1], kv[0]))],
    }


class _ProposedResolution:
    """Today's and the proposed annotation of a project's rows, in memory —
    the same reading `resolve_file` does (`base_of`, then the folders)."""

    def __init__(self, rows: dict, project_aspects, proposed: list[str] | None,
                 file_id: int | None) -> None:
        self.rows = rows
        self.proposed = proposed
        self.file_id = file_id
        self.base_now = project_aspects
        self.base_then = proposed if file_id is None else project_aspects

    def own(self, row_id: int, proposal: bool):
        """The row's own set as stored (None where it says nothing)."""
        if (proposal and self.file_id is not None
                and row_id == int(self.file_id)):
            return self.proposed
        return self.rows[row_id]["aspects"]

    def resolved(self, row_id: int, proposal: bool) -> frozenset[str]:
        rows = self.rows
        row = rows[row_id]
        own = self.own(row_id, proposal)
        names, _, own_in_base = base_of(
            self.base_then if proposal else self.base_now,
            row["source_aspects"], own)
        wanted = set(names)
        if not own_in_base:
            wanted |= set(_decode(own))
        parent = row["parent_id"]
        current: int | None = int(parent) if parent is not None else None
        seen: set[int] = {row_id}
        while current is not None and current in rows and current not in seen:
            seen.add(current)
            wanted |= set(_decode(self.own(current, proposal)))
            parent = rows[current]["parent_id"]
            current = int(parent) if parent is not None else None
        return frozenset(wanted)


def _gated_channels(pipeline: dict | None) -> dict[tuple[str, str], tuple]:
    # (node, channel) -> the conjunction that channel must satisfy. The base
    # channel is the step itself and is reported without a channel; another
    # one only where it gates differently, which today is the vector half of a
    # publish.
    gated: dict[tuple[str, str], tuple] = {}
    for node in (pipeline or {}).get("nodes") or []:
        base = gates_for(pipeline, node, BASE)
        if base:
            gated[(node["node_id"], "")] = base
        for channel in declared_of(node):
            if channel == BASE:
                continue
            narrowed = gates_for(pipeline, node, channel)
            if narrowed and narrowed != base:
                gated[(node["node_id"], channel)] = narrowed
    return gated


def _runs(conjunction: tuple, granted_: frozenset[str]) -> bool:
    return all(wants(gate, granted_) for gate in conjunction)


class _Reach:
    """Which files each gated step has work for at all.

    A gate says a step MAY run for a file; whether the file's kind ever
    reaches it is the router's, and a step on the other branch stops for
    nobody. Without this taking `standard` off two PDFs listed the office
    figure steps as losses (2026-10-06). Asked once per step, and only when
    something is dropped. A file nothing has divided yet has no work anywhere,
    which says nothing about where it will go — it keeps the cautious answer.
    """

    def __init__(self, conn, pipeline: dict | None, project_id: int) -> None:
        self.conn = conn
        self.pipeline = pipeline
        self.project_id = project_id
        self.by_node = {n["node_id"]: n
                        for n in (pipeline or {}).get("nodes") or []}
        self.reach: dict[str, set[int]] = {}
        self.divided: set[int] | None = None

    def __call__(self, node_id: str, row_id: int) -> bool:
        if self.divided is None:
            self.divided = {int(r[0]) for r in self.conn.execute(
                "SELECT DISTINCT file_id FROM items WHERE file_id IN"
                " (SELECT id FROM files WHERE project_id = ?)",
                (int(self.project_id),))}
        if row_id not in self.divided:
            return True
        if node_id not in self.reach:
            from mpa_corpus import work
            self.reach[node_id] = work.files_in_scope(
                self.conn, self.pipeline, self.by_node[node_id], active=True)
        return row_id in self.reach[node_id]


def _stopped_channels(gated: dict[tuple[str, str], tuple],
                      before: frozenset[str], after: frozenset[str],
                      reaches: _Reach, row_id: int) -> list[tuple[str, str]]:
    stopped = [key for key, conjunction in gated.items()
               if _runs(conjunction, before)
               and not _runs(conjunction, after)
               and reaches(key[0], row_id)]
    if not stopped:
        return stopped
    # A step that stops takes its halves with it; naming its vector
    # beside it would count one loss twice.
    whole = {node_id for node_id, channel in stopped if not channel}
    return [(node_id, channel) for node_id, channel in stopped
            if not channel or node_id not in whole]


# --- The gating clause --------------------------------------------------------

def wanted_sql(gate: object, alias: str, file_column: str = "") -> tuple[str, list]:
    """(clause, params) restricting a derivation to the files that want this.

    Appended by `work.pending_sql` and — this is the half that is easy to
    forget — by `work.scope_sql`, which is the DENOMINATOR of every progress
    bar. Gate only the numerator and files that are switched off sit in the
    denominator for ever: the run reads 40 %, finishes, and no counter can be
    trusted again.

    `ALWAYS` produces no clause at all, so an unannotated graph pays nothing
    for this feature existing.

    One EXISTS both dialects take, the shape `exclusions.absent_sql` already
    has. `file_column` is empty when the unit IS the file (`mpa/file`), and
    names the column reaching it otherwise (`ItemStorage.file_column`) — never
    spelled here, because a type that hangs off another item reaches its file
    through the same declaration.
    """
    if gate == ALWAYS:
        return "", []
    names = sorted(frozenset(gate or ()))
    if not names:
        # A gate nothing can open. Not "runs for everything" — that is ALWAYS —
        # so the derivation is empty, and `graph.warnings` is what tells a
        # person why a step they drew never gets a slot.
        return " AND 1 = 0", []
    target = f"{alias}.id" if not file_column else f"{alias}.{file_column}"
    # `ALL` granted opens every gate that can be opened at all.
    names = [*names, ALL]
    placeholders = ",".join("?" for _ in names)
    return (f" AND EXISTS (SELECT 1 FROM file_aspects fa WHERE"
            f" fa.file_id = {target} AND fa.aspect IN ({placeholders}))",
            list(names))


def paused_sql(alias: str, file_column: str = "") -> str:
    """The clause that keeps the scheduler off a project whose analysis is off.

    `projects.analysis_enabled` is not an aspect and does not pretend to be
    one: an aspect says what a file is analysed FOR, this says whether the
    regular runs pick the project up at all. It rides in the same place as the
    gate (`work._aspect_clause`) for the same reason the gate is there — both
    sides of every progress bar, and a demand (`ungated`) past it — and it
    removes nothing: what was computed stays, and switching it back on is the
    same query without the clause, so the backlog reappears by itself and a
    finished run reopens (`runs.reconcile`).

    Unlike a gate it applies to every node, annotated or not. A project that is
    switched off is switched off for the steps nobody annotated too.
    """
    target = f"{alias}.id" if not file_column else f"{alias}.{file_column}"
    return (" AND NOT EXISTS (SELECT 1 FROM files pf JOIN projects pp"
            " ON pp.id = pf.project_id"
            f" WHERE pf.id = {target} AND pp.analysis_enabled = 0)")


def gates_for(pipeline: dict, node: dict, channel: str = BASE) -> tuple:
    """The gates one CHANNEL of one node must satisfy — a CONJUNCTION.

    A tuple and not a single gate, because narrowing cannot be said as one set.
    The vector half of a publish runs where the file wants the base aspect AND
    the vector one; intersecting the two sets would say "wants an aspect that is
    in both lists", which for `text` beside `semantic-search` is the empty set —
    never embed, the exact opposite of the intent. Two membership tests are two
    clauses (`work._aspect_clause` emits one EXISTS each).

    `ALWAYS` entries are dropped: they constrain nothing, and an empty tuple
    therefore means "no clause at all" — what an unannotated graph gets.

    Resolution order:

    * a node that DECLARES nothing takes the graph's answer for it (inherited
      from its consumers, `gates`) and the same answer for every channel;
    * a node that declares is CAPPED, so its base channel is what it declared —
      **not** the union `gates` computed. The union is what UPSTREAM inherits,
      because upstream feeds both halves; it must not be what lets the text half
      through when only the vector aspect was granted.
    * an undeclared channel follows the base, which is today's behaviour: a graph
      embeds what it publishes.
    """
    cached = pipeline.get("_gates")
    if cached is None:
        cached = gates(pipeline.get("nodes") or [], pipeline.get("edges") or [])
        pipeline["_gates"] = cached
    inherited = cached.get(node["node_id"], ALWAYS)
    declared = declared_of(node)
    if not declared:
        return () if inherited == ALWAYS else (inherited,)

    own_base = declared.get(BASE)
    # A node declaring only a non-base channel still inherits its base: it has
    # said something about embedding, not about publishing.
    base_gate = own_base if own_base else inherited
    if channel == BASE:
        return () if base_gate == ALWAYS else (base_gate,)

    named = declared.get(channel)
    if not named:
        return () if base_gate == ALWAYS else (base_gate,)
    out = [g for g in (base_gate, named) if g != ALWAYS]
    return tuple(out)


def open_steps(pipeline: dict, granted, channel: str = BASE) -> frozenset[str]:
    """The step keys a file wanting `granted` keeps open on one channel.

    What reading the holdings AS IF they had been analysed for these aspects
    asks of a graph: a row under a step outside this set would not exist for
    such a file. Per STEP and not per row, so a read pays a key list, not a
    lookup per row — and nothing about the aspects is stored with the data, so
    a level renamed or an aspect added later changes no row.

    No order among aspects is assumed. A gate is a set any of whose names opens
    it, a channel a conjunction of gates (`gates_for`), and `minimal` below
    `standard` is only how the seed annotates (`graph._UP_FROM_*`); an aspect
    beside them answers the same way.
    """
    granted = frozenset(granted or ())
    return frozenset(
        node["step_key"] for node in pipeline.get("nodes") or []
        if node.get("step_key")
        and all(wants(gate, granted)
                for gate in gates_for(pipeline, node, channel)))
