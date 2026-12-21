"""What a file can be KNOWN to be — the field registry.

A content type says what an item IS (`mpa_corpus.content`); a field says what
can be said about it. Both are declarations rather than code because both have
to be readable by three parties that must not drift apart: the node that writes
a value, the projection that decides which value is live, and the interface
that has to render it with a name and an icon.

    id            the attribute key. What a node writes, what a facet filters
                  on, what a regex names its capture group.
    type          string | text | int | date | enum | multi. What the value
                  MEANS, which is what decides how it is cast, which operators
                  it answers to and what the form shows.
    column        the column on `files` this field projects into, empty
                  for a field that has none. See `mpa_corpus.attributes` for
                  why the columns did not simply go away.
    facet         does it belong in the filter surface.
    vocabulary    the `vocabulary` group(s) whose rows LABEL and ILLUSTRATE
                  this field's values, and which are the closed list an
                  extraction may pick from. See `vocabulary_groups` for the
                  spelling; a field without one has values that are whatever
                  the corpus happens to contain.
    icon          the field's own icon, for the facet header.
    aliases       further spellings the query language accepts.

A declaration says what a fact IS. It deliberately does not say how anybody
arrives at one: the sentence a model is asked with lives on the asking step
(`Ask` below), and a value computed out of another value is a rule on
`attr.derive`. Until 2026-08-31 all three were one `fields` table carried by
every extracting step, which is why one fact could only be extracted one way —
a second extractor had to repeat the whole declaration, and `declared` then
resolved the copies by topology while the VALUES were resolved by a different
rule over the same steps.

**Three sources, and only the first is code.** The registry is not a table any
more, it is a QUESTION with a data state in it:

  * The five **built-ins** below. Every one of them is a COLUMN on `files`,
    and that is the whole reason it is built in: `store.attributes` writes it
    and the document list sorts and displays out of it. A deployment may
    rename one and change what it is called and whether it is a facet; it may
    not remove one, because a column that nothing writes is still a column
    everything reads.
  * A **plugin's** fields, namespaced by its id (`docx/author`) so two plugins
    cannot claim the same fact. Registered when the manifest is believed
    (`plugins.enable`), removed when it is not.
  * A **pipeline's** fields — the `fields` parameter of its PROJECTION
    (`NodeType.declares_fields`, and `store.attributes` is a singleton, so
    there is exactly one per pipeline). This is where an archive's own
    vocabulary of FACTS belongs, for the same reason its vocabulary of VALUES
    has belonged in a node's parameters since stage 8: a deployment that
    indexes something other than MPA reports says so in a form, not in a
    deploy.

    On the projection because that is the step that already decides which of
    the competing values is live. What a fact is CALLED and which of the things
    said about it is believed are one question, and the answer belongs to one
    node.

Until 2026-08-29 the third source did not exist and ten of the MPA's facts —
`customer`, `test_date`, `year`, `test_object`, `summary`, `process`,
`material_group`, `standard`, `material`, `topic` — stood here as built-ins
with no column. They were the archive's vocabulary compiled into the engine,
and every one of them was also spelled out in an extraction prompt, in a JSON
parser and in the search ladder: adding one fact somebody cared about was an
edit in three Python files. They are the seed graph's default parameters now
(`graph._seed_graph`), which is the same set of facts in the one place a
deployment can reach.

So the catalogue is a function of a pipeline (`catalog`), and the answer to
"which fields does this corpus have" changes when the data state does. That is
not a side effect — it is the point: what a dataset knows about a file is what
the steps that made it said they know.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field as _field, replace

#: The field types the interface knows how to render, the projection knows how
#: to cast and the query language knows which operators to allow. Named for the
#: same reason `nodes.PARAM_TYPES` is: an unknown type would fall back to
#: "text" and nobody would be told.
#:
#: `text`, `date` and `int` are the SEMANTIC half — none of them changes where
#: a value is stored (`file_attributes` holds text, always) and each changes
#: what may be asked of it. `text` is long and never a badge; `date` sorts and
#: yields a year; `int` is the only one the query language compares.
FIELD_TYPES = ("string", "text", "int", "date", "enum", "multi")

#: The types whose value sits on a NUMBER LINE — one value, one place, and the
#: distance between two of them means something. They are what
#: `file_field_values.num` holds beside the text, which is what lets a range and
#: a sort read an index instead of casting every row of the corpus
#: (`numeric` below).
COMPARABLE = ("int", "date")

#: The types a listing can be SORTED by. `text` is prose — a report whose
#: summary starts with "Abnahme" is not the first report — and `multi` is a
#: set, which has no first element that means anything. Everything else has one
#: value with one place in an order, which is the whole requirement.
#:
#: Deliberately not a column of the declaration: which shape a field filters in
#: follows its type (`shared._field_clause`) and so does which shape it sorts
#: in. A `sortable` cell beside `facet` would be a second thing to keep in
#: agreement with the first, and there is no field whose type says one and
#: whose reader wants the other.
SORTABLE = ("string", "int", "date", "enum")

#: Which columns of the `fields` parameter carry the name, and in which locale.
#: A list-shaped parameter is a table of short strings (`nodes.LIST_COLUMNS`),
#: so a name per language is a column per language rather than a nested object.
#: A third locale is a row in `js/app/src/i18n/locales` and a column here.
NAME_COLUMNS = {"name_de": "de", "name_en": "en-US"}

#: A field id is what goes into `file_attributes.key`, into a regex capture
#: group and into a query. Bare, lowercase, no slash — the namespace is the
#: host's to prefix (`docx/author`) and a slash is where the query grammar
#: starts a regular expression.
_ID = re.compile(r"[a-z][a-z0-9_]{0,39}")

#: What a hit ROW says about the report it came from, beside its name.
#:
#: Three roles and a silence, because a row asks three questions and every
#: surface that shows a find asks at least two of them: `title` is what the
#: report is CALLED where its file name is not what a person would call it,
#: `line` is a SHORT fact that IDENTIFIES it — a number, a year, a client —
#: and `summary` is a SENTENCE that DESCRIBES it, shown where there is no
#: passage to show because the find IS the report.
#:
#: It was neither: the row carried five facts of the MPA's picked by name in
#: eight SELECTs (`d.mpa_no`, `d.doc_type`, `d.project`, a year, a client) and
#: a snippet that fell back through `test_object`, `summary`, `title_guess`.
#: A different archive got a result list that says nothing about its reports
#: and a citation with four empty slots — in the one place a person decides
#: whether a find is worth opening.
#:
#: Which fields, and in which order, is the DECLARATION's answer; how they are
#: rendered stays the surface's, and the two are not the same question. A
#: browser subline joins the values with a middle dot because it is a line
#: under a name; a text a model reads labels each one, because a model has no
#: column headers.
DISPLAY_ROLES = ("", "title", "line", "summary")

#: What counts as "no" in a boolean column of a list-shaped parameter written
#: as a WORD. The cell used to hold a string only, so `bool("false")` is True
#: and a facet nobody asked for would appear in the filter bar. It holds a real
#: boolean since the form draws a checkbox for it (`nodes.LIST_CELLS`), and
#: both spellings have to keep reading the same: a graph saved before that day
#: says `"yes"`, and `str(True).lower()` is `"true"`, which is in this set.
_FALSE = {"", "0", "false", "no", "nein", "off", "-"}


@dataclass(frozen=True)
class Field:
    id: str
    type: str = "string"
    column: str = ""
    facet: bool = False
    vocabulary: str = ""
    name: dict[str, str] = _field(default_factory=dict)
    icon: str = ""
    #: `plugin_id@version` for a field that came from a manifest, empty for a
    #: built-in one — the same marker a plugin's node kind carries.
    plugin: str = ""
    #: Further spellings the query language accepts, never emitted. The two
    #: locale names are accepted anyway; these are the convenience ones
    #: (`prozess` beside `verfahren`, `normen` beside `norm`).
    aliases: tuple[str, ...] = ()
    #: Whether this fact belongs on a hit row, and as which of the two shapes.
    #: See `DISPLAY_ROLES`. Empty for a field that is filtered on and not shown.
    display: str = ""
    #: The node that declared it, empty for a built-in or a plugin's. Carried
    #: so a conflicting declaration can be reported by name.
    step: str = ""

    @property
    def multi(self) -> bool:
        return self.type == "multi"

    @property
    def enumerated(self) -> bool:
        """Does this field's value come from a closed list."""
        return self.type in ("enum", "multi")


