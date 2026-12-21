"""Deriving what is known about a file — from its name, and from a register.

Both of these used to be code in the import path: a table of German document
types compiled into `ingest.DOC_TYPES`, and a bidirectional prefix match
against the order register in `ingest.match_register`. Both ran exactly once,
before any pipeline existed, and neither could be changed without a deploy.

They are the same two operations every archive performs on arrival, so what is
here is the operation and what is in a node's parameters is the archive:

  * `apply_patterns` — regexes over a name, writing named capture groups (and
    constants) as attributes. The MPA's document types are seven rows in that
    list; another deployment's are different rows and no different code.
  * `lookup` — take one attribute, find the row of a reference set it belongs
    to, write columns of that row as further attributes. Matching is the part
    that is genuinely tricky (a file says `8909`, the register says
    `890900/000`), so the modes are parameters and the tricky part is here.
  * `derive` — values out of the values above: the year of a date, a spelling
    normalised, a blank filled. The third of the three, added 2026-08-31,
    because the only such rule the platform had (`year` from `test_date`) was
    a cell on the field declaration computed inside the model executor — so
    the one step that spent a model derived a year and a filename rule that
    read a perfectly good date derived nothing.

Nothing in this module knows what an MPA number is.
"""
from __future__ import annotations

import re

from mpa_corpus import nodes as node_types

#: Reference sets a lookup can consult: name -> (SQL, key column, columns it
#: offers). A set is DATA the deployment loads (`ingest.load_register`), so
#: adding one is a row source, not a new node kind.
REFERENCES: dict[str, dict] = {
    "register": {
        "sql": "SELECT order_no, nr_digits, project FROM register",
        "key": "nr_digits",
        "columns": ("order_no", "project"),
    },
}

MATCH_MODES = ("exact", "prefix", "longest_prefix")
NORMALIZE = ("none", "digits", "lower")


def normalize(value: str, how: str) -> str:
    if how == "digits":
        return re.sub(r"\D", "", value or "")
    if how == "lower":
        return (value or "").strip().lower()
    return (value or "").strip()


def _render(template: str, match: re.Match) -> str:
    """A row's value, with the pattern's own groups filled in.

    `{name}` is a named group, `{1}` a numbered one. A template that names a
    group the pattern does not have renders empty rather than raising: a rule
    list is written in a form by a person, and a typo there must cost a missing
    value, not a failing step."""
    def sub(m: re.Match) -> str:
        ref = m.group(1)
        try:
            return match.group(int(ref)) if ref.isdigit() else match.group(ref)
        except (IndexError, re.error):
            return ""
    return re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*|\d+)\}", sub, template or "").strip()


def apply_patterns(text: str, patterns, cleanup=(), stop_after_match: bool = False
                   ) -> dict[str, list[str]]:
    """Run the rows over one piece of text and return {field: [value]}.

    Order is the rule: the FIRST row that produces a value for a field wins it,
    which is what makes "longer, more specific patterns first" a property of the
    list a person can see rather than a comment in a module. `stop_after_match`
    additionally stops the whole list at the first row that matched at all.
    """
    found: dict[str, list[str]] = {}
    for row in patterns or ():
        if not isinstance(row, dict):
            continue
        pattern = str(row.get("pattern") or "").strip()
        if not pattern:
            continue
        try:
            match = re.search(pattern, text or "")
        except re.error:
            # A regex a person typed is input, not code: a broken one skips its
            # row and leaves the others working.
            continue
        if match is None:
            continue
        target = str(row.get("field") or "").strip()
        if target:
            value = _render(str(row.get("value") or ""), match) \
                if row.get("value") else (match.group(0) or "")
            if value and target not in found:
                found[target] = [value]
        else:
            for name, value in (match.groupdict() or {}).items():
                value = (value or "").strip()
                if value and name not in found:
                    found[name] = [value]
        if stop_after_match:
            break
    for row in cleanup or ():
        if not isinstance(row, dict):
            continue
        target = str(row.get("field") or "").strip()
        pattern = str(row.get("pattern") or "").strip()
        if not target or not pattern or target not in found:
            continue
        try:
            values = [re.sub(pattern, str(row.get("replace") or " "), v,
                             flags=re.IGNORECASE)
                      for v in found[target]]
        except re.error:
            continue
        values = [re.sub(r"[\s_]+", " ", v).strip(" -_") for v in values]
        values = [v for v in values if v]
        if values:
            found[target] = values
        else:
            found.pop(target, None)
    return found


def load_reference(conn, name: str) -> list[dict]:
    """The rows of a reference set, or [] when the deployment never loaded it."""
    spec = REFERENCES.get(name)
    if spec is None:
        return []
    try:
        return [dict(r) for r in conn.execute(spec["sql"])]
    except Exception:      # noqa: BLE001 -- a set whose table this host lacks
        return []


