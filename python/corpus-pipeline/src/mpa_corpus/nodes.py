"""Node type registry — what a pipeline can be built from.

Every node kind is described here ONCE: its ports, its parameters, which of
those parameters change its output, and how "already done" is recognised for an
item. Three consumers read this registry and therefore cannot drift apart:

  * the fingerprint (`mpa_corpus.graph.step_key`) hashes exactly the
    parameters marked `affects_output`,
  * the scheduler derives pending work from `completion` and picks the model
    from `model_param`,
  * the editor builds its inspector forms from the JSON this module serves via
    GET /api/admin/pipeline/node-types.

`affects_output` is the load-bearing flag. Moving a node on the canvas,
renaming it or changing its batch size must cost NOTHING; changing a prompt or a
model must make a new step. Anything a model or an extractor actually reads is
output-affecting — everything about scheduling and presentation is not.

Ids stay English (code identifiers, project rule); the interface translates them
through `pipeline.port.*` / `pipeline.node.*` in the i18n catalogue. Labels a
user types — the outcome list of a classifier, a node caption — are the user's
own text and are shown verbatim.

The German prompt bodies live in `prompts.py` beside this catalogue rather than
in the executors that send them: a default seeds a new node, and an unset node
parameter falls back to it, so the default is part of the step fingerprint.
Translating one would be a behaviour change and would need its own benchmark —
see CLAUDE.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mpa_corpus import content, fields, file_routes, sampling

# --- What a node works on ----------------------------------------------------
# A node reads items of one CONTENT TYPE and may produce items of another. The
# types themselves — what may be cited, what is indexed, what an address into
# one looks like — are declared in `mpa_corpus.content`; re-exported here
# because a node declaration reads better naming them directly.
FILE = content.FILE
PAGE = content.PAGE

#: The input type of a kind that works on any SUBDIVISION of a file — the text
#: spine: pick the live version, compose the branches, embed it.
#:
#: The same move `ANY_VISUAL` made one stage earlier, and for the same reason.
#: A file is divided into units and everything downstream works on the units: a
#: PDF into pages, a picture into the single unit that is the whole file, a
#: spreadsheet into its sheets. While there was one kind of file those three
#: kinds could say `mpa/page` and be right; the moment a second kind of
#: subdivision exists they are wrong, and wrong in the silent way — the step
#: selects no items, forever, and reports no backlog while doing it.
#:
#: Nothing in the engine names `mpa/page` any more. `layout.*` did, and the
#: reason was sound while it lasted — those steps opened a PDF and read its
#: geometry, and a kind whose executor can only do one thing must not claim it
#: can do more, or the palette offers it for a spreadsheet and the failure
#: happens at run time, on data. They are the PDF plugin's since 2026-08-25,
#: which is what removed the exception rather than arguing with it.
#:
#: `docgraph.link` came the other way and is worth reading as the model case:
#: it also opened a PDF, only ever to DRAW the page it shows a model — and
#: `mpa/page` says it can be drawn, so the host gets that picture from whoever
#: owns the type. It stopped being a step about PDFs without moving anywhere.
ANY_PART = "*part"

#: The input type of a kind that works on ANY item with a picture — the
#: describing, reviewing, sorting and embedding steps.
#:
#: Not a content type and never stored: it is a QUESTION the graph answers per
#: node. `vision.describe` used to read `mpa/figure`, which made "can be
#: described" and "is a rectangle on a PDF page" the same statement and left a
#: photograph that arrived as its own file permanently unselected. Now the kind
#: declares the facet it needs and the TOPOLOGY names the type: whatever the
#: node's predecessor produces, resolved by `work.item_type`.
#:
#: One node instance still works on exactly ONE type — that is deliberate.
#: `step_results` is keyed by (target_kind, target_id) and figure ids and item
#: ids both start at 1, so a step serving two types at once would merge figure
#: 7 with picture 7. Two types mean two nodes on the canvas, and because
#: `step_key` already hashes a node's predecessors, the two get different
#: fingerprints without the resolved type entering the hash — which is why
#: this change re-keys nothing that exists.
ANY_VISUAL = "*visual"

#: The input type of a kind that works on any item the corpus SAYS things
#: about — describing, judging, sorting, and embedding what was said.
#:
#: Narrower than `ANY_VISUAL`, and until 2026-08-24 the two were one. `visual`
#: meant "the host can get a picture", every vision step read exactly that, and
#: so admitting to being drawable enrolled a type in `vision.describe`. That is
#: right for a figure and a photograph and wrong for a page: a page can be
#: drawn, and drawing it is how it gets TRANSCRIBED. Welded together, giving a
#: page a picture — which is what lets one be visually embedded — would have
#: queued every page in the corpus for a description nobody asked for.
#:
#: So there are two questions and two facets. `ANY_VISUAL`: can I get a picture
#: of this. `ANY_DESCRIBED`: is one of these a subject.
ANY_DESCRIBED = "*described"

#: The input type of a kind that works on ANY item of a file — whatever it is
#: and however deep it sits. What publishes an item's text and what embeds it.
#:
#: The widest of the four and the last to arrive (2026-08-24), because the two
#: steps that need it were each written twice before anyone noticed they were
#: one step. Publishing the live text of a page was `store.page_text` over
#: `ANY_PART`; publishing the live text of a crop was `store.figure` over
#: `ANY_DESCRIBED`; the two differed in which table they read their candidates
#: from, and the tables differed in nothing. Same for `embed.pages` and
#: `embed.figures`, which agreed on their completion, their tier, their model
#: parameter and their batch size.
#:
#: A facet and not "every registered type": the FILE is not one of these. A
#: file's text is assembled from its parts (`projection.rebuild_file_text`) and
#: is not a candidate anything picks between.
ANY_ITEM = "*item"

# --- Completion predicates ---------------------------------------------------
# How the scheduler recognises that an item is done for a step. Everything
# except GENERIC keys off a domain table, so the migration needed only to
# backfill step_key and no work was rediscovered.
C_NONE = "none"                 # pass-through (source, merge): never pending
C_DOC_GRAPH = "doc_graphs"                   # docgraph.assemble marker
C_DOC_EVIDENCE = "doc_evidence_vectors"      # embed.evidence marker (per doc)

# The three an ITEM-level step writes. Unlike every predicate above, these do
# not name a table: the table comes from the item's content type
# (`content.DerivedStorage`), and the derivation resolves it per node instance
# from the type the topology gave it.
#
# `embed.pages` joined them when the pages became items (2026-08-24). It had a
# predicate of its own, `page_vectors` — one table, one bare id, named after
# the only kind of part there was. Its input type has been `ANY_PART` since
# stage 7, so a plugin's sheets went into that table under ids from another
# space, and sheet 7 was page 7.
# `C_PAGE_TEXT` was a fourth, and it named `part_text` — the reading of a part,
# keyed exactly as a statement is and held apart from one because a page's
# transcription felt unlike a crop's description. It merged into `C_STATEMENT`
# with the tables (2026-08-24): a reading IS a statement, with `role='read'`.
C_STATEMENT = "statement"                    # a reading, a description, a structure read
C_VECTORS = "vectors"                        # the text embedding
C_VISUAL_VECTORS = "visual_vectors"          # the visual embedding
#: A step that MERGES candidate readings — open when what it composed differs
#: from what its inputs now offer, rather than when it has no row at all.
#:
#: Row-existence completion is right for a step that reads an input once. It is
#: wrong for a merge, and dynamic analysis is what made that matter: compose
#: writes the baseline reading of page 42, somebody later grants the aspect that
#: switches on a better arm, the better reading lands in `item_statements` — and
#: the derivation sees a settled row and leaves it. The improvement is in the
#: corpus and nothing reads it.
#:
#: So the same shape `C_PROJECTION` already has: compare the value. It heals
#: itself the moment any arm says something new, with no invalidation
#: bookkeeping and nothing for the granting side to know about. The cost is the
#: one the projection already pays — a comparison per item per tick instead of
#: an existence check.
C_COMPOSED = "composed"
C_PROJECTION = "projection"     # store nodes: cheap, run on activation
C_GENERIC = "step_results"


#: The parameter types the inspector knows how to render. A type outside this
#: set does not fail visibly — the form falls back to a plain text box — so a
#: plugin that misspells `model` gets a text field where a model picker
#: belonged and nobody is told. Hence the set is named, and the plugin contract
#: refuses anything outside it.
PARAM_TYPES = ("string", "text", "prompt", "int", "float", "bool",
               "model", "embed_model", "vision_model", "select",
               "outcomes", "rules", "file_routes", "patterns", "cleanup",
               "mapping", "fields", "ask", "derivations")

#: The columns of a LIST-shaped parameter. A rules list, a pattern list and a
#: field mapping are all "a table of short strings" and differ only in their
#: headings, so the headings are declared here and served with the schema —
#: the inspector renders any of them, including one a plugin invents, without
#: knowing what it means. Anything absent from this table is a scalar.
LIST_COLUMNS: dict[str, tuple[str, ...]] = {
    "rules": ("id", "field", "op", "value"),
    # A file router's table: one fact of a file, each value to one outcome
    # (`mpa_corpus.file_routes`). No operator, because there is no order.
    "file_routes": ("id", "field", "value"),
    "patterns": ("pattern", "field", "value"),
    "cleanup": ("field", "pattern", "replace"),
    "mapping": ("from", "to"),
    # What a corpus can KNOW about a file — the DECLARATION, carried by the
    # projection (`declares_fields`) and by nothing else. An id nothing else
    # can spell, the semantic type, a name per locale, the further spellings a
    # query accepts, the vocabulary that labels the values, whether it belongs
    # in the filter surface and whether it shows on a hit row. See
    # `mpa_corpus.fields`, which reads a row, and `fields.NAME_COLUMNS`, which
    # is where a third locale gets a column.
    #
    # It carried `describe` and `from` besides, and sat on every extracting
    # step, until 2026-08-31. See `fields.Ask` for why those two left and why
    # `type` and `vocabulary` are copied rather than shared.
    "fields": ("id", "type", "name_de", "name_en", "aliases", "vocabulary",
               "facet", "display"),
    # What an extraction ASKS FOR. The prompt, written out — so it is in the
    # asking step's fingerprint, where a prompt belongs.
    "ask": ("field", "type", "vocabulary", "describe"),
    # A value computed out of the values above it (`attr.derive`). `op` picks
    # which cells matter: `copy`/`year` read `from`, `replace` reads `pattern`
    # and `value`, `default` reads `value`, `map` reads `vocabulary`.
    "derivations": ("to", "op", "from", "pattern", "value", "vocabulary"),
}

#: The comparison operators a `rules` row may name (`route.rule`; a file
#: router compares by equality only, `file_routes`). Declared here rather than only in the executor that applies
#: them, because the form has to OFFER them: a comparison typed into a text box
#: is a rule that silently falls back to equality. `runner._rule_matches` is the
#: half that answers them, and
#: `test_a_form_offers_what_a_reader_answers` holds the two together.
RULE_OPS = ("==", "!=", ">", ">=", "<", "<=")

#: How `attr.derive` computes a value out of the values above it. Same reason
#: as `RULE_OPS`: the vocabulary of a node belongs in the catalogue, which is
#: what the interface reads. `executors.attributes.derive` is the half that
#: applies them.
DERIVE_OPS = ("copy", "year", "replace", "default", "map")


@dataclass(frozen=True)
class Cell:
    """The SHAPE of one column of a list-shaped parameter.

    `LIST_COLUMNS` says which columns a table has; this says what one of them
    holds where it is not free text. Without it every cell rendered as a text
    box, so "does this field belong in the filter bar" was answered by typing
    the word `yes` — a boolean spelled by hand, with no way to see the other
    answers and every way to spell one that means nothing. Same argument as
    `Param.type` one level down: the registry describes, the editor renders.
    """
    type: str                       # string | text | bool | select
    options: tuple[str, ...] = ()


#: The columns that are NOT free text, per list-shaped parameter type. A column
#: absent here is a short string, which is what most of them are — a regex, a
#: field id, a replacement.
#:
#: The option lists are the same objects the readers check against, never
#: copies: a form that offered a seventh field type would offer one that
#: `fields.from_rows` silently turns back into `string`.
LIST_CELLS: dict[str, dict[str, Cell]] = {
    "rules": {"op": Cell("select", RULE_OPS)},
    "file_routes": {"field": Cell("select", file_routes.FIELDS)},
    "fields": {"type": Cell("select", fields.FIELD_TYPES),
               "facet": Cell("bool"),
               "display": Cell("select", fields.DISPLAY_ROLES)},
    # The sentence a model is asked with — prose, and the one cell of any of
    # these tables that is written in words rather than in identifiers.
    "ask": {"type": Cell("select", fields.FIELD_TYPES),
            "describe": Cell("text")},
    "derivations": {"op": Cell("select", DERIVE_OPS)},
}

#: A named group of parameters the form may fold away, empty for one that
#: stands on its own. It is a DECLARATION and not a guess from the name,
#: because folding a parameter away is a claim about how often it is reached
#: for, and only the catalogue that put it there can make it.
#:
#: `sampler` is the seven numbers that say how an answer is DECODED. They are
#: in the fingerprint like everything else `_llm` carries, and they are
#: nonetheless the parameters a person opens a step to read once and never
#: touches — the preset is the answer for both kinds of step
#: (`mpa_corpus.sampling`). Seven of them above a prompt pushed the prompt off
#: the panel. `num_ctx` and `max_tokens` deliberately stay outside: those two
#: are what an operator reaches for when a prompt no longer fits or an answer
#: comes back cut off, and both failures name them (`prompt_fit`,
#: `done_reason == "length"`).
S_SAMPLER = "sampler"
PARAM_SECTIONS = ("", S_SAMPLER)

#: The palette sections. Same reasoning: an unknown group makes a section the
#: interface has no name for.
#:
#: `store` used to be one section and meant two different jobs: the three
#: PROJECTIONS that write the state search and citations read, and the five
#: embedding steps that write step-keyed vectors nobody sees until a retrieval
#: arm asks for them. One label over both made "does this node publish
#: anything?" unanswerable from the palette.
GROUPS = ("ingest", "detect", "model", "flow", "projection", "embed")


# --- What a node PERSISTS ----------------------------------------------------
#
# Every step records its outcome; that is the ledger, not a sink, and it is not
# declared here. What IS declared is the data a step leaves behind, and above
# all WHO READS IT — which was the fact nobody could get at. It was spread over
# thirty executors, and the palette said `graphics.detect` was a detection step
# while it wrote six tables and a blob store.
#
# Three tiers, and the third one is the reason this exists:

#: Keyed by the step that made it. Invisible to the product until a projection
#: publishes it — nothing is lost, and nothing is read either.
T_DERIVED = "derived"
#: The live state. Search, citations and the facets read exactly this, only from
#: the primary pipeline, one writer per (kind, item type).
T_PROJECTION = "projection"
#: Live state written by a step that is NOT a projection. Every one of these is
#: a place where a graph publishes something without a projection node saying
#: so, which is what makes them worth naming rather than tolerating.
T_LIVE = "live"

#: What kind of thing is written. Ids, not table names: WHERE a statement or a
#: vector lands is the item type's business (`content.DerivedStorage`), and a
#: catalogue that named the table would be wrong for the next type.
W_TEXT = "text"                 # a candidate text OF an item — a
                                # reading, a description, a correction.
                                # The surface calls one of these an ITEM TEXT;
                                # `item_text` is the published row, which is
                                # why the code word stays `reading`.
W_BLOCKS = "blocks"             # layout blocks with coordinates
W_STATEMENT = "statement"       # something said about an item that
                                # is NOT a candidate for its text
W_ITEMS = "items"               # items of a type this step produced
W_ATTRIBUTES = "attributes"     # facts derived about a file
W_VECTORS = "vectors"           # a text embedding
W_VISUAL_VECTORS = "visual_vectors"
W_SEMANTICS = "semantics"       # how the blocks of a page relate
W_GRAPH = "graph"               # chapters, evidence units, links per document
W_BLOB = "blob"                 # bytes beside the file
W_RENDITION = "rendition"       # the whole file again, in another form
W_FILE_COLUMNS = "file_columns"  # the columns on `files` the search filters by
W_PROJECT_NAME = "project_name"  # the name of the project a file belongs to


#: The IN-PORTS, and what an edge into each of them MEANS.
#:
#: An edge says one of two things, and until 2026-09-04 only one kind could
#: tell them apart:
#:
#: * `in` / `items` — the things this step works on. What their type is, who
#:   made them, which generation they belong to. `work.item_type`,
#:   `work.item_source_key` and `work.upstream_item_types` walk this side.
#: * `text` — WHICH READING of them (or of their parts) this step reads. A
#:   reading is one item's text under one step's key (`item_statements`), and
#:   several may exist side by side: the text layer, the transcription, the
#:   composed one. `work.statement_steps` walks this side, nearest first.
#:
#: The projection got the pair first, because it was the kind where the
#: ambiguity was fatal. It was everywhere else too and merely quiet: the
#: metadata step read the pages of a report through the same unlabelled line
#: that a describe step reads a page for context, and both lines were drawn
#: exactly like the one that carries a step its items. A reader had to know
#: the executor to know what a connection meant.
#:
#: So every kind that reads a reading it did not write now declares `text`
#: beside its subject port. And the projection needs only ONE port again: a
#: reading names the item it is a reading of, so what to publish and which
#: words to publish for it are one answer, not two.
P_IN = "in"
P_TEXT = "text"
P_ITEMS = "items"

#: In-ports a kind can work without, so `graph.warnings` stays quiet about
#: them. A missing `text` is not a half-wired graph: a step with no reading
#: wired falls back to the nearest one upstream, which is what every graph
#: drawn before the port existed does.
_OPTIONAL_IN = (P_TEXT,)

#: The key a decision the MACHINE made carries in `step_results.detail`.
#:
#: A review step answers every item by itself and leaves the answer open; the
#: queue a person works through is exactly the rows carrying this. One word in
#: one place, rather than a second table saying the same thing — and in the
#: catalogue rather than in the executor, because the surface that renders the
#: queue has to recognise it without importing the runner.
AUTO_DECISION = "auto"

#: How that key reads inside the stored JSON, for a SQL `LIKE`. Both dialects
#: have to find these rows and neither is asked to parse JSON for it; the
#: pattern is only ever applied under a `step_key`, so nothing else's detail
#: can match it by accident.
AUTO_DECISION_LIKE = '%"' + AUTO_DECISION + '": true%'


@dataclass(frozen=True)
class Write:
    """One thing a node persists, and who gets to read it."""
    what: str
    tier: str


def _derived(*what: str) -> tuple[Write, ...]:
    return tuple(Write(w, T_DERIVED) for w in what)


#: Vectors are `T_LIVE`, not `T_DERIVED`, and the distinction is the whole
#: point of the tier: retrieval reads a step's vectors DIRECTLY — the graph
#: names the channel (`graph.vector_channels`) and the dense arms read the rows
#: under that step key. There is no projection node between, so "invisible
#: until something publishes it" is false for them, and a node that computes
#: what the search reads should say so on the canvas.
def _vectors(what: str) -> tuple[Write, ...]:
    return (Write(what, T_LIVE),)



@dataclass(frozen=True)
class Param:
    """One parameter of a node type.

    `affects_output` decides whether this value goes into the fingerprint — i.e.
    whether changing it invalidates the results the step has already produced.
    """
    type: str                       # string | text | prompt | int | float | bool
                                    # | model | embed_model | vision_model
                                    # | select | outcomes | rules
    default: Any = None
    affects_output: bool = True
    options: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    placeholders: tuple[str, ...] = ()   # allowed {…} slots in a prompt
    required: bool = True
    #: The group of the form this parameter folds into. See `PARAM_SECTIONS`.
    section: str = ""
    #: An opt-in added to a node type that already has keyed results: at its
    #: default it stays out of the fingerprint, so adding it re-keys nothing,
    #: and only a node that turns it on gets a new step key (2026-11-30).
    keyed_when_set: bool = False

    @property
    def columns(self) -> tuple[str, ...]:
        """The headings of a list-shaped parameter, empty for a scalar."""
        return LIST_COLUMNS.get(self.type, ())

    @property
    def cells(self) -> dict[str, Cell]:
        """The columns of a list-shaped parameter that are not free text."""
        return LIST_CELLS.get(self.type, {})


@dataclass(frozen=True)
class NodeType:
    kind: str
    group: str                      # ingest | detect | model | flow | store
    #: The content type one item of work is. It decides what the scheduler
    #: counts against and what an item id refers to.
    input_type: str
    inputs: tuple[str, ...] = ("in",)
    outputs: tuple[str, ...] = ("out",)
    params: dict[str, Param] = field(default_factory=dict)
    model_param: str | None = None  # param naming the LLM (scheduler affinity)
    #: The BOOLEAN parameter that has to be true for the model to be spent at
    #: all, empty for a kind that always spends one.
    #:
    #: One kind needs it and it is the one that publishes an item: what it
    #: costs depends on whether its vector half is switched on, and both
    #: readers of `model_param` are about COST — which model to keep warm, and
    #: whether the brake that gives the GPU to the chat holds this step. A
    #: text-only projection spends nothing, so a brake that held it would stop
    #: the corpus publishing for no saving at all.
    #:
    #: Declared rather than inferred: "does this step spend a model" is asked
    #: by the scheduler about a kind it may never have heard of, and reading a
    #: parameter whose name it guessed is how the two come to disagree.
    model_gate: str = ""
    completion: str = C_GENERIC
    #: The content type this node PRODUCES, when it differs from what it reads
    #: — `graphics.detect` reads pages and makes figures. Empty means it works
    #: in place and produces items of the type it read.
    output_type: str = ""
    singleton: bool = False         # at most once per pipeline
    #: One item in, its results out, nothing shared between items: two slices
    #: of this step may run beside each other on disjoint files
    #: (`scheduler_step_slices`, `backlog.claim`). False keeps one writer per
    #: fingerprint — the safe answer for a kind that composes per file or per
    #: project, where two slices could interleave on the same subject. Every
    #: contributed kind is one by the contract (`plugins._node_type`); a
    #: built-in is one where its executor writes nothing beyond the items and
    #: files of its own slice — `store.item`, `text.compose`, `route.file`,
    #: `attr.regex`, `attr.lookup` (2026-12-18). Safe because the lease is per
    #: FILE: what such a step keeps per file (`projection.rebuild_files`) is
    #: rebuilt by the one slice that holds the file.
    item_wise: bool = False
    #: Its answer for an item is a function of its key and of what the file's
    #: BYTES give at the item's address — never of a name, a path, a project
    #: or another reading. A copy of a file then needs no second computation:
    #: the twin's answer is recalled (`mpa_corpus.copies`, within one owner).
    #: Every contributed kind is one by the contract (`plugins._node_type`):
    #: a plugin is told an item's address and media type and fetches bytes and
    #: the host's renditions of them, and nothing else. No built-in is one —
    #: `route.file` and `attr.*` read names, and the model steps read readings
    #: (`store.item` reuses a twin's vector by comparing its text instead).
    answers_the_bytes: bool = False
    dynamic_outputs: str | None = None   # param holding user-defined ports
    #: `plugin_id@version` for a kind that came from a manifest, empty for a
    #: built-in one. Which plugin a kind belongs to, as the palette groups and
    #: names it — and NOT necessarily what enters its fingerprint: that is
    #: `version` below.
    plugin: str = ""
    #: The version of THIS kind's code, for a contributed kind: the node's own
    #: (`Plugin.node(version=)`), or the plugin's where the node names none.
    #: `plugin_id@version` of it goes into the step fingerprint
    #: (`graph._origin_of`) — a plugin's code is as much an input to its output
    #: as a prompt is, and without it an upgraded step would silently reuse
    #: results the old code produced. Per node since 2026-11-03: with the
    #: plugin's version in every key, adding one step to a plugin re-keyed
    #: every other step of it and everything below them.
    version: str = ""
    #: What this kind is CALLED and what it DOES, per locale — for a
    #: contributed kind only.
    #:
    #: The engine's own kinds are named in the editor's message catalogue,
    #: which is where a first-party string belongs: it is translated with the
    #: rest of the interface and it does not travel over a wire. A plugin's
    #: kind has no entry there and never will — a third party cannot add one —
    #: so the editor drew it as its raw id, `pdf:transcribe`, beside cards
    #: reading "Seite transkribieren (VLM)". That was tolerable while a
    #: contributed step was a demonstration and stopped being tolerable when
    #: the seeded pipeline was mostly contributed steps (2026-08-24).
    #:
    #: Empty for a built-in, always: two places naming the same kind is the
    #: pair that drifts, and the catalogue wins because it is translated.
    name: dict[str, str] = field(default_factory=dict)
    description: dict[str, str] = field(default_factory=dict)
    # The executor opens the original PDF (bytes, text layer or page render)
    # directly — a side input the edges do not show, surfaced on the card so
    # the graph never hides where a step's data really comes from.
    reads_source: bool = False
    #: This kind writes rows into `file_attributes`. The projection step reads
    #: the flag rather than a list of kinds, so a plugin that derives an
    #: attribute is projected like a built-in one and nothing central has to
    #: learn its name.
    writes_attributes: bool = False
    #: This kind carries the field DECLARATION — what a corpus can know about
    #: a file, what each fact is called, how it sorts and whether it is a
    #: facet (`fields.declared`, the `fields` parameter).
    #:
    #: Exactly the attribute projection, and declared rather than inferred from
    #: the parameter's name: `fields.declared` asks the catalogue about kinds
    #: it may never have heard of, and a plugin that ships its own projection
    #: says so here instead of being recognised by a spelling. Until
    #: 2026-08-31 every attribute step carried the table, which meant a second
    #: extractor had to repeat the whole declaration and the copies were
    #: resolved by topology — a second silent precedence beside the one that
    #: resolves the values.
    declares_fields: bool = False
    #: What this kind PERSISTS, and at which tier — see `Write` above. Empty
    #: for a step that only decides (a gate, a router, a merge): it records an
    #: outcome like every step does and leaves no data behind. Served with the
    #: schema, so the editor marks a node that publishes rather than leaving it
    #: to the palette section, and read by `graph.warnings` to find the places
    #: where a step's output reaches no reader.
    writes: tuple[Write, ...] = ()
    #: WHICH whole-file forms it produces, by the bare word whoever makes them
    #: chose (`renditions.SEARCHABLE` is the one the platform itself asks for).
    #: `writes` says THAT one is produced, which is what the canvas needs; this
    #: says which, which is what a graph needs to be seeded — "who makes a
    #: searchable copy of a PDF" has to be answerable from declarations, or the
    #: seed is back to naming a step.
    renditions: tuple[str, ...] = ()
    #: What this kind needs installed on the MACHINE, as a capability name
    #: (`mpa_corpus.capabilities`). The scheduler holds the step back while the
    #: answer is no and says which name is missing — the same question
    #: `@plugin.readiness` answers for a plugin, for the kinds the engine
    #: ships. Empty for everything that needs nothing but Python.
    #:
    #: A name and not a probe: the catalogue is data that the editor and the
    #: schema route serve, and a callable in it would not survive the trip.
    requires: str = ""
    #: Which ASPECTS this kind serves by default — what a file has to be
    #: analysed FOR before this step runs at all (`mpa_corpus.aspects`).
    #:
    #: Not to be confused with `requires` two fields up: that names what has to
    #: be INSTALLED where the step runs and is about the machine. This is about
    #: the work, and the two are deliberately different words.
    #:
    #: Empty means the kind does not say, NOT "no aspects" — such a node ends up
    #: `ALWAYS` unless its instance overrides, which is how every graph that
    #: exists today keeps running unchanged. A plugin declares it through
    #: `plugin.node(aspects=...)` and it arrives in the manifest, because what a
    #: step is FOR is a property of its code and moves with its version; a live
    #: probe would mean a graph could not be fingerprinted, drawn or scheduled
    #: while a plugin restarts (see `graph._origin_of`).
    #:
    #: The KIND carries the default and the NODE overrides it
    #: (`aspects.declared_of`), the shape `effective_params` already has: a
    #: generic kind cannot know: `store.item` publishes whatever it is wired to,
    #: and two instances in one graph serve `text` and `figures`.
    #:
    #: Deliberately NOT in the step fingerprint (`graph.step_key`). An aspect
    #: says WHETHER a step is computed, never what comes out of it, and putting
    #: it in the hash would re-key the entire corpus the first time anybody
    #: annotated anything. It is in `runs.graph_key` instead, where the ports
    #: already are.
    aspects: tuple[str, ...] = ()
    #: A step whose answer a PERSON may revise. It runs like any other and
    #: settles every item it is given; what makes it different is that its
    #: answer is provisional — the queue it leaves is "decided by the machine,
    #: not yet looked at", and a person may come back and say otherwise.
    #:
    #: It meant the opposite until 2026-08-28 (`manual`): the worker never
    #: picked the step up at all, so an item sat at it for ever and nothing
    #: downstream of a review step ran until somebody clicked. A queue that
    #: stops a pipeline is a queue nobody gets to the bottom of, and the
    #: analysis it holds up is the analysis that would have told the person
    #: what they are looking at.
    #:
    #: Declared and not a name in the loop: `human.review` was spelled out in
    #: the scheduler, which is one more question a contributed kind could not
    #: answer about itself.
    revisable: bool = False


# --- Shared parameter shapes -------------------------------------------------

def _batching() -> dict[str, Param]:
    """Scheduling knobs. Deliberately NOT output-affecting: retuning the batch
    size of a running pipeline must never invalidate a single result."""
    return {
        "batch_size": Param("int", 64, affects_output=False, minimum=1,
                            maximum=4096),
        "min_batch": Param("int", 1, affects_output=False, minimum=1,
                           maximum=4096),
        "priority": Param("float", 1.0, affects_output=False, minimum=0.1,
                          maximum=10.0),
        "max_attempts": Param("int", 3, affects_output=False, minimum=1,
                              maximum=10),
    }


def _llm(num_ctx: int, max_tokens: int, *,
         structured: bool = False) -> dict[str, Param]:
    """The model parameters every step that spends one carries: how much
    context it gets, how much answer it may produce, and HOW that answer is
    decoded.

    The sampler used to be one number, `temperature`, defaulting to **0.0**.
    Greedy decoding is not the neutral setting it looks like — for the model
    family this deployment runs it is the documented way to get endless
    repetitions, and it is the one setting a retry cannot escape, because
    `argmax` over an unchanged input is unchanged. `mpa_corpus.sampling` holds
    the presets and the reasoning; `structured` picks between them.

    All of it sits in the FINGERPRINT, deliberately. A sampler is not a
    display preference: it decides what came out, so two steps that decoded
    differently are two steps, and `test_step_contract` is meant to go red when
    one of these numbers moves. That the whole corpus re-derives once when they
    move is the honest price of having been greedy until now.
    """
    preset = sampling.STRUCTURED if structured else sampling.PROSE
    return {
        "num_ctx": Param("int", num_ctx, minimum=512, maximum=262144),
        "max_tokens": Param("int", max_tokens, minimum=32, maximum=32768),
        # Never 0 by default. An operator may still set it — a pinned answer is
        # a legitimate thing to want — but they have to mean it.
        "temperature": Param("float", preset.temperature, minimum=0.0,
                             maximum=2.0, required=False, section=S_SAMPLER),
        "top_p": Param("float", preset.top_p, minimum=0.0, maximum=1.0,
                       required=False, section=S_SAMPLER),
        "top_k": Param("int", preset.top_k, minimum=0, maximum=200,
                       required=False, section=S_SAMPLER),
        # The floor that keeps a structured step near-deterministic without
        # being greedy: it cuts the tail RELATIVE to the best token, so the
        # answer stays fixed where the model is sure and keeps just enough
        # noise to leave a cycle where it is not.
        "min_p": Param("float", preset.min_p, minimum=0.0, maximum=1.0,
                       required=False, section=S_SAMPLER),
        # 1.0 is off, and off is right for a step whose answer is a form: JSON
        # is built out of tokens that HAVE to repeat, and a penalty hard enough
        # to break a decoder loop is hard enough to close a string early.
        "repeat_penalty": Param("float", preset.repeat_penalty, minimum=1.0,
                                maximum=2.0, required=False,
                                section=S_SAMPLER),
        "repeat_last_n": Param("int", preset.repeat_last_n, minimum=0,
                               maximum=4096, required=False,
                               section=S_SAMPLER),
        # The same intent in the vocabulary an OpenAI-compatible service
        # understands — the route `llm.crosscheck` and the vLLM vision services
        # take. Not a translation of the one above: an additive penalty and a
        # multiplicative one are not the same number.
        "presence_penalty": Param("float", preset.presence_penalty,
                                  minimum=0.0, maximum=2.0, required=False,
                                  section=S_SAMPLER),
    }


# --- Default prompts ---------------------------------------------------------
# From prompts.py beside this module, imported lazily so the catalogue stays
# importable without numpy present (the frontend schema route must work
# on a bare install).

def _default_prompts() -> dict[str, str]:
    from mpa_corpus import prompts
    return {"meta": prompts.META_PROMPT,
            "describe": prompts.DEFAULT_DESCRIBE_PROMPT,
            "link": prompts.DEFAULT_LINK_PROMPT,
            "analyze": prompts.DEFAULT_ANALYZE_PROMPT}


def _prompt(slot: str, placeholders: tuple[str, ...]) -> Param:
    return Param("prompt", default=("__prompt__", slot),
                 placeholders=placeholders)


# --- The registry ------------------------------------------------------------

NODE_TYPES: dict[str, NodeType] = {}


def _register(nt: NodeType) -> NodeType:
    NODE_TYPES[nt.kind] = nt
    return nt


# Ingest ----------------------------------------------------------------------

_register(NodeType(
    kind="source.documents", group="ingest", input_type=FILE,
    inputs=(), outputs=("out",), completion=C_NONE, singleton=True,
))

_register(NodeType(
    # Publishes an ITEM: chooses which candidate text is the live one — a
    # page's reading, a crop's description, a sheet's contents — writes it to
    # `item_text` / `items_fts`, and embeds exactly that text.
    #
    # It was two nodes, `store.text` and `embed.items`, and they were the same
    # step said twice. Both worked on `ANY_ITEM`. Both resolved the text
    # through the same precedence — `statements.embedded_text` exists because
    # the embedding had to rebuild what the projection had just written, and a
    # trace view had to rebuild it a third time to show a person what went in.
    # Split, the two answers could differ and nothing said so: a vector under
    # one step key over a text published under another, with no row relating
    # them, so "show me the text this vector was made from" was a join nobody
    # could write. Merged they share a key, and that question is a lookup.
    #
    # The vector half is a PARAMETER (`embed`) and not a second node, because
    # a text-only pipeline is a legitimate thing to want and a second node is
    # not how you say so. What it writes follows the parameter
    # (`nodes.writes_of`), so a card never promises a vector nobody will make.
    #
    # Singleton per type WITHIN a pipeline (`graph.validate` counts per
    # graph): two of these on one type would be two answers about the same
    # item from the same graph, and nothing could say which is published. Two
    # PIPELINES with one each is the normal case since 2026-08-26 — the
    # projection is step-keyed, so each holds its own. A graph that publishes
    # both a report's pages and the crops on them needs one of these for each.
    #
    # ONE IN-PORT, and it carries READINGS. It had two — `text` and `items` —
    # from the day the ambiguity was found until the day the ambiguity was
    # named: a reading is a text OF an item, so the items are the items of the
    # readings that arrive, and asking for them separately was asking the same
    # question twice. What made two ports necessary was that an edge could not
    # say which of the two it was; now it can, everywhere.
    #
    # Where the words and the things genuinely come from different steps —
    # the text of a page as the reading of the figures on it — the pairing is
    # a step of its own (`read.pair`) and this one takes its reading like any
    # other.
    #
    # It declared a `W_PASSAGE` write beside its text one until 2026-09-04.
    # The two were one fact said twice — publishing an item's text IS putting
    # it in the passage index, and no graph could have one without the other.
    kind="store.item", group="projection", input_type=ANY_ITEM,
    inputs=(P_TEXT,),
    outputs=("out", "error"), completion=C_PROJECTION, singleton=True,
    # Its rows are per item and its file text per file, and the lease gives a
    # file to one slice: 356,042 items waited behind one writer per item type
    # on the house installation (2026-12-18).
    item_wise=True,
    model_param="model", model_gate="embed",
    writes=(Write(W_TEXT, T_PROJECTION), Write(W_VECTORS, T_LIVE)),
    params={
        # Whether this step also embeds what it publishes. Output-affecting:
        # switching it on is not a re-run of the same step, it is a step that
        # produces a vector where there was none.
        "embed": Param("bool", True),
        "model": Param("embed_model", "qwen3-embedding:4b", required=False),
        "num_ctx": Param("int", 8192, minimum=512, maximum=131072),
        # How much text is worth a vector. An item under it is out of SCOPE
        # for the vector half, not pending — a blank page would otherwise sit
        # in the backlog for ever. Its TEXT is still published; that is the
        # whole difference between a threshold on a merged step and the two
        # separate scopes the two nodes had.
        "min_chars": Param("int", 1, minimum=0, maximum=10000),
        "max_chars": Param("int", 6000, minimum=100, maximum=100000),
        "batch": Param("int", 16, affects_output=False, minimum=1, maximum=256),
        **_batching(),
    },
))

# Block-level ingestion (document graph, 2026-08-18) ---------------------------
#
# Three node kinds stood here — `layout.route`, `layout.native`,
# `layout.paddle` — and every one of them opened a PDF. They are the PDF
# plugin's since 2026-08-25 (`pdf:layout_route`, `pdf:blocks`,
# `pdf:blocks_vlm`), which is what took `pymupdf` out of this package. What is
# left of them here is a DECLARATION any plugin may make: `W_BLOCKS` says a
# step produces the layout blocks of a part, and `nodes.writes_blocks` is how
# the link step and the assembly find one without knowing its name.

_register(NodeType(
    # A reading is a part and a text. Where the two come from different steps,
    # this is what puts them together.
    #
    # Most steps that write a text write it against the item they worked on,
    # so the reading exists the moment the text does and nothing has to pair
    # anything. What needs a step is a text that sits at another LEVEL than
    # the items it should be a reading of: the page's words as the reading of
    # the figures cut out of it, the blocks of a page as the reading of the
    # page. The relation between the two types decides which of the three it
    # is, because the registry already knows it and a parameter would only be
    # a second place to get it wrong:
    #
    #   same type   -> adopt it, unchanged, under this step's key
    #   one below   -> assemble the pieces in their own order
    #   one above   -> inherit what the parent says
    #
    # It writes a reading like any other producer, so the projection takes it
    # by the same port as it takes a transcription.
    kind="read.pair", group="ingest", input_type=ANY_ITEM,
    inputs=(P_ITEMS, P_TEXT),
    outputs=("out", "empty"), completion=C_STATEMENT,
    params=_batching(),
    writes=_derived(W_TEXT),
))

_register(NodeType(
    # One text version covering ALL pages: per page the nearest upstream text
    # version that has a row (branch-routed producers cover disjoint pages).
    # Downstream single-text readers (metadata, grounding, page embedding, the
    # projection) hang off this one step.
    kind="text.compose", group="ingest", input_type=ANY_PART,
    # Its input IS readings — it merges the candidates of a part into the one
    # every reader downstream hangs off — so its single port is `text`.
    inputs=(P_TEXT,),
    # Value-based since 2026-09-13 (`C_COMPOSED`), and it had to be: this is the
    # step a late-arriving reading has to reach. With row-existence completion a
    # transcription granted after the fact was composed by nobody.
    outputs=("out",), completion=C_COMPOSED,
    # Per part: it reads the candidates of one item and writes one reading of
    # it, nothing shared between parts.
    item_wise=True,
    params=_batching(),
    writes=_derived(W_TEXT),
))

_register(NodeType(
    # Cuts the reading of a part into PASSAGES — the retrieval unit of a
    # textbook RAG (2026-09-28, "A textbook RAG has passages, not a page
    # vector"). Deterministic, no model: paragraph boundary before
    # sentence boundary before a hard cut, an overlap into the neighbour, a
    # short tail joined to the passage before it (`executors.chunk`).
    #
    # It MAKES items of a type (`mpa/passage`, under the part), through the
    # same door a plugin's crops come in by, and it writes each passage's
    # reading under its own key — so the projection below it takes a passage
    # exactly as it takes a page. The context line (report, place, nearest
    # heading) travels as the item's `label`, which `store.item` embeds
    # together with the verbatim text; a person is shown the text.
    #
    # Value-based completion (`C_COMPOSED`), for the reason the merge has it:
    # a reading that arrives late — the OCR of a scanned annex granted a week
    # after the pages were cut — has to reach this step, or the passages of
    # that page stay the passages of an empty string. What it compares is the
    # reading it cut, which it records under its own key beside the passages.
    kind="text.chunk", group="detect", input_type=ANY_PART,
    inputs=(P_TEXT,),
    outputs=("out", "empty"), completion=C_COMPOSED,
    output_type=content.PASSAGE,
    params={
        # A few hundred words: long enough to carry a statement with its
        # numbers, short enough that one vector means one thing. Chars and not
        # tokens, because a cut has to be reproducible without a tokeniser.
        "target_chars": Param("int", 1500, minimum=200, maximum=20000),
        "overlap_chars": Param("int", 200, minimum=0, maximum=5000),
        # No passage shorter than this stands alone: a cut never lands closer
        # to the start, and a tail below it joins its predecessor.
        "min_chars": Param("int", 200, minimum=0, maximum=5000),
        # Whether the context line is written at all. In the fingerprint
        # because the line is embedded: two steps that embed different strings
        # are two steps.
        "context": Param("bool", True),
        **_batching(),
    },
    writes=_derived(W_TEXT, W_ITEMS),
))

_register(NodeType(
    kind="route.rule", group="flow", input_type=ANY_DESCRIBED,
    # Rules are asked about the item's own words (`description_length`,
    # `digit_ratio`), which is a reading and not the item.
    inputs=(P_IN, P_TEXT),
    outputs=("other",), completion=C_GENERIC, dynamic_outputs="rules",
    params={
        # Deterministic pre-sorting without a model: each rule is
        # {name, field, op, value}. "number-critical" is largely decidable this
        # way (a table, a high digit density) and then costs no LLM round.
        "rules": Param("rules", default=()),
        **_batching(),
    },
))

_register(NodeType(
    # Which branch a FILE goes down — the deterministic counterpart to
    # `route.rule`, one level up. It exists because "is this a picture?" was
    # otherwise a regex over a filename in every graph that wanted an image
    # branch, while the corpus had the answer in a column the whole time.
    #
    # The rules are a TABLE over one of three facts, each value to one
    # outcome (`mpa_corpus.file_routes`, 2026-10-28): no rule comes before
    # another, so what an outcome receives depends on its own values alone,
    # and the steps below it are keyed by those (`file_routes.port_key`)
    # rather than by the whole table. The facts:
    #
    #   plugin        who CLAIMS this file type (`image`, `pdf`), empty for a
    #                 kind nobody claims. It follows the manifest, so a plugin
    #                 that adds `.webp` tomorrow routes new files without the
    #                 graph being edited.
    #   content_type  the media type on the row (`image/png`), what the seed
    #                 routes on.
    #   extension     lower-case, with the dot (`.png`).
    #
    # The name and the size were facts too, with ordered comparisons; a list
    # whose first match wins cannot say which files an outcome receives
    # without reading every rule before it, and nothing routed on them.
    #
    # Folders are out of scope, like the attribute steps: a folder is a row in
    # `files` and is not a document, and routing one would give every branch a
    # permanent backlog of directories.
    kind="route.file", group="flow", input_type=FILE,
    outputs=(file_routes.OTHER,), completion=C_GENERIC, dynamic_outputs="rules",
    # One row of `files` in, one outcome out. A re-keyed router re-routes every
    # file: 3,045 slices one after another, 42 minutes in which nothing below
    # it had work (2026-12-17).
    item_wise=True,
    params={
        "rules": Param("file_routes", default=()),
        **_batching(),
    },
))

# Attributes (what is KNOWN about a file, 2026-08-21) --------------------------
#
# The two deterministic ways a fact about a file arises — read its name, look
# it up somewhere — plus the projection that decides which of the competing
# answers is the live one. What used to be `ingest.parse_filename` and
# `ingest.match_register`, with the archive's own vocabulary moved OUT of the
# code and into these parameters. See `mpa_corpus.executors.attributes`.


def _attribute_step(**declared) -> NodeType:
    """A step that states attributes of a FILE: what the three share."""
    return NodeType(group="detect", input_type=FILE,
                    outputs=("out", "unmatched"), completion=C_GENERIC,
                    writes_attributes=True, writes=_derived(W_ATTRIBUTES),
                    **declared)


_register(_attribute_step(
    # Regexes over the file's name. Named capture groups become attributes
    # (`(?P<mpa_no>\d{4,10})`), or a row names one field and a value template.
    # Rows are tried in order and the first value for a field wins, so
    # "Abschlussbericht before Bericht" is visible list order rather than a
    # comment above a constant.
    kind="attr.regex",
    item_wise=True,     # one file's name in, that file's attributes out
    # The attributes wait for the projection. The PROJECT NAME was declared
    # here too, from 2026-08-23, on the step that reads a title rather than on
    # the one that writes it: `_name_project` is called by `store.attributes`,
    # which is also the only step that knows whether it is the primary pipeline
    # and may touch a name at all.
    params={
        "source": Param("select", "filename", options=("filename", "path")),
        "patterns": Param("patterns", default=()),
        # Subtractions afterwards: a title is what is LEFT once the type word
        # and the date are gone, and that is not something a capture group can
        # express.
        "cleanup": Param("cleanup", default=()),
        "stop_after_match": Param("bool", False),
        **_batching(),
    },
))

_register(_attribute_step(
    # One attribute in, a reference row's columns out — the order register, or
    # any other set the deployment has loaded. The matching modes are where the
    # difficulty of `8909` vs `890900/000` lives.
    kind="attr.lookup",
    item_wise=True,     # one file's value in, that file's attributes out
    params={
        # Kept in step with `executors.attributes` by
        # `test_attributes.test_the_catalogue_offers_what_the_executor_knows`.
        "reference": Param("select", "register", options=("register",)),
        "source_field": Param("string", "mpa_no"),
        "match": Param("select", "longest_prefix",
                       options=("exact", "prefix", "longest_prefix")),
        "normalize": Param("select", "digits",
                           options=("none", "digits", "lower")),
        "min_length": Param("int", 4, minimum=1, maximum=64),
        "mapping": Param("mapping", default=({"from": "order_no",
                                              "to": "order_no"},
                                             {"from": "project",
                                              "to": "project"})),
        **_batching(),
    },
))

_register(_attribute_step(
    # Values out of values: the year of a test date, a spelling normalised, a
    # blank filled. It reads what the steps ABOVE it resolve to and states its
    # own set, so it wins by topology like every other attribute step — which
    # is also what makes it the place to say "prefer the other one for this
    # field": a `copy` here is a rule with a name, a position on the canvas
    # and a fingerprint, where a table of per-field exceptions on the
    # projection would be a second precedence to keep in step with the first.
    #
    # It exists because `from` used to be a cell on the field declaration,
    # computed inside the model executor: only the step that spent a model
    # ever derived a year, and a filename rule that read a perfectly good date
    # derived nothing.
    kind="attr.derive",
    params={
        # One rule per row, applied in order, each writing one field. Later
        # rows see what earlier ones wrote, so a value can be copied and then
        # cleaned. See `executors.attributes.derive`.
        #
        # Not called `rules`, which is a router's table: a list-shaped
        # parameter's column headings hang off its NAME, and `op` means
        # "comparison" on a router and "operation" here.
        "derivations": Param("derivations", default=()),
        **_batching(),
    },
))

_register(NodeType(
    # Which step's attributes are the LIVE ones. Two shapes, and the node says
    # both: a `file_field_values` row per field — what every filter and every
    # facet reads, per data state — and the five columns on `files` the
    # document list sorts and displays out of, which only the primary pipeline
    # writes. Exactly one per pipeline, for the same reason `store.item` is: a
    # column holds one value, so only one step can own it.
    #
    # The rows are the point of this step since 2026-08-26 and went
    # undeclared: the card said "columns", so a graph whose research is
    # filtered by exactly these rows read as though it published nothing.
    kind="store.attributes", group="projection", input_type=FILE,
    outputs=("out",), completion=C_PROJECTION, singleton=True,
    # And the project name, which no projection publishes and this step writes
    # outright: a project still called exactly what its primary file is called
    # takes the title the attributes turned out to carry.
    writes=(Write(W_ATTRIBUTES, T_PROJECTION),
            Write(W_FILE_COLUMNS, T_PROJECTION),
            Write(W_PROJECT_NAME, T_LIVE)),
    declares_fields=True,
    params={
        # What this corpus can KNOW about a file: the id, the semantic type,
        # the name per locale, the spellings a query accepts, the vocabulary
        # that labels the values, whether it is a facet and whether it shows
        # on a hit row.
        #
        # Here because this is the step that already decides which of the
        # competing values is LIVE, and those are one question: what a fact is
        # called and which of the things said about it is believed belong to
        # one node. It sat on every extracting step until 2026-08-31, so a
        # second way of extracting one fact meant repeating its whole
        # declaration.
        #
        # In the fingerprint, unlike on the steps it came from. A declaration
        # decides what this step WRITES — which fields get a row at all, and
        # the number beside the text (`fields.numeric`) — so an edit has to
        # re-project. It cannot be left out and caught by the pending set
        # instead: that compares projected values against live values and
        # never looks at `num`, so changing a field from `string` to `int`
        # would put no file in the queue and the number column would stay
        # empty for ever. Re-projecting is a pass over `files` that spends no
        # model.
        "fields": Param("fields", default=()),
        **_batching(),
    },
))

# Model nodes ------------------------------------------------------------------

_register(NodeType(
    kind="vision.structure", group="model", input_type=ANY_DESCRIBED,
    # The page around the picture goes into the prompt as context — that is a
    # reading of the PARENT, and it arrives here on its own port.
    inputs=(P_IN, P_TEXT),
    outputs=("out", "error"), completion=C_STATEMENT,
    model_param="model",
    params={
        # The name the paddleocr-vl-server vLLM service actually serves
        # (--served-model-name); reachable via MPA_OPENAI_COMPAT_MODELS.
        "model": Param("vision_model", "paddleocr-vl"),
        # PaddleOCR-VL is a task model: it only knows its four trained task
        # prompts ("OCR:", "Table Recognition:", "Formula Recognition:",
        # "Chart Recognition:") — free-form instructions make the 0.9B model
        # echo the prompt or loop. One prompt per crop kind, so tables keep
        # their cell structure and everything else gets a plain text read.
        "prompt_table": Param("prompt", "Table Recognition:",
                              placeholders=("caption", "kind_label"),
                              required=False),
        "prompt_figure": Param("prompt", "OCR:",
                               placeholders=("caption", "kind_label"),
                               required=False),
        **_llm(12288, 800),
        **_batching(),
    },
    # Raw structure, never a candidate for the item's text: `W_STATEMENT`
    # rather than `W_TEXT` is the whole of that distinction.
    writes=_derived(W_STATEMENT),
))

_register(NodeType(
    kind="vision.describe", group="model", input_type=ANY_DESCRIBED,
    # Same context, same port: the sentences around a figure are what keep a
    # description from being a confident guess about a picture.
    inputs=(P_IN, P_TEXT),
    outputs=("out", "error"), completion=C_STATEMENT,
    model_param="model",
    params={
        "model": Param("vision_model", "qwen3.6:35b-a3b"),
        "prompt": _prompt("describe", ("kind_label", "kind_examples", "context",
                                         "structure")),
        "context_chars": Param("int", 2400, minimum=0, maximum=20000),
        **_llm(12288, 600),
        **_batching(),
    },
    writes=_derived(W_TEXT),
))

_register(NodeType(
    # The DEEP reading of a part (2026-09-28): a vision model sees the whole
    # page beside the page's authoritative text and says what the picture
    # shows that the text cannot — diagrams with their axes and read-off
    # values, tables without a text layer, the findings on a photograph, the
    # references the page names, and what it could not read.
    #
    # It MAKES an item of its own (`content.ANALYSIS`) under the part and
    # never writes a reading OF the part: the text layer or the OCR stays the
    # page's text (decision of 2026-07-22 — a model re-transcribing a page
    # mis-reads numbers, and `1.4301` against `1.4310` is two steels). The
    # analysis is published beside it by a `store.item` of its own type, so a
    # word only the diagram says is found by keyword and by vector, and the
    # hit is reported at the page it hangs under.
    #
    # Over ANY_PART with a `text` port, like `docgraph.link` and for the same
    # reason: the picture comes from whoever owns the part type (`visuals`),
    # the words come from the branch's composed reading, and nothing here
    # opens a format. `W_TEXT` beside `W_ITEMS` says the items it makes carry
    # a reading — theirs, under this step's key — which is how the projection
    # over them finds the text it publishes (`work.statement_steps`).
    #
    # An engine kind and not a PDF-plugin node, deliberately: a plugin's
    # manifest that grows a node moves its digest, a moved digest needs a
    # version bump, and the version is in the fingerprint of every step that
    # plugin contributes — thirteen thousand pages, transcription included,
    # re-keyed for one new step. A built-in kind costs one line in
    # `test_step_contract.py`.
    kind="vision.analyze", group="model", input_type=ANY_PART,
    inputs=(P_IN, P_TEXT),
    outputs=("out", "error"), completion=C_GENERIC,
    output_type=content.ANALYSIS,
    model_param="model",
    params={
        # The name the vLLM service serves (--served-model-name), reachable
        # through MPA_OPENAI_COMPAT_MODELS — the strongest document VLM that
        # fits one A100 (research of 2026-09-28).
        "model": Param("vision_model", "qwen3.8-27b-fp8"),
        "prompt": _prompt("analyze", ("context",)),
        # How much of the part's own text goes in as grounding. Generous: a
        # report page is 2–4k characters, and the whole of it is what keeps
        # the model from re-reading a number the text already carries.
        "context_chars": Param("int", 6000, minimum=0, maximum=40000),
        # The resolution the part is drawn at — read for its layout when it
        # has letters of its own, read for its letters when it is a scan.
        # Which it is comes from the host's measurement of the subdivision
        # (`files.native_chars` over `files.parts`, `executors.analyze.dpi_for`).
        "dpi": Param("int", 150, minimum=72, maximum=300),
        "dpi_scan": Param("int", 200, minimum=72, maximum=300),
        "scan_chars": Param("int", 50, minimum=0, maximum=10000),
        **_llm(32768, 1500),
        **_batching(),
    },
    writes=(Write(W_ITEMS, T_DERIVED), Write(W_TEXT, T_DERIVED)),
))

_register(NodeType(
    kind="llm.extract", group="model", input_type=FILE,
    # A FILE step that reads the words of its PARTS: the excerpts it puts in
    # the prompt are the parts' text under one step's key. Which step is what
    # the `text` port says — and saying it was the whole reason this port
    # exists on more than the projection. Without an edge on it the step falls
    # back to what the branch published, which is what a graph drawn before
    # the port does.
    inputs=(P_IN, P_TEXT),
    # What a model read out of a report, said the way every other derived fact
    # about a file is said: `file_attributes` keyed by this step,
    # `store.attributes` deciding whose word is live. `writes_attributes` is
    # what puts this step into `work.attribute_steps`, so a filename regex and
    # a model that read the report compete by TOPOLOGY — last word wins.
    #
    # It wrote `doc_meta` and `doc_tags` besides, and completed into the
    # first of them, until 2026-08-25. Those were two tables of its own, older
    # than the field registry, that no other step could write and no general
    # reader could look at: a contributed extraction wrote rows nobody read,
    # and five facets could take a value from exactly one node kind. Both are
    # gone, and with them the last completion predicate
    # naming a table that one built-in step filled.
    #
    # The completion is therefore the GENERAL one — the step writes a
    # `step_results` row and the derivation asks whether it is there — which
    # is also where the record of one CALL lives now: which parts went in, and
    # the model's unparsed answer. Neither is a fact ABOUT the file, so
    # neither is a field.
    #
    # Neither the flag nor the completion is in the fingerprint
    # (`graph.step_key` hashes kind, params and predecessors), so this re-keys
    # nothing.
    writes=(Write(W_ATTRIBUTES, T_DERIVED),),
    writes_attributes=True,
    outputs=("out", "error"), completion=C_GENERIC,
    model_param="model",
    params={
        "model": Param("model", "qwen3.8-unsloth:27b-q8_0"),
        # `{material_groups}` and `{processes}` stood here, one slot per
        # closed vocabulary the MPA happened to have. They are `{fields}` now:
        # a field that names a vocabulary renders its own abbreviations into
        # its own line, so a ninth closed list is a row and not a placeholder.
        # `{type_hint}` was here too and rendered `doc_type` with what that
        # column means in this archive written into the sentence. `{known}` is
        # what an earlier step already put on the file's row, under the names
        # its declaration gives those fields.
        "prompt": _prompt("meta", ("filename", "known", "fields",
                                   "excerpts")),
        "max_page_chars": Param("int", 4000, minimum=200, maximum=100000),
        "max_total_chars": Param("int", 14000, minimum=500, maximum=400000),
        "fulltext_page_limit": Param("int", 8, minimum=1, maximum=200),
        # The facts this extraction asks for, and the whole of what it asks:
        # `{fields}` in the prompt is rendered from these rows, the model
        # answers under these ids, and the answer is validated against the
        # vocabulary each of them names. It was a German JSON schema written
        # out in `prompts.META_PROMPT`, a mapping of German keys onto ten field
        # ids in `metadata.save_meta`, and ten registrations in
        # `mpa_corpus.fields` — three places that had to agree and no way for a
        # deployment to change any of them.
        #
        # In the fingerprint, deliberately: this IS the prompt. Which is also
        # why it is an ASK and not a declaration (2026-08-31) — what a fact is
        # called and whether it is a facet cannot re-key an extraction, and
        # what a model is told cannot be read off a node one edge downstream.
        # See `fields.Ask`.
        "ask": Param("ask", default=()),
        # The closed list shows each value's other spellings, the other
        # members of its search ring in the pipeline's group
        # (`mpa_corpus.vocabulary`, from the rings since 2026-12-04), so the
        # model answers with the canonical value where a report writes
        # another spelling (2026-11-30). Turning it on changes the prompt and
        # therefore the step key — but only where it is on: off, it stays out
        # of the fingerprint, so no pipeline recomputes because it exists.
        # The ring members are read at run time and are not keyed: editing a
        # ring recomputes no extraction.
        "show_aliases": Param("bool", False, keyed_when_set=True),
        # Answers a JSON object keyed by the declared field ids.
        **_llm(16384, 2000, structured=True),
        **_batching(),
    },
))

_register(NodeType(
    kind="llm.classify", group="model", input_type=ANY_DESCRIBED,
    inputs=(P_IN, P_TEXT),
    outputs=("other", "error"), completion=C_GENERIC,
    model_param="model", dynamic_outputs="outcomes",
    params={
        "model": Param("model", "qwen3.6:35b-a3b"),
        # [{id, description}] — each becomes an output port, and {outcomes} in
        # the prompt renders from it. An unparseable answer leaves through
        # `other`, so nothing is silently dropped.
        "outcomes": Param("outcomes", default=()),
        "prompt": Param("prompt", "", placeholders=("outcomes", "context",
                                                    "description", "kind_label")),
        # Answers one outcome id, and `other` catches anything else.
        **_llm(12288, 400, structured=True),
        **_batching(),
    },
))

_register(NodeType(
    kind="llm.review", group="model", input_type=ANY_DESCRIBED,
    # A review reads the reading it is reviewing, and the page it sits on.
    inputs=(P_IN, P_TEXT),
    outputs=("out", "error"), completion=C_STATEMENT,
    model_param="model",
    params={
        "model": Param("model", "qwen3.8-unsloth:27b-q8_0"),
        # Sees the crop AND the previous result: produces a corrected version.
        "prompt": Param("prompt", "", placeholders=("previous", "context",
                                                    "kind_label")),
        **_llm(12288, 800),
        **_batching(),
    },
    writes=_derived(W_TEXT),
))

_register(NodeType(
    kind="llm.crosscheck", group="model", input_type=ANY_DESCRIBED,
    inputs=(P_IN, P_TEXT),
    # Its own description is PROBE MATERIAL and is deliberately never
    # projected: the point of the check is that this model did not see the
    # existing text, and publishing its answer would make it a second opinion
    # of record. Declared anyway, so "written and never read" is visible where
    # it is intended rather than looking like the accident it resembles.
    writes=_derived(W_STATEMENT),
    outputs=("consistent", "conflict", "error"), completion=C_STATEMENT,
    model_param="model",
    params={
        # The name the phi4-vision-server vLLM service actually serves
        # (--served-model-name); reachable via MPA_OPENAI_COMPAT_MODELS.
        "model": Param("vision_model", "phi4-reasoning-vision"),
        # Deliberately does NOT see the previous description while looking at
        # the crop — an independent statement, compared afterwards. Showing it
        # first would turn the check into agreement.
        "prompt": Param("prompt", "", placeholders=("context", "kind_label")),
        "compare_prompt": Param("prompt", "", placeholders=("a", "b"),
                                required=False),
        **_llm(12288, 800),
        **_batching(),
    },
))

# Semantic document graph -------------------------------------------------------

_register(NodeType(
    # A VL model sees the part's image + the block inventory and CONNECTS the
    # existing blocks (headings, caption_of, refers_to, interprets, units,
    # page-break continuation). It writes no text of its own — ids and labels
    # only, validated against the block list.
    #
    # It read the source until 2026-08-25, to draw the page it shows the model.
    # It does not need to: a part type says whether the host can get a picture
    # of one and who draws it (`ContentType.visual`), which is the same door
    # `vision.describe` has used for a crop since the crops became a plugin's.
    # So this step is format-agnostic and stays here while the block PRODUCERS
    # are a plugin's — and its answer is a statement about the part, which is
    # what `page_semantics` always was.
    kind="docgraph.link", group="model", input_type=ANY_PART,
    outputs=("out", "error"), completion=C_STATEMENT,
    model_param="model",
    params={
        "model": Param("vision_model", "qwen3.8-unsloth:27b-q8_0"),
        "prompt": _prompt("link", ("blocks",)),
        "excerpt_chars": Param("int", 240, minimum=40, maximum=2000),
        # No `dpi`. It had one while it rendered the page itself; the picture
        # of a part now comes from whoever owns the type, and at what
        # resolution is that owner's business — the same answer `vision.describe`
        # has lived with since the crops became a plugin's.
        # Answers ids and labels validated against the block list — a
        # form, and one whose ids must survive being decoded.
        **_llm(16384, 2500, structured=True),
        **_batching(),
    },
    writes=_derived(W_SEMANTICS),
))

_register(NodeType(
    # Deterministic fold of the per-page semantics into the document: section
    # tree, evidence units (also across page breaks), table rows where the grid
    # is trustworthy, equations where blocks carry them. Local, no model.
    kind="docgraph.assemble", group="detect", input_type=FILE,
    # It MAKES evidence units, and since 2026-08-25 it says so: they are items
    # of a type (`mpa/evidence`), and the declaration is what lets the graph
    # find the maker of a set of vectors without a node name being written down
    # anywhere. Reading a file and making something inside it is exactly what
    # `work.item_source_node` looks for.
    output_type=content.EVIDENCE,
    outputs=("out",), completion=C_DOC_GRAPH,
    params={
        "max_unit_chars": Param("int", 2000, minimum=200, maximum=20000),
        "min_unit_chars": Param("int", 80, minimum=0, maximum=2000),
        "table_rows": Param("bool", True),
        "max_rows_per_table": Param("int", 40, minimum=1, maximum=400),
        "section_units": Param("bool", True),
        "section_excerpt_chars": Param("int", 700, minimum=100, maximum=8000),
        "max_context_chars": Param("int", 600, minimum=0, maximum=4000),
        **_batching(),
    },
    # The evidence units are ITEMS, made through the same door a plugin's are
    # (`items.make`), so the catalogue says so with the same word. Derived, and
    # that is the whole of `mpa/evidence`: not indexed, not citable, reachable
    # only through its own dense channel and folded back onto its part.
    writes=_derived(W_GRAPH, W_ITEMS),
))

# Flow and sinks ---------------------------------------------------------------

_register(NodeType(
    kind="merge", group="flow", input_type=ANY_DESCRIBED,
    inputs=("in",), outputs=("out",), completion=C_NONE,
))

_register(NodeType(
    # The step decides EVERY item it is given, at once and by itself, and
    # leaves the decision open to a person. It parked them instead until
    # 2026-08-28 — the worker never touched it, so nothing downstream of a
    # review ran until somebody clicked, and the analysis a reviewer needs in
    # order to judge was exactly the analysis the queue was holding up.
    #
    # What the step decides by itself is `default_decision`, and it writes NO
    # statement for it: the item keeps the best reading it already has, and
    # the projection below carries on choosing as if this step had nothing to
    # say. A person's decision is the first thing it says.
    kind="human.review", group="flow", input_type=ANY_DESCRIBED,
    outputs=("accepted", "corrected", "rejected"), completion=C_GENERIC,
    revisable=True,
    # A decision stores the endorsed text as this step's own statement, so
    # it is a candidate like any other and beats what it endorsed by being
    # nearer. Declared and not assumed: it was a name in a hard-coded list
    # (`work._STATEMENT_KINDS`) that no plugin could join.
    writes=_derived(W_TEXT),
    params={
        # What the machine says while nobody has looked. `corrected` is not
        # among the options: it means "a person wrote a better text", and
        # there is nobody here to write one.
        "default_decision": Param("select", "accepted",
                                  options=("accepted", "rejected")),
        "priority": Param("float", 1.0, affects_output=False),
    },
))

_register(NodeType(
    # The same step over a FILE: what is known ABOUT it, confirmed or
    # corrected by a person.
    #
    # A separate kind rather than a widening of `human.review`, and the three
    # differences are the reason: a different subject (a file, not a picture),
    # a different statement (`file_attributes`, not a candidate text) and a
    # different surface (a table of facts with their competing values, not one
    # text beside a crop). Everything else is shared and stays shared — the
    # provisional answer, the `auto` marker that IS the queue, the
    # recomputation of whatever hung off the old decision.
    #
    # What it decides by itself writes NO attributes, for the same reason its
    # sibling writes no statement: silence lets the projection choose exactly
    # as it would without this step, which is what "nobody has looked yet"
    # means. A correction is the first thing it says.
    kind="human.attributes", group="flow", input_type=FILE,
    outputs=("accepted", "corrected", "rejected"), completion=C_GENERIC,
    revisable=True, writes_attributes=True,
    writes=_derived(W_ATTRIBUTES),
    params={
        # `corrected` is not among the options: it means "a person wrote
        # better values", and there is nobody here to write them.
        "default_decision": Param("select", "accepted",
                                  options=("accepted", "rejected")),
        "priority": Param("float", 1.0, affects_output=False),
    },
))

# `embed.items` stood here. It is the vector half of `store.item` since
# 2026-08-28: the same items, the same text, the same precedence — and a
# key of its own, so nothing related a vector to the text it was made
# from. See that kind.

_register(NodeType(
    # Text embedding of the evidence units — the primary fine-grained dense
    # channel (the page vector stays the recall backstop). Works per DOCUMENT:
    # all units of a report in one slice, marker row when they are all stored.
    kind="embed.evidence", group="embed", input_type=FILE,
    outputs=("out", "error"), completion=C_DOC_EVIDENCE,
    model_param="model",
    params={
        "model": Param("embed_model", "nemotron-3-embed:8b"),
        "num_ctx": Param("int", 8192, minimum=512, maximum=131072),
        "max_chars": Param("int", 3000, minimum=100, maximum=100000),
        "include_context": Param("bool", True),
        "batch": Param("int", 16, affects_output=False, minimum=1, maximum=256),
        **_batching(),
    },
    writes=_vectors(W_VECTORS),
))

_register(NodeType(
    # Visual embedding of the figure/table crops — finds a diagram by what it
    # SHOWS, not only by what its description says.
    kind="embed.visual", group="embed", input_type=ANY_VISUAL,
    outputs=("out", "error"), completion=C_VISUAL_VECTORS,
    model_param="model",
    params={
        "model": Param("embed_model", "qwen3-vl-embedding-8b"),
        **_batching(),
    },
    writes=_vectors(W_VISUAL_VECTORS),
))


# --- Helpers -----------------------------------------------------------------

def get(kind: str) -> NodeType:
    try:
        return NODE_TYPES[kind]
    except KeyError:
        raise KeyError(f"unknown node kind: {kind!r}") from None


#: The facets — input types that are a QUESTION about a type rather than a
#: type. Each maps to the registry function that answers it as of now.
FACETS = {ANY_VISUAL: "visual_types", ANY_DESCRIBED: "described_types",
          ANY_PART: "part_types", ANY_ITEM: "item_types"}


def lands_on(nt: "NodeType", port: str | None) -> bool:
    """May an edge land here naming this port?

    A declared port, obviously. And `in` at a kind that has exactly one port
    under another name — `store.item` reads `text` and `text.compose` reads
    `text`, and an edge drawn onto the default name lands there too. A
    single-port kind has nothing to be ambiguous ABOUT: there is one place an
    edge can land, so naming it wrongly is a spelling and not a statement.

    A kind with SEVERAL ports gets no such licence: there `in` means the
    subject and `text` means the reading, and an edge landing on neither is
    the ambiguity the ports were introduced to end.
    """
    name = port or P_IN
    if not nt.inputs or name in nt.inputs:
        return True
    return len(nt.inputs) == 1 and name == P_IN


def required_inputs(nt: "NodeType") -> tuple[str, ...]:
    """The in-ports a step cannot work without.

    Every port but `text`: a step with no reading wired reads the nearest one
    upstream, which is both the old behaviour and a legitimate drawing — the
    port says WHICH reading where a graph offers more than one, it does not
    make everybody say it. A pairing step is the exception, because pairing
    needs both halves by definition.
    """
    if nt.kind == "read.pair":
        return tuple(nt.inputs)
    return tuple(p for p in nt.inputs if p not in _OPTIONAL_IN)


def writes_text(nt: "NodeType") -> bool:
    """Whether this kind offers a CANDIDATE TEXT for the item it works on.

    The one membership test behind `work.statement_steps`, and therefore behind
    which text gets published and which gets embedded. A page's reading, a
    crop's description, a review's correction and a person's decision are all
    candidates; `vision.structure`'s raw structure and `llm.crosscheck`'s
    independent probe are not, and say so by declaring `W_STATEMENT` instead.

    Asked of the declaration and not of a name. It was TWO tests before the
    readings and the statements became one table: this one, and a tuple of
    three kind names (`work._STATEMENT_KINDS`) for the picture side. A
    contributed describing step could not be in a tuple of built-in names, so
    a plugin could describe an item all day and no projection would consider
    it — the same failure `completion == C_PAGE_TEXT` used to cause on the
    text side, one subsystem over.

    A CANDIDATE and not the published text, which is why the `tier` matters:
    `store.item` writes `W_TEXT` too, as `T_PROJECTION`, because publishing one
    is what it does. Counting it as a producer would make every step downstream
    of the projection wait on the projection's own key instead of on the text
    it chose."""
    return any(w.what == W_TEXT and w.tier == T_DERIVED for w in nt.writes)


def writes_of(kind: str, params: dict | None = None) -> tuple[Write, ...]:
    """What ONE NODE leaves behind — its kind's writes, minus what its
    parameters have switched off.

    `NodeType.writes` is what a kind CAN write and is what the palette shows;
    this is what an instance on a canvas will actually write. The two are the
    same for every kind but one, and that one is `store.item`: with its vector
    half off it publishes text and makes no vector, and a card that promised
    one would be describing a step that never runs.

    Read by the canvas, by the run view and by `graph.warnings` — the last
    matters most: "this step's output reaches no reader" must not fire on a
    write the operator has switched off.
    """
    try:
        nt = get(kind)
    except KeyError:
        return ()
    gate = nt.model_gate
    if not gate:
        return nt.writes
    effective = effective_params(kind, params or {})
    if effective.get(gate):
        return nt.writes
    # The gate guards the MODEL, so what falls away with it is what the model
    # makes. Nothing else on the node depends on it.
    return tuple(w for w in nt.writes
                 if w.what not in (W_VECTORS, W_VISUAL_VECTORS))


def spends_model(kind: str, params: dict | None = None) -> str | None:
    """The model this node will actually spend, None for a node that spends
    none.

    Both readers of `model_param` are about cost — which model to keep warm,
    and whether the brake that hands the GPU to the chat holds this step — so
    both have to ask about the NODE and not about the kind. A `store.item`
    with its vector half off spends nothing, and a brake that stopped it would
    stop the corpus publishing for no saving at all.
    """
    try:
        nt = get(kind)
    except KeyError:
        return None
    if not nt.model_param:
        return None
    effective = effective_params(kind, params or {})
    if nt.model_gate and not effective.get(nt.model_gate):
        return None
    model = effective.get(nt.model_param)
    if model:
        # What it will SPEND — a tag's model (`mpa_corpus.model_tags`), which
        # is what the warm check and the brake are about.
        from mpa_corpus import model_tags
        model = model_tags.resolve(model)
    return str(model) if model else None


def writes_blocks(nt: "NodeType") -> bool:
    """Whether this kind produces the LAYOUT of a part — blocks with
    coordinates.

    Asked of the declaration, like every other "what does this step leave
    behind". It used to be `kind.startswith("layout.")`, which is a family of
    names and not a fact: a contributed step that reads a page's geometry would
    have written blocks the run view could not show, and a built-in renamed out
    of that prefix would have stopped showing them."""
    return any(w.what == W_BLOCKS for w in nt.writes)


def writes_semantics(nt: "NodeType") -> bool:
    """Whether this kind says how the blocks of a part RELATE — the semantic
    layer above the layout.

    It was `completion == C_PAGE_SEMANTICS`, one of the twelve narrow
    completion predicates, and it named a table. What such a step says is a
    statement about the part like any other, so the completion is the general
    one and the declaration is what is left to ask."""
    return any(w.what == W_SEMANTICS for w in nt.writes)


def writes_rendition(nt: "NodeType") -> bool:
    """Whether this kind declared that it produces a whole-file form.

    Checked before one is written, and refused rather than accepted quietly: a
    step that publishes has to SAY so (`writes`), or the canvas cannot show it,
    `graph.warnings` cannot reason about it, and the one place a person could
    have seen where bytes come from is the one place that does not mention
    them."""
    return any(w.what == W_RENDITION for w in nt.writes)


def is_polymorphic(kind: str) -> bool:
    """Whether this kind takes its item type from the graph rather than from
    its declaration. True for a kind that declared a FACET and for nothing else
    — the check is on the declared value, so a plugin's kind becomes
    polymorphic by declaring one and by no other means."""
    return get(kind).input_type in FACETS


def facet_of(kind: str) -> str:
    """The facet a kind declared, empty for a concrete one."""
    declared = get(kind).input_type
    return declared if declared in FACETS else ""


def accepted_types(kind: str) -> list[str]:
    """Which content types a node of this kind may be fed, for the editor.

    A concrete kind accepts its one declared type; a polymorphic one accepts
    every registered type that answers its facet — which is a list that GROWS
    when a plugin is enabled, and is exactly why the palette reads it instead of
    holding its own copy."""
    nt = get(kind)
    answer = FACETS.get(nt.input_type)
    if answer:
        return getattr(content, answer)()
    return [nt.input_type]


def resolve_default(param: Param) -> Any:
    """The default of a parameter, resolving the lazy prompt marker."""
    default = param.default
    if isinstance(default, tuple) and len(default) == 2 \
            and default[0] == "__prompt__":
        return _default_prompts()[default[1]]
    return default


def effective_params(kind: str, params: dict) -> dict:
    """Params filled with the defaults of the type — what the node actually runs
    with. Unknown keys are dropped (a renamed parameter must not linger and keep
    changing a fingerprint)."""
    nt = get(kind)
    return {name: params[name] if name in params else resolve_default(spec)
            for name, spec in nt.params.items()}


def fingerprint_params(kind: str, params: dict) -> dict:
    """Only the output-affecting parameters, defaults resolved — the input to
    the step fingerprint."""
    nt = get(kind)
    eff = effective_params(kind, params)
    return {k: v for k, v in eff.items() if nt.params[k].affects_output
            and not (nt.params[k].keyed_when_set
                     and v == resolve_default(nt.params[k]))}


def outputs_of(kind: str, params: dict) -> list[str]:
    """Ports of a node, including the ones a user declared (classifier outcomes,
    router rules). The declared ports come FIRST so the canvas shows them in the
    order they were written, with the fallbacks last."""
    nt = get(kind)
    if not nt.dynamic_outputs:
        return list(nt.outputs)
    declared = []
    for item in (params.get(nt.dynamic_outputs) or []):
        ident = (item.get("id") if isinstance(item, dict) else str(item)) or ""
        ident = ident.strip()
        if ident and ident not in declared:
            declared.append(ident)
    return declared + [p for p in nt.outputs if p not in declared]


def schema_json() -> list[dict]:
    """The registry as JSON for the editor. Prompt defaults are resolved here,
    so the inspector can show the real text a new node starts with."""
    from mpa_corpus import plugins
    # What each plugin CALLS itself, per locale. The palette puts a plugin's
    # steps in a block of their own, and a block headed `image` would name the
    # namespace of the kinds rather than the thing the operator installed. An
    # id nothing answers for stays the id.
    plugin_names = {m.origin: dict(m.name) for m in plugins.enabled().values()}
    out = []
    for nt in NODE_TYPES.values():
        out.append({
            "kind": nt.kind,
            "group": nt.group,
            "input_type": nt.input_type,
            "output_type": nt.output_type or nt.input_type,
            # `input_type` is `ANY_VISUAL` for the visual family, which is a
            # question and not a type. `accepts` is the answer as of now, so
            # the inspector can name what a node may be wired to without
            # learning what a facet is — and a plugin's type appears in it the
            # moment the plugin is enabled.
            "accepts": accepted_types(nt.kind),
            "plugin": nt.plugin,
            "plugin_name": plugin_names.get(nt.plugin, {}),
            "inputs": list(nt.inputs),
            "outputs": list(nt.outputs),
            "dynamic_outputs": nt.dynamic_outputs,
            "singleton": nt.singleton,
            "reads_source": nt.reads_source,
            # A step whose answer a person may revise. The run view marks
            # its queue as waiting-for-somebody rather than as work in
            # progress, and it reads the property rather than the kind's name
            # — the same reason the scheduler stopped spelling out
            # `human.review`.
            "revisable": nt.revisable,
            "writes_attributes": nt.writes_attributes,
            "declares_fields": nt.declares_fields,
            # What the step leaves behind and who reads it. The editor marks a
            # node from this instead of from its palette section — `detect` and
            # `model` both contain steps that publish, and the section cannot
            # say so.
            "writes": [{"what": w.what, "tier": w.tier} for w in nt.writes],
            "model_param": nt.model_param,
            # The boolean parameter that has to be true for the model to be
            # spent. The inspector greys the model picker from it, and the
            # card drops the vector badge — one declaration, so the two cannot
            # disagree about what a node with its vector half off does.
            "model_gate": nt.model_gate,
            # What a CONTRIBUTED kind is called, from its manifest. Empty for a
            # built-in, whose name is in the editor's own catalogue.
            "name": dict(nt.name),
            "description": dict(nt.description),
            "params": {
                name: {
                    "type": p.type,
                    "default": resolve_default(p),
                    "affects_output": p.affects_output,
                    "options": list(p.options),
                    "minimum": p.minimum,
                    "maximum": p.maximum,
                    # `{holdings}` is every prompt's (`mpa_corpus.holdings`).
                    "placeholders": list(p.placeholders)
                    + (["holdings"] if p.type == "prompt" else []),
                    "required": p.required,
                    "columns": list(p.columns),
                    # What a column of that table HOLDS, where it is not free
                    # text — so a boolean is a checkbox and a closed set is a
                    # dropdown, in a table the editor renders without knowing
                    # what its rows mean.
                    "cells": {column: {"type": cell.type,
                                       "options": list(cell.options)}
                              for column, cell in p.cells.items()},
                    # Which fold of the form it belongs in, empty for one that
                    # stands on its own.
                    "section": p.section,
                }
                for name, p in nt.params.items()
            },
        })
    return out