@dataclass(frozen=True)
class Ask:
    """One line of an extraction's question — what `llm.extract` asks FOR.

    Not a declaration and deliberately not the same table. A declaration says
    what a fact is called, whether it is a facet and how it sorts; an ask is
    the prompt, written out, and a prompt belongs to the step that spends the
    model on it.

    Two of its cells look like declaration cells and are copies on purpose:

      * `type` decides the SHAPE of the answer (a list for a `multi`, a scalar
        otherwise), where on the declaration the same word decides sorting and
        the number line.
      * `vocabulary` is the CLOSED LIST the model may answer from, where on the
        declaration the same group labels and illustrates the values.

    They cannot be read off the declaration instead, and the reason is
    `graph.step_key`: it hashes this node's params and its PREDECESSORS, and
    the projection is downstream of every extractor by construction. A prompt
    rendered from a declaration one edge below would change what the model is
    asked and re-key nothing — the silent staleness `test_step_contract.py`
    exists to catch. So they are copied, spelled identically, and
    `graph.validate` reports the disagreement where an operator sees it.

    Duck-typed onto `Field` for `values_of`, `clean_value` and the prompt
    renderer, which all want the same three properties out of either.
    """
    id: str
    type: str = "string"
    vocabulary: str = ""
    #: The one sentence that turns a field id into a question. Empty asks by
    #: id, which is worse than asking badly and better than not asking.
    describe: str = ""

    @property
    def multi(self) -> bool:
        return self.type == "multi"

    @property
    def enumerated(self) -> bool:
        return self.type in ("enum", "multi")

    @property
    def name(self) -> dict[str, str]:
        """An ask carries no name — see the class docstring. Answering with an
        empty mapping is what lets the prompt renderer fall back to the id
        without knowing which of the two shapes it was handed."""
        return {}


