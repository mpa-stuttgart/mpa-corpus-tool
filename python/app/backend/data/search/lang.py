"""The query language, server side: check an AST and compile it (docs/spec.md §10).

The client parses the query string (`js/app/src/lib/query/`) and sends the
resulting AST; this module is the ONE place that turns it into a database
query. It is a trust boundary, not a convenience layer: every field key, every
operator and every value is validated against the registry here, independently
of whatever the client believed. Values only ever travel as bound parameters —
no user text is concatenated into SQL.

What is compiled exactly, and what is approximated:

  - Filter clauses become SQL, with the full boolean structure of the AST
    (AND / OR / NOT / brackets) and NULL-safe predicates, so a negation is a
    hard gate and reports without the field are treated as "does not match"
    rather than silently dropped.
  - Full-text terms go to the search ladder, which does the corpus-specific
    work (stopwords, spelling variants, synonym and material rings, typos).
    The ladder takes ONE query string and relaxes AND to OR itself, so the
    boolean structure BETWEEN text terms cannot be handed down: positive terms
    are searched together. Whenever that actually loses something, the
    compilation says so in `notes`, and the UI shows it — see `_NOTES`.
  - Negated text terms ARE a hard gate: they are handed to the ladder as
    exclusions and become a NOT in the full-text query.
  - Two kinds of term skip the ladder entirely and become SQL, which is what
    makes them strict: a `titel:` term (a LIKE over filename, title and MPA
    number) and a regular expression (a scan, `_regex_predicate`). A `inhalt:`
    term does go to the ladder, but switches its filename rung off.

The registry mirrors `js/app/src/lib/query/registry.ts`; both are derived from the
same filter bar, and `tests/test_query_lang.py` pins the field list so the two
cannot drift apart unnoticed.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any

from backend.i18n import t

# Caps of docs/spec.md §10 — mirrored in the parser (MAX_CLAUSES / MAX_DEPTH).
MAX_CLAUSES = 50
MAX_DEPTH = 8

# Registry: key -> accepted operators and value type. Same keys, aliases and
# operator sets as registry.ts.
#
# NOTHING IS HAND-WRITTEN HERE ANY MORE (2026-08-29). Two entries stood in a
# `FIELDS` constant — `doc_type` and `year` — with fourteen German aliases
# beside them, and they were the last claim this module made about what an
# archive can know about a file. They were also the reason a deployment's own
# facts stopped at the query language: a field a pipeline declared reached the
# compiler, but the SPELLINGS it answered to (`verfahren`, `kunde`, `jahr`)
# were a table here, so a department's `mandant` could only ever be typed as
# `mandant`.
#
# Both halves are declarations now (`mpa_corpus.fields`): the name per locale
# and the further spellings are columns of the `fields` parameter, and the
# catalogue that folds them together is a function of the DATA STATE
# (`shared.field_catalog`). Which is also why every entry point below takes
# one: what `verfahren:` means depends on which graph produced the answers
# being searched.

#: A field's semantic type -> the query language's. `date` answers as text: it
#: is stored as `YYYY[-MM[-DD]]`, so a prefix match on it is a year and a
#: range over it would need a second parser. `int` is the one comparable kind,
#: exactly as `year` was among the built-ins.
_QUERY_TYPES = {"int": "number", "enum": "enum", "multi": "enum",
                "string": "text", "text": "text", "date": "text"}

#: Operators a field answers to, by query type.
_TYPE_OPS = {"number": {":", ":>", ":>=", ":<", ":<=", ".."}}


def registry(catalog: list[dict] | None = None) -> dict[str, dict]:
    """The fields this query understands, as of one data state.

    `catalog` is what `shared.field_catalog` resolved — the built-ins, the
    enabled plugins' and the pipeline's own. `None` means the fields that exist
    without any graph at all: the five built-in columns and whatever the
    plugins declare. That is the honest answer for a caller with no state, and
    it is deliberately NOT the primary pipeline's — reading a state nobody
    asked for is how a comparison column ends up filtered by another one's
    extraction.

    A column that nobody made a facet is left out: `mpa_no`, `title_guess`,
    `order_no` and `project` are what the document list sorts and displays by
    and what `titel:` searches as text, and offering four more filter keys
    because the columns happen to exist would be inventing surface nobody asked
    for. `doc_type` is in because it is declared a facet.

    Derived on each call rather than built once, because plugins are loaded
    into a running host and a pipeline is edited while one is open — a registry
    frozen at import time would answer for whatever was enabled when the module
    was first touched.
    """
    from mpa_corpus import fields as declarations

    entries = declarations.json() if catalog is None else list(catalog)
    out: dict[str, dict] = {}
    for f in sorted(entries, key=lambda f: f["id"]):
        if f.get("column") and not f.get("facet"):
            continue
        key = declarations.query_name(f["id"])
        kind = _QUERY_TYPES.get(f.get("type") or "string", "text")
        out[key] = {
            "type": kind,
            "multi": kind == "enum",
            "ops": _TYPE_OPS.get(kind, {":"}),
            "nullable": True,
            #: The field id whose projected rows this clause filters on. Its
            #: presence is what makes the predicate generic.
            "attribute": f["id"],
            "names": dict(f.get("name") or {}),
            "aliases": tuple(f.get("aliases") or ()),
            #: The vocabulary its values come from, whose aliases a filter
            #: also accepts (`shared._alias_sql`).
            "vocabulary": str(f.get("vocabulary") or ""),
        }
    return out


def aliases(catalog: list[dict] | None = None) -> dict[str, str]:
    """Every spelling a field answers to -> its key.

    A field's name in each locale and the further spellings its declaration
    lists, all accepted at all times whichever language the interface is in: a
    German colleague's `jahr:2004` has to open in an English session, and a
    user who learned `year:` must not be corrected. That was fourteen rows of a
    module constant; it is the `name_de` / `name_en` / `aliases` columns of the
    declaration.

    A spelling that is already a canonical key, or that a field earlier in the
    (sorted) catalogue claimed, is not taken over — which of two fields
    answered to it would otherwise depend on the order the rows came out of a
    graph.
    """
    keys = registry(catalog)
    out: dict[str, str] = {}
    for key in sorted(keys):
        entry = keys[key]
        spellings = [*entry.get("names", {}).values(), *entry.get("aliases", ())]
        for spelling in spellings:
            name = str(spelling or "").strip().lower()
            if not name or name in keys or name in out:
                continue
            out[name] = key
    return out


def field_spec(key: str, catalog: list[dict] | None = None) -> dict:
    """The registry entry of an already-resolved key."""
    entry = registry(catalog).get(key)
    if entry is None:
        raise QueryError("query.err.unknown_field", name=repr(key))
    return entry


_COMPARISONS = {":>": ">", ":>=": ">=", ":<": "<", ":<=": "<="}

#: The suffix a LIKE needs when `_like_pattern` had to escape a literal
#: wildcard. Spelled once because it is a backslash inside a Python string
#: inside SQL, and getting it wrong is silent.
_LIKE_ESCAPE = " ESCAPE '\\'"

# Text nodes: where a term is looked for, and how it is matched. Both come from
# the client's types.ts; anything else is a refused AST, not a default.
SCOPES = {"content", "title"}
TEXT_MODES = {"analyzed", "phrase", "exact", "wildcard", "fuzzy", "regex"}

def _title_sql() -> str:
    """What a `titel:` term searches: every word that stands on the report's
    row — its name and its columns (`shared.name_text_sql`). Exactly what the
    filename rung of the ladder matches on, so "in the title" means the same in
    both, and named by neither of them."""
    from backend.data.search import shared

    return shared.name_text_sql()

# A regular expression is run row by row without an index behind it. Its length
# is the one thing that can be bounded before the database sees it (the parser
# enforces the same cap, see MAX_REGEX_LEN in parser.ts).
MAX_REGEX_LEN = 200

# Notes the compilation may attach. The codes match the diagnostic codes of the
# client (types.ts); the text lives in the translation catalog under
# `query.note.<code>` and is what the search hints line shows.
_NOTES = frozenset({
    "text_boolean_approximated",
    "case_sensitive_unsupported",
    "single_char_wildcard",
    "fuzzy_expanded",
    "regex_scan",
    "regex_gate",
    "regex_boolean",
    "regex_title",
    "title_scope",
    "exclude_only",
})


class QueryError(ValueError):
    """An AST the server refuses: unknown field, unsupported operator, too big.

    The client validates the same things, so this is the second line — a 400,
    not a diagnostic the user is meant to read in the field.

    The message is carried as a translation key plus its placeholders, not as
    finished text: the compiler runs far below the request and has no language,
    so the boundary that turns the error into a response translates it
    (`message(lang)`). `str(exc)` still yields readable English for logs."""

    def __init__(self, key: str, /, **kw) -> None:
        # `key` is positional-only: several messages carry a `key=` placeholder
        # of their own (the offending field), which would otherwise collide.
        self.key = key
        self.kw = kw
        super().__init__(t(key, "en-US", **kw))

    def message(self, lang: str | None = None) -> str:
        """The error in the requester's language."""
        return t(self.key, lang, **self.kw)