def lookup(value: str, rows: list[dict], reference: str, match: str = "prefix",
           how: str = "none", min_length: int = 1) -> dict | None:
    """The reference row a value belongs to, by the named matching mode.

    `longest_prefix` is the bidirectional one the order register needs: the
    file says `8909` and the register says `890900/000`, so either may be the
    prefix of the other and the longest agreement wins. `prefix` is the
    one-directional reading (the reference key starts the value), and `exact`
    is what everything else wants and what a new deployment starts with."""
    spec = REFERENCES.get(reference)
    if spec is None or not value:
        return None
    needle = normalize(value, how)
    if len(needle) < max(1, min_length):
        return None
    best = None
    for row in rows:
        key = normalize(str(row.get(spec["key"]) or ""), how)
        if not key:
            continue
        if match == "exact":
            if key == needle:
                return row
            continue
        if match == "prefix":
            if needle.startswith(key):
                return row
            continue
        # longest_prefix: agreement over the shorter of the two, longest wins.
        overlap = min(len(needle), len(key))
        if overlap < max(1, min_length) or needle[:overlap] != key[:overlap]:
            continue
        if best is None or overlap > best[0]:
            best = (overlap, row)
    return best[1] if best else None


# --- Deriving one value from another -----------------------------------------

#: What a `rules` row of `attr.derive` may do. Named for the same reason
#: `MATCH_MODES` is: an unknown op would silently do nothing, once per file,
#: for ever.
#: The catalogue's, not a second list beside it: the form OFFERS these
#: (`nodes.LIST_CELLS`) and this function answers them, and two spellings of
#: one vocabulary are two that stop agreeing.
DERIVE_OPS = node_types.DERIVE_OPS


def derive(known: dict[str, list[str]], rules, vocab=None
           ) -> dict[str, list[str]]:
    """Run the rows over what the steps above resolved to, and return what
    THIS step states.

    `known` is the resolved answer of everything upstream (`attributes.read`),
    `vocab` maps a rule's vocabulary group onto `{spelling: abbreviation}` for
    the `map` op. The return value is only what the rules produced: this step
    states its own set, and echoing the whole of `known` back would pin every
    value upstream under a step that did not read anything.

    Rules run IN ORDER and later ones see what earlier ones wrote, so a value
    can be copied and then cleaned. A row whose source is missing writes
    nothing rather than an empty value — silence leaves the value above
    standing, and an empty string would take it away.
    """
    out: dict[str, list[str]] = {}

    def current(field_id: str) -> list[str]:
        return out.get(field_id, known.get(field_id) or [])

    for row in rules or ():
        if not isinstance(row, dict):
            continue
        target = str(row.get("to") or "").strip().lower()
        op = str(row.get("op") or "copy").strip().lower()
        if not target or op not in DERIVE_OPS:
            continue
        source = str(row.get("from") or "").strip().lower() or target
        values = current(source)
        if op == "default":
            if current(target):
                continue
            value = str(row.get("value") or "").strip()
            if value:
                out[target] = [value]
            continue
        if not values:
            continue
        derived = _derived(op, row, values, vocab)
        if derived is _DROP:
            out.pop(target, None)
        elif derived:
            out[target] = derived
    return out


#: `_derived`'s answer for a row that takes its target's value away.
_DROP = object()


def _derived(op: str, row: dict, values: list[str], vocab):
    """What one non-default row writes: a list of values, `_DROP` to take
    the target away, or None/empty to write nothing."""
    if op == "copy":
        return list(values)
    if op == "year":
        from mpa_corpus import fields as catalog
        years = [y for y in (catalog.year_of(v) for v in values) if y]
        return years[:1]
    if op == "replace":
        return _replaced(row, values)
    if op == "map":
        return _mapped(row, values, vocab)
    return None


def _replaced(row: dict, values: list[str]):
    pattern = str(row.get("pattern") or "").strip()
    if not pattern:
        return None
    try:
        replaced = [re.sub(pattern, str(row.get("value") or ""), v,
                           flags=re.IGNORECASE) for v in values]
    except re.error:
        # A regex a person typed is input, not code: a broken one
        # skips its row and leaves the others working.
        return None
    kept = [v for v in (re.sub(r"\s+", " ", v).strip() for v in replaced)
            if v]
    return kept if kept else _DROP


def _mapped(row: dict, values: list[str], vocab) -> list[str] | None:
    table = (vocab or {}).get(str(row.get("vocabulary") or "").strip())
    if not table:
        return None
    mapped, seen = [], set()
    for value in values:
        canonical = table.get(value.strip().lower())
        if canonical and canonical not in seen:
            seen.add(canonical)
            mapped.append(canonical)
    return mapped


def mapping_table(conn, rules) -> dict[str, dict[str, str]]:
    """`{group spec: {spelling: abbreviation}}` for the `map` rows.

    Both the abbreviation and the label are accepted spellings, lower-cased —
    a person writing a rule means "whatever the archive calls this, store the
    canonical one", and which of the two a source step happened to state is
    not something the rule should have to know.
    """
    from mpa_corpus import fields as catalog

    out: dict[str, dict[str, str]] = {}
    for row in rules or ():
        if not isinstance(row, dict):
            continue
        if str(row.get("op") or "").strip().lower() != "map":
            continue
        spec = str(row.get("vocabulary") or "").strip()
        if not spec or spec in out:
            continue
        table: dict[str, str] = {}
        for value in catalog.values_of(conn, catalog.Ask(id="", vocabulary=spec)):
            table[value["value"].lower()] = value["value"]
            if value["label"]:
                table.setdefault(value["label"].lower(), value["value"])
        if table:
            out[spec] = table
    return out