#: The built-ins and whatever the enabled plugins contribute. NOT the whole
#: catalogue any more — see `catalog`, which adds the pipeline's own.
FIELDS: dict[str, Field] = {}


def register(f: Field) -> Field:
    """Put a field in the global half of the registry — a built-in or a
    plugin's.

    A plugin's field MUST carry its namespace. That is the host's to prefix
    (`plugins.enable`) and it is the whole of what stops a manifest taking a
    built-in key: if a plugin could declare `doc_type`, which of two answers
    a query got would depend on which registry was asked first. It used to be
    caught downstream, by the query registry dropping a colliding key — which
    left the collision in the catalogue for every other reader to trip over.
    """
    if f.type not in FIELD_TYPES:
        raise ValueError(f"unknown field type: {f.type!r}")
    if f.display not in DISPLAY_ROLES:
        raise ValueError(f"unknown display role: {f.display!r}")
    if f.plugin and "/" not in f.id:
        raise ValueError(
            f"{f.id!r} is declared by {f.plugin} without a namespace — a"
            f" plugin's field is prefixed with its id, so that no manifest can"
            f" claim a built-in fact")
    FIELDS[f.id] = f
    return f


# --- The built-ins ------------------------------------------------------------
# Every one of them has a column, and that is the whole reason it is built in.
# A pipeline may rename one, mark it a facet or give it a vocabulary; it cannot
# take one away, because `store.attributes` writes the column either way and
# the document list reads it.

register(Field("mpa_no", name={"de": "Nummer", "en-US": "Number"},
               column="mpa_no", display="line"))
register(Field("doc_type", type="enum", column="doc_type", facet=True,
               vocabulary="Dokumenttyp", aliases=("doctype", "dokumenttyp"),
               name={"de": "Typ", "en-US": "Type"}, display="line"))