@dataclass
class Compiled:
    """The compiled query: filter SQL, full-text query and what got lost."""

    #: WHERE addendum, already prefixed with " AND " (empty when unfiltered).
    sql: str = ""
    params: list = dc_field(default_factory=list)
    #: Positive full-text terms as ONE query string for the search ladder.
    text: str = ""
    #: Full-text terms that must NOT occur (hard gate).
    exclude: list[str] = dc_field(default_factory=list)
    #: Codes of `_NOTES` — what the compilation could not honour literally.
    notes: list[str] = dc_field(default_factory=list)
    #: A positive `inhalt:` term was given — then a report must not qualify
    #: through its filename alone (the filename rung of the ladder is skipped).
    content_only: bool = False
    #: A `~` term was given — then the ladder may rewrite the query after all
    #: (spelling variants, synonyms, material equivalence, typo correction).
    #: Without it the query language searches the words as written.
    expand: bool = False
    #: Patterns to be scanned over the page text (positive regexes on the
    #: content). They are a GATE in `sql` as well; what they add here is the
    #: other half — where they matched, so the answer can cite pages instead of
    #: listing reports (backend.data.search.scan).
    scan: list[str] = dc_field(default_factory=list)
    #: A scan pattern sits under an OR. Then the finds are not the answer: a
    #: report that satisfies only the OTHER side belongs in the result and has
    #: no page to show, so such a query stays a listing.
    scan_in_or: bool = False

    def hints(self, lang: str | None = None) -> list[str]:
        """The notes as user-facing text (appended to the search hints)."""
        return [t(f"query.note.{code}", lang)
                for code in self.notes if code in _NOTES]


def resolve_key(name: str, catalog: list[dict] | None = None) -> str:
    """Field key, localized name or alias -> registry key. Raises otherwise."""
    key = str(name or "").strip().lower()
    keys = registry(catalog)
    if key not in keys:
        key = aliases(catalog).get(key, key)
    if key not in keys:
        raise QueryError("query.err.unknown_field", name=repr(name))
    return key


def compile_ast(ast: Any, scope: dict | None = None,
                gate_scan: bool = True) -> Compiled:
    """Validate and compile an AST (the `{version, root, diagnostics}` object of
    docs/spec.md §5, or a bare root node). Raises QueryError for anything the
    registry does not cover.

    `scope` is the data state the query is compiled against — which
    projection's rows a field filter reads and which projection's text a regex
    scans (`shared.with_state`). None is the live corpus, which is what every
    query meant before a second pipeline could publish anything. Its `group`
    names whose search rings spell a vocabulary value (`shared.spelled`);
    without one, the search's own group (`rings.group_of`).

    `gate_scan=False` leaves out the SQL gate of a page-text regex — for the
    caller that scans the pattern itself (backend.data.search.scan) and would
    otherwise run it twice: once as an EXISTS per report and once as the scan.
    Everything else about the compilation stays the same, `scan` included."""
    root = ast.get("root") if isinstance(ast, dict) and "root" in ast else ast
    if root is None:
        return Compiled()
    if not isinstance(root, dict):
        raise QueryError("query.err.not_ast")
    version = ast.get("version") if isinstance(ast, dict) else None
    if version is not None and version != 1:
        raise QueryError("query.err.version", version=repr(version))
    _check_size(root)

    out = Compiled()
    sql, params = _filters(root, out, negated=False, gate_scan=gate_scan,
                           scope=scope or {})
    if sql:
        out.sql = " AND " + sql
        out.params = params
    positive: list[str] = []
    _texts(root, out, positive, negated=False)
    out.text = " ".join(positive)
    if out.exclude and not out.text:
        # An exclusion is a GATE on a rung's result — without a positive term
        # there is no rung to gate, and handing the ladder an empty query with
        # a `NOT (...)` on it is a syntax error, not an empty result. So the
        # exclusion becomes SQL and the query turns into a document listing
        # minus the matches: `typ:Bericht -riss` means "Berichte, in denen
        # 'riss' nicht vorkommt", and that is answerable without a ladder.
        sql, params = _exclude_predicate(out.exclude,
                                         (scope or {}).get("text"))
        if sql:
            _note(out, "exclude_only")
            out.sql += " AND " + sql
            out.params += params
        out.exclude = []
    if out.scan:
        # What the scan is worth depends on the rest of the query, so the note
        # is decided here and not where the pattern was compiled: alone it
        # answers with page hits, next to a search word it only narrows, and
        # under an OR it cannot answer at all.
        if out.scan_in_or:
            _note(out, "regex_boolean")
        elif out.text or out.exclude:
            _note(out, "regex_gate")
        else:
            _note(out, "regex_scan")
    return out