# No `display`, and it is the one of the five where that is a decision rather
# than an omission: the title guess is the file's own name with the number cut
# off it, and a hit row already prints the name. It was the LAST fallback of
# the document-level snippet, under two facts an extraction states — so it only
# ever showed on a report nothing had read yet, where it repeated the line
# above it.
register(Field("title_guess", name={"de": "Titel", "en-US": "Title"},
               column="title_guess"))
register(Field("order_no", name={"de": "Auftrag", "en-US": "Order"},
               column="order_no"))
# `title` and not `line`: in this archive the column holds the order
# register's description of the undertaking, and a row that carries one is
# better CALLED that than by the file it happens to be stored under. A
# deployment that keeps something shorter there says `line` instead.
register(Field("project", name={"de": "Vorhaben", "en-US": "Project"},
               column="project", display="title"))


def get(field_id: str, pipeline: dict | None = None) -> Field | None:
    return catalog(pipeline).get(field_id)


def columns() -> dict[str, str]:
    """field id -> column on `files`, for every field that projects into one.

    The built-ins alone, and deliberately not a question about a pipeline: a
    column exists whether or not a graph mentions it, and `store.attributes`
    splices these names into an UPDATE."""
    return {f.id: f.column for f in FIELDS.values() if f.column}


# --- The pipeline's own declarations ------------------------------------------