# --- structure checks --------------------------------------------------------


def _check_size(node: dict, depth: int = 1) -> int:
    """Clause count and nesting depth against the caps of §10."""
    if depth > MAX_DEPTH:
        raise QueryError("query.err.too_deep", max=MAX_DEPTH)
    kind = node.get("kind")
    if kind in ("filter", "text"):
        return 1
    if kind in ("not", "group"):
        child = node.get("child")
        if not isinstance(child, dict):
            raise QueryError("query.err.node_no_child", kind=kind)
        return _check_size(child, depth + 1)
    if kind in ("and", "or"):
        children = node.get("children")
        if not isinstance(children, list) or not children:
            raise QueryError("query.err.node_no_children", kind=kind)
        total = 0
        for child in children:
            if not isinstance(child, dict):
                raise QueryError("query.err.node_foreign_child", kind=kind)
            total += _check_size(child, depth + 1)
        if total > MAX_CLAUSES:
            raise QueryError("query.err.too_many_clauses", max=MAX_CLAUSES)
        return total
    raise QueryError("query.err.unknown_node", kind=repr(kind))


# --- filter clauses -> SQL ---------------------------------------------------


def _filters(node: dict, out: Compiled, negated: bool,
             gate_scan: bool = True, scope: dict | None = None
             ) -> tuple[str, list]:
    """AST -> (SQL predicate, parameters). Text nodes contribute nothing here;
    a branch that holds only text nodes disappears, which is why an `or` needs
    all of its branches to carry a filter before it becomes SQL."""
    kind = node["kind"]
    if kind == "filter":
        return _predicate(node, scope or {})
    if kind == "text":
        # Most terms go to the search ladder and contribute nothing here. Two
        # do not: a regular expression has no index to run on, and a `titel:`
        # term searches metadata, not page text — both are plain SQL.
        return _text_predicate(node, out, gate_scan, scope or {})
    if kind == "group":
        # The group node exists so the UI can round-trip the user's brackets;
        # in SQL the boolean nodes below already bracket themselves.
        return _filters(node["child"], out, negated, gate_scan, scope)
    if kind == "not":
        sql, params = _filters(node["child"], out, not negated, gate_scan,
                               scope)
        return (f"NOT ({sql})", params) if sql else ("", [])
    parts, params = [], []
    for child in node["children"]:
        sql, child_params = _filters(child, out, negated, gate_scan, scope)
        if sql:
            parts.append(sql)
            params += child_params
        elif kind == "or":
            # One branch of an OR without a filter would widen the result set to
            # everything — the text side of that branch is searched anyway, so
            # the whole disjunction has to go.
            return "", []
    if not parts:
        return "", []
    if len(parts) == 1:
        return parts[0], params
    joiner = " AND " if kind == "and" else " OR "
    # Every operand gets its own brackets: a predicate is itself an AND chain
    # ("column IS NOT NULL AND …"), and relying on SQL's precedence there would
    # be one careless edit away from a wrong result set.
    return "(" + joiner.join(f"({p})" for p in parts) + ")", params