def _flag(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() not in _FALSE


def _aliases(value) -> tuple[str, ...]:
    if isinstance(value, (list, tuple)):
        parts = [str(v) for v in value]
    else:
        parts = str(value or "").replace(";", ",").split(",")
    out = []
    for part in parts:
        name = part.strip().lower()
        if name and name not in out:
            out.append(name)
    return tuple(out)


def from_rows(rows, step: str = "") -> list[Field]:
    """A `fields` parameter -> the fields it declares.

    Lenient, like every other list-shaped parameter: a row without an id, or
    with a type nobody knows, is skipped rather than raised on. A rule list is
    written in a form by a person, and a half-filled row must cost a missing
    declaration and not a graph that will not load. What is WRONG rather than
    unfinished is reported by `graph.validate`, where the operator sees it.
    """
    out: list[Field] = []
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        field_id = str(row.get("id") or "").strip().lower()
        if not _ID.fullmatch(field_id):
            continue
        field_type = str(row.get("type") or "string").strip().lower()
        if field_type not in FIELD_TYPES:
            field_type = "string"
        role = str(row.get("display") or "").strip().lower()
        if role not in DISPLAY_ROLES:
            role = ""
        names = {}
        for column, locale in NAME_COLUMNS.items():
            spelling = str(row.get(column) or "").strip()
            if spelling:
                names[locale] = spelling
        out.append(Field(
            id=field_id, type=field_type, facet=_flag(row.get("facet")),
            vocabulary=str(row.get("vocabulary") or "").strip(),
            name=names, aliases=_aliases(row.get("aliases")),
            display=role, step=step))
    return out


def asked(rows) -> list[Ask]:
    """An `ask` parameter -> the questions it puts to a model.

    Lenient the same way `from_rows` is, and for the same reason: a row a
    person half-filled in a form is a draft, not a graph that will not load.
    A row naming no usable field id is skipped; `graph.validate` is where an
    operator is told what is wrong rather than merely unfinished.
    """
    out: list[Ask] = []
    seen: set[str] = set()
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        field_id = str(row.get("field") or "").strip().lower()
        if not _ID.fullmatch(field_id) or field_id in seen:
            continue
        seen.add(field_id)
        field_type = str(row.get("type") or "string").strip().lower()
        if field_type not in FIELD_TYPES:
            field_type = "string"
        out.append(Ask(id=field_id, type=field_type,
                       vocabulary=str(row.get("vocabulary") or "").strip(),
                       describe=str(row.get("describe") or "").strip()))
    return out


def declared(pipeline: dict | None) -> dict[str, Field]:
    """Every field one pipeline declares — the `fields` of its PROJECTION.

    One owner, because `store.attributes` is a singleton: what a fact is
    called cannot come down to which of several cards somebody dragged
    further right. It was every attribute step's own list until 2026-08-31,
    folded by topology with the latest declaration winning — a second silent
    resolution rule beside the one that resolves the VALUES, over the same
    steps, and nothing showed which node had won a name.

    That is also why a second extractor is now free: a regex and a model may
    both state `customer` without either of them repeating what `customer` is.
    """
    if not pipeline or not pipeline.get("nodes"):
        return {}
    from mpa_corpus import nodes as node_types

    out: dict[str, Field] = {}
    for node in pipeline["nodes"]:
        rows = (node.get("params") or {}).get("fields")
        if not rows:
            continue
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            continue
        if not nt.declares_fields:
            continue
        for f in from_rows(rows, node["node_id"]):
            out[f.id] = f
    return out


def catalog(pipeline: dict | None = None) -> dict[str, Field]:
    """The whole registry as of one data state: built-ins, plugins, pipeline.

    A declaration that names a built-in is a RENAMING and not a replacement:
    the column stays, and so does the fact that `store.attributes` writes it.
    What a deployment gets to change is what the thing is called, whether it is
    a facet, and which vocabulary labels it — everything a department needs to
    call a `doc_type` an "Aktenart" and nothing that would leave a column
    unwritten.

    A declaration that collides with a PLUGIN's field cannot happen: a plugin's
    id carries its namespace and a declared one may not contain a slash.
    """
    out = dict(FIELDS)
    for field_id, f in declared(pipeline).items():
        base = out.get(field_id)
        if base is None:
            out[field_id] = f
            continue
        if base.plugin:
            # Not reachable through `_ID`, and guarded anyway: whose fact this
            # is must not depend on which of the two was read first.
            continue
        out[field_id] = replace(
            base, type=f.type or base.type, facet=f.facet,
            display=f.display,
            vocabulary=f.vocabulary or base.vocabulary,
            name=f.name or base.name,
            aliases=f.aliases or base.aliases,
            step=f.step)
    return out


def shown(catalog, role: str) -> list[Field]:
    """The fields a hit row shows in one of the two roles, in order.

    `catalog` is a `catalog(...)` mapping or the `json(...)` list — both reach
    here, because the SQL side holds declarations as dicts and the engine holds
    them as `Field`s, and neither should have to convert to ask.

    The ORDER is the catalogue's: the built-in columns first, then whatever the
    graph declares, in its topology. So it is the order somebody wrote the
    rules in, which is the only order the software has any business having an
    opinion about.
    """
    out = []
    for f in (catalog.values() if isinstance(catalog, dict) else catalog):
        if isinstance(f, dict):
            f = Field(id=f["id"], type=f.get("type") or "string",
                      column=f.get("column") or "",
                      name=dict(f.get("name") or {}),
                      vocabulary=f.get("vocabulary") or "",
                      display=f.get("display") or "")   # noqa: PLW2901
        if f.display == role:
            out.append(f)
    return out


def label(f: Field, lang: str = "de") -> str:
    """What this field is CALLED, in one language — the word a surface puts in
    front of its value. The id where a declaration named no language, which is
    honest and unmistakable rather than a guess at a translation."""
    return f.name.get(lang) or f.name.get("de") or f.name.get("en-US") or f.id


def contributed(pipeline: dict | None = None) -> list[Field]:
    """The fields that do NOT project into a column on `files`.

    Everything a plugin declares is one of these, and so is everything a
    pipeline declares that is not one of the five. They are the reason
    `file_field_values` exists: a column holds the live value of a built-in
    field, and a row in that table holds the live value of one of these. See
    `mpa_corpus.attributes.project`.
    """
    return [f for f in catalog(pipeline).values() if not f.column]


# --- Vocabulary ---------------------------------------------------------------

def vocabulary_groups(spec: str) -> list[tuple[str, str, frozenset[str]]]:
    """A `vocabulary` cell -> the groups it names and how each is narrowed.

    Three spellings, and the two narrowing ones exist because a group in the
    `vocabulary` table is the archive's, not the field's. The MPA's
    "VerfahrenHauptgruppe" mixes joining processes with topics (TEST, SIM,
    MAT), which is why the split between `process` and `topic` used to be a
    frozen set of 23 abbreviations in `db_sqlite.py` and a branch in
    `metadata.save_meta` — a piece of one department's taxonomy, in the schema
    module of the store.

        Werkstoffgruppe                 every row of the group
        VerfahrenHauptgruppe:+WPS,FSW   only these
        VerfahrenHauptgruppe:-WPS,FSW   every row except these

    Several groups are separated by `|`, because a comma already separates
    abbreviations.
    """
    out: list[tuple[str, str, frozenset[str]]] = []
    for part in str(spec or "").split("|"):
        part = part.strip()
        if not part:
            continue
        group, _, tail = part.partition(":")
        group = group.strip()
        if not group:
            continue
        tail = tail.strip()
        mode = ""
        if tail[:1] in ("+", "-"):
            mode, tail = tail[0], tail[1:]
        elif tail:
            mode = "+"
        picked = frozenset(v.strip() for v in tail.split(",") if v.strip())
        out.append((group, mode if picked else "", picked))
    return out


def values(conn, field_id: str, pipeline: dict | None = None) -> list[dict]:
    """The declared values of a field: value, label per locale, icon.

    Read from the `vocabulary` table rather than from code, because this is the
    answer to "where do I configure the icon of a document type": a row, in a
    table, that a deployment owns. A field with no vocabulary group — or a
    group with no rows — has no declared values, and the facet falls back to
    what the corpus contains, which is what it did before there was a registry.

    The icon is sanitised HERE, on the way out. A plugin's icon is cleaned when
    its manifest is believed because a manifest is believed once; a table has
    no such moment, and this is the single route by which a row reaches a page.
    """
    f = catalog(pipeline).get(field_id)
    return values_of(conn, f) if f is not None else []


def values_of(conn, f: Field | Ask | None) -> list[dict]:
    """`values` for a field already in hand — what the extraction asks by, since
    a step reads its OWN row and not the catalogue's merge of it. Takes either
    shape: an `Ask` names the closed list a model may answer from, a `Field`
    names the group that labels the answers, and the lookup is the same."""
    if f is None or not f.vocabulary:
        return []
    from mpa_corpus import svg

    out, seen = [], set()
    for group, mode, picked in vocabulary_groups(f.vocabulary):
        for row in conn.execute(
                "SELECT abbreviation, label, icon FROM vocabulary"
                " WHERE group_name = ? ORDER BY abbreviation", (group,)):
            value = row["abbreviation"]
            if mode == "+" and value not in picked:
                continue
            if mode == "-" and value in picked:
                continue
            if value in seen:
                continue
            seen.add(value)
            icon = ""
            if row["icon"]:
                try:
                    icon = svg.sanitize(row["icon"])
                except svg.IconError:
                    icon = ""
            out.append({"value": value,
                        "label": row["label"] or value,
                        "icon": icon})
    return sorted(out, key=lambda v: v["value"])


def declared_values(conn, entry: dict) -> list[dict]:
    """`values` for a SERIALISED field — one row of `json()` / of a data state.

    The read paths carry the catalogue as plain dicts (it travels in a filter
    dict and in a pinned config), and the vocabulary a field names is part of
    that dict. Rebuilding the declaration to ask it is cheaper and safer than
    handing them a second spelling of the same lookup.
    """
    return values_of(conn, Field(id=str(entry.get("id") or ""),
                                 vocabulary=str(entry.get("vocabulary") or "")))


# --- Casting and serving ------------------------------------------------------

_DATE = re.compile(r"(19|20)\d{2}(-\d{2}(-\d{2})?)?")


def clean(field_id: str, value: str | None,
          pipeline: dict | None = None) -> str | None:
    """A stated value in the shape its TYPE promises, or None.

    The one place a semantic type does work on the way IN. A date that is not
    one is refused rather than stored, because everything downstream — the year
    derived from it, a range in the query language — reads it back as though a
    parser had already looked."""
    return clean_value(catalog(pipeline).get(field_id), value)


def clean_value(f: Field | Ask | None, value: str | None) -> str | None:
    """`clean` for a field already in hand — what a STEP validates its own
    answer with, since it states what it asked for and not what the catalogue
    made of it."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    kind = f.type if f is not None else "string"
    if kind == "int":
        try:
            return str(int(text))
        except (TypeError, ValueError):
            return None
    if kind == "date":
        m = _DATE.match(text)
        return m.group(0) if m else None
    return text


def year_of(source_value: str | None) -> str | None:
    """The year of a date, as the text an `int` field stores.

    `clean_value` has already guaranteed the four digits at the front of a
    `date`, so this is a slice and not a second parser. It was a `from` cell
    on the field declaration, computed inside the model executor — which meant
    only the step that spent a model ever derived a year, and a filename rule
    that read a perfectly good date derived nothing. It is an `attr.derive`
    rule now, so whichever step stated the date, the year follows.
    """
    if source_value is None:
        return None
    m = _DATE.match(str(source_value).strip())
    return m.group(0)[:4] if m else None


def sortable(f: Field | None) -> bool:
    """May a listing be ordered by this field. See `SORTABLE`."""
    return f is not None and f.type in SORTABLE


def comparable(f: Field | None) -> bool:
    """Does this field's value sit on a number line. See `COMPARABLE`."""
    return f is not None and f.type in COMPARABLE


def numeric(f: Field | None, value: str | None) -> float | None:
    """A stated value as a NUMBER, or None for a field that has no number line.

    This is what `file_field_values.num` holds beside the text, and the reason
    it exists is that `CAST(v.value AS INTEGER)` cannot be indexed: a range and
    a sort over a year each cast every row of the corpus, and the expression
    said `year` in seven places because the one comparable field the engine
    knew about was the year. A column says nothing about which field it is.

    Two kinds and one scale each:

      * `int` is itself.
      * `date` is `YYYYMMDD`, zero-filled to the right — `2024` is 20240000 and
        sorts before `2024-06-01`, which is what a partially known date means:
        somewhere in that year, and the earliest thing it could be. Filling to
        the LEFT would put every bare year after every full date of it, and
        filling with the middle of the range would make a sort disagree with a
        prefix filter over the same value.

    Anything unparseable is None rather than a zero: a rule can extract
    nonsense, and the end of a slider is not the place to find that out.
    """
    if not comparable(f) or value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if f.type == "int":
        try:
            return float(int(text))
        except (TypeError, ValueError):
            return None
    m = _DATE.match(text)
    if not m:
        return None
    part = m.group(0).split("-")
    return float(f"{part[0]}{part[1] if len(part) > 1 else '00'}"
                 f"{part[2] if len(part) > 2 else '00'}")


def cast(field_id: str, value: str | None, pipeline: dict | None = None):
    """A stored value in the shape its COLUMN wants. An `int` field that got
    something unparseable projects as NULL rather than as a broken row —
    a rule can extract nonsense, and a facet is not the place to find out."""
    if value is None or value == "":
        return None
    f = catalog(pipeline).get(field_id)
    if f is not None and f.type == "int":
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return None
    return value


def json(pipeline: dict | None = None) -> list[dict]:
    """The registry for the interface — the same service `nodes.schema_json`
    and `content.json` do for theirs."""
    return [{"id": f.id, "type": f.type, "column": f.column, "facet": f.facet,
             "vocabulary": f.vocabulary, "name": dict(f.name), "icon": f.icon,
             "plugin": f.plugin, "aliases": list(f.aliases),
             "display": f.display, "step": f.step}
            for f in catalog(pipeline).values()]


def query_name(field_id: str) -> str:
    """How a field is spelled in the query language.

    A contributed field is namespaced with a slash (`docx/author`) so two
    plugins cannot claim the same fact — and a slash is not a character the
    query grammar's field head accepts, because a bare `/` starts a regular
    expression there. The dot is: `docx.author` keeps the namespace visible
    and needs no second naming scheme that could disagree with the first.
    """
    return field_id.replace("/", ".")