def _values(node: dict, key: str,
            catalog: list[dict] | None = None) -> list:
    """Typed values of a filter clause, checked against the field type."""
    spec = field_spec(key, catalog)
    raw_values = node.get("values") or []
    if not isinstance(raw_values, list):
        raise QueryError("query.err.values_not_list", key=repr(key))
    out = []
    for entry in raw_values:
        if not isinstance(entry, dict):
            raise QueryError("query.err.value_not_object", key=repr(key))
        value = entry.get("value")
        if value is None:
            value = entry.get("raw")
        if value is None:
            continue
        if spec["type"] == "number":
            try:
                out.append(int(value) if float(value).is_integer() else float(value))
            except (TypeError, ValueError):
                raise QueryError("query.err.not_a_number", value=repr(value), key=key)
        else:
            out.append(str(value))
    if not spec["multi"] and len(out) > 1 and node.get("op") != "..":
        # The parser keeps the last value in this case; do the same rather than
        # rejecting a query the UI already warned about.
        out = out[-1:]
    return out


def _attribute_predicate(field_id: str, spec: dict, op: str, values: list,
                         steps: list[str] | None = None,
                         scope: dict | None = None) -> tuple[str, list]:
    """A clause on a field that has no column — the one predicate every
    contributed field shares.

    It reads `file_field_values`, which holds the LIVE value written by
    `store.attributes`, not `file_attributes`, which holds every step's
    opinion with its provenance. Filtering on the latter would mean deciding
    the precedence of several attribute steps inside a WHERE clause, and that
    decision belongs to the projection — the same reason the built-in filters
    read `d.doc_type` and not the rows behind it.

    NULL-safe by construction: an EXISTS is true or false, never NULL, so a
    `NOT (...)` over it means "everything else, the files without the field
    included", which is what a user reads into it."""
    from backend.data.search import shared
    inner = ("SELECT 1 FROM file_field_values v"
             " WHERE v.file_id = d.id AND v.field = ?"
             f" AND {shared.steps_sql(steps)}")
    if op == "exists":
        return f"EXISTS ({inner})", [field_id]
    if spec["type"] == "number":
        # `v.num` is the value on its number line, written beside the text by
        # the projection (`mpa_corpus.fields.numeric`). It was
        # `CAST(v.value AS INTEGER)`, which is the same arithmetic with no
        # index behind it and one more place that had to agree about what a
        # comparable value is.
        cast = "v.num"
        if op == "..":
            if len(values) < 2:
                raise QueryError("query.err.range_needs_two")
            low, high = sorted(values[:2])
            return (f"EXISTS ({inner} AND {cast} BETWEEN ? AND ?)",
                    [field_id, low, high])
        if op == ":":
            return f"EXISTS ({inner} AND {cast} = ?)", [field_id, values[0]]
        return (f"EXISTS ({inner} AND {cast} {_COMPARISONS[op]} ?)",
                [field_id, values[0]])
    if spec["type"] == "text":
        # A free-text field matches as a substring, like `customer` -- the one
        # built-in of that shape. An exact match on a name somebody typed into
        # a document would find almost nothing.
        pattern, escaped = _like_pattern(str(values[0]))
        suffix = _LIKE_ESCAPE if escaped else ""
        return f"EXISTS ({inner} AND v.value LIKE ?{suffix})", [field_id, pattern]
    # Another spelling of a vocabulary value finds it, and the reverse
    # (2026-11-30): `material:"<member>"` like the filter bar's badge, by the
    # rings of the scope's group (2026-12-04), else of the search's own.
    if scope is not None and "group" in scope:
        values = shared.spelled(spec, [str(v) for v in values], scope["group"])
    else:
        values = shared.spelled(spec, [str(v) for v in values])
    marks = ",".join("?" * len(values))
    return (f"EXISTS ({inner} AND v.value IN ({marks}))",
            [field_id, *values])


def _predicate(node: dict, scope: dict | None = None) -> tuple[str, list]:
    """One filter clause -> a NULL-safe SQL predicate plus parameters.

    NULL-safe means: the predicate is false, never NULL, for a report where the
    field is unset. Only then does `NOT (…)` mean what the user reads into it —
    "everything else, including the reports without this field"."""
    catalog = (scope or {}).get("fields")
    key = resolve_key(node.get("field"), catalog)
    spec = field_spec(key, catalog)
    op = node.get("op") or ":"
    if op == "exists":
        if not spec.get("nullable", True):
            raise QueryError("query.err.always_set", key=key)
    elif op not in spec["ops"]:
        raise QueryError("query.err.bad_operator", key=key, op=repr(op))

    attribute = spec.get("attribute")
    values = [] if op == "exists" else _values(node, key, catalog)
    if op != "exists" and not values:
        return "", []

    if attribute:
        return _attribute_predicate(attribute, spec, op, values,
                                    (scope or {}).get("attributes"), scope)
    # Nothing is left: every field the registry knows carries `attribute` and
    # is answered out of the projection. `doc_type` was the last one with a
    # predicate of its own, on the column — which is the primary pipeline's
    # copy, so a research pointed at a second graph was filtered by an
    # extraction it never ran.
    raise QueryError("query.err.unknown_field", name=repr(key))


def _text_parts(node: dict) -> tuple[str, str, str | None]:
    """Validated (value, mode, scope) of a text node. The client is not a trust
    boundary here either — an unknown mode or scope is a refused AST."""
    value = str(node.get("value") or "").strip()
    mode = node.get("mode") or "analyzed"
    scope = node.get("scope")
    if mode not in TEXT_MODES:
        raise QueryError("query.err.unknown_mode", mode=repr(mode))
    if scope is not None and scope not in SCOPES:
        raise QueryError("query.err.unknown_scope", scope=repr(scope))
    return value, mode, scope


def _text_predicate(node: dict, out: Compiled, gate_scan: bool = True,
                    state: dict | None = None) -> tuple[str, list]:
    """The SQL side of a text node — empty for the terms the ladder handles."""
    value, mode, scope = _text_parts(node)
    if not value:
        return "", []
    if mode == "regex":
        if scope == "title":
            _note(out, "regex_title")
        elif not gate_scan:
            # The caller scans this pattern itself and needs no gate for it.
            return "", []
        return _regex_predicate(value, scope, state or {})
    if scope == "title":
        _note(out, "title_scope")
        pattern, escaped = _title_pattern(value)
        suffix = _LIKE_ESCAPE if escaped else ""
        return f"{_title_sql()} LIKE ?{suffix}", [pattern]
    return "", []


def _title_pattern(value: str) -> tuple[str, bool]:
    """Title term -> LIKE pattern. Always a SUBSTRING match, unlike the customer
    filter: the expression searched is four columns glued together, so anchoring
    a pattern to its start would only ever match the title heuristic — a
    `titel:schweiß*` would find nothing and look broken. Wildcards inside the
    term still work."""
    if "*" not in value and "?" not in value:
        return f"%{value}%", False
    escaped = (value.replace("\\", "\\\\").replace("%", "\\%")
               .replace("_", "\\_"))
    return "%" + escaped.replace("*", "%").replace("?", "_") + "%", True


def _regex_predicate(pattern: str, scope: str | None,
                     state: dict | None = None) -> tuple[str, list]:
    """A regular expression as a NULL-safe SQL predicate.

    The pattern is compiled here before it reaches the database: an invalid one
    is a refused query, not a stack trace out of a scan over 11.000 pages. The
    length cap is the only cheap bound on the cost — the match itself runs row
    by row, which is what the `regex_scan` note tells the user."""
    import re

    if len(pattern) > MAX_REGEX_LEN:
        raise QueryError("query.err.regex_too_long", max=MAX_REGEX_LEN)
    try:
        re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        raise QueryError("query.err.regex_invalid", error=exc) from exc

    from backend.data.search import shared
    from backend.data.search.registry import get_adapter
    adapter = get_adapter()
    if scope == "title":
        return adapter.regex_expr(_title_sql()), [pattern]
    # Document level, deliberately: both callers of _filter_sql (item search and
    # document list) join `files d`, only one of them joins the parts. Over the
    # projection since stage 7, so the gate and the scan that follows it
    # (`search.scan`) read the same text — a report that qualifies here and then
    # shows no find is a query that answers with an empty page.
    ssql, sparams = shared.scope_sql(
        alias="ix", filters={shared.STATE: {"text_steps":
                                            (state or {}).get("text")}})
    return ("EXISTS (SELECT 1 FROM item_text ix WHERE ix.file_id = d.id"
            + ssql + " AND " + adapter.regex_expr("ix.text") + ")",
            [*sparams, pattern])


def _exclude_predicate(terms: list[str],
                       steps: list[str] | None = None) -> tuple[str, list]:
    """Excluded terms with no positive term left -> a NULL-safe SQL predicate.

    Deliberately the same full-text query the ladder would have gated with, run
    through the index: excluding on a LIKE substring instead would also throw
    out "Grissom" for `-riss`, and an exclusion that removes too much is the
    kind of error nobody notices."""
    from backend.data.search.registry import get_adapter
    adapter = get_adapter()
    query = adapter.exclude_query(terms)
    if not query:
        return "", []
    # NOT EXISTS, not `NOT (EXISTS ...)` over a nullable column: a document
    # without any page text has nothing to exclude and belongs in the result.
    return "NOT " + adapter.text_match_expr(steps), [query]


def _like_pattern(value: str) -> tuple[str, bool]:
    """Filter value -> LIKE pattern. Without wildcards it stays the substring
    match the filter bar has always done; `*` and `?` become `%` and `_`, and
    then the literal `%`/`_`/`\\` of the input have to be escaped."""
    if "*" not in value and "?" not in value:
        return f"%{value}%", False
    escaped = (value.replace("\\", "\\\\").replace("%", "\\%")
               .replace("_", "\\_"))
    return escaped.replace("*", "%").replace("?", "_"), True


# --- full-text terms ---------------------------------------------------------


def _texts(node: dict, out: Compiled, positive: list[str], negated: bool,
           in_or: bool = False) -> None:
    """Collect the full-text terms: positive ones into the ladder query,
    negated ones into `exclude` (a hard gate). `in_or` remembers that the branch
    hangs under an OR — which decides whether a scan pattern may answer with
    page hits (see Compiled.scan_in_or)."""
    kind = node["kind"]
    if kind == "filter":
        return
    if kind == "text":
        value, mode, scope = _text_parts(node)
        if mode == "regex" or scope == "title":
            # Already compiled into SQL by _text_predicate — handing it to the
            # ladder as well would search for the pattern as a word. A positive
            # regex over the page text is collected for the scan, which turns
            # the gate into page hits (backend.data.search.scan).
            if mode == "regex" and scope != "title" and not negated and value:
                out.scan.append(value)
                if in_or:
                    out.scan_in_or = True
            return
        if scope == "content" and not negated:
            out.content_only = True
        if mode == "fuzzy" and not negated:
            out.expand = True
        term = _term(node, out)
        if not term:
            return
        (out.exclude if negated else positive).append(term)
        return
    if kind in ("not", "group"):
        _texts(node["child"], out, positive,
               negated if kind == "group" else not negated, in_or)
        return
    if kind == "or" and _has_text(node):
        _note(out, "text_boolean_approximated")
    for child in node["children"]:
        _texts(child, out, positive, negated, in_or or kind == "or")


def _has_text(node: dict) -> bool:
    """Whether a branch holds a term the LADDER gets — the terms that became SQL
    are strictly connected, so they are not what the OR note is about."""
    kind = node["kind"]
    if kind == "text":
        _, mode, scope = _text_parts(node)
        return mode != "regex" and scope != "title"
    if kind == "filter":
        return False
    if kind in ("not", "group"):
        return _has_text(node["child"])
    return any(_has_text(c) for c in node["children"])


def _term(node: dict, out: Compiled) -> str:
    """One text node -> its spelling in the ladder's query string."""
    value = str(node.get("value") or "").strip()
    if not value:
        return ""
    mode = node.get("mode") or "analyzed"
    if mode == "phrase":
        return '"' + value.replace('"', " ") + '"'
    if mode == "exact":
        # The index folds case and diacritics (unicode61 remove_diacritics 2),
        # so "exact" can only be honoured as a phrase.
        _note(out, "case_sensitive_unsupported")
        return '"' + value.replace('"', " ") + '"'
    if mode == "wildcard":
        if "?" in value:
            _note(out, "single_char_wildcard")
            value = value.replace("?", "*")
        return value
    if mode == "fuzzy":
        # The ladder cannot be told "tolerant for this word only" — it takes one
        # query string. So a single `~` switches the rewriting on for the whole
        # query, and the note says exactly that rather than pretending.
        _note(out, "fuzzy_expanded")
    return value


def _note(out: Compiled, code: str) -> None:
    if code not in out.notes:
        out.notes.append(code)
