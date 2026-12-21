"""What is known ABOUT a file, and which step claims to know it.

Until now a fact about a file was a column: `files.doc_type`, `files.mpa_no`,
`files.title_guess`. A column has three properties that turn out to be wrong
for anything derived. It holds exactly one value, so two pipelines cannot disagree.
It carries no `step_key`, so nothing records where the value came from or
invalidates it when the rule that produced it changes. And it is part of the
schema, so adding a fact somebody cares about is a migration in four places
rather than a line in a form.

So a derived fact lives here instead: `(file_id, step_key, key, value,
ordinal)`. That is the same shape `doc_tags` has always had — a step-keyed
key/value store — and the same shape `page_text` has for text. Which of the
competing values is the LIVE one is nobody's guess: the projection step
(`store.attributes`) decides, exactly as `store.item` decides which text
version `pages.text` shows.

Two rules, both learned from the tables around this one:

  * **A step rewrites its own rows and nobody else's.** `put` replaces the
    whole set for (file, step, key) rather than merging into it — a rule that
    stops matching has to be able to REMOVE a value, and a merge could only
    ever add.
  * **The columns stay, as the PRIMARY pipeline's copy.** The document
    list sorts and displays out of them, on two backends. They are written by
    whichever pipeline is primary; what every pipeline writes, and what a
    filter scoped to a data state reads, is `file_field_values` — keyed by the
    projection step, like every other derived surface since 2026-08-26.

And since 2026-08-24 a field WITHOUT a column has a projection too, into
`file_field_values` (`project`). That was the whole reason a plugin's field
could be declared, stated and stored and still answer no question: the live
value of `doc_type` is a column, and the live value of `docx/author` was a
subselect over a step precedence — something no search ladder has any business
computing. Now both are the same statement in two shapes, written by the same
step, cleared by the same silence.
"""
from __future__ import annotations

#: The value of an attribute is TEXT, always. A year is "1998" here and an
#: integer only where a column wants one — the store holds what a rule
#: extracted, and typing it is the field registry's job (`mpa_corpus.fields`).


def put(conn, step_key: str, file_id: int, values: dict[str, list[str]]) -> None:
    """Replace what this step says about this file.

    `values` is the COMPLETE statement, not an addition: keys absent from it
    are removed for this step. Anything else and a rule that stopped matching
    would leave its last verdict standing forever."""
    conn.execute("DELETE FROM file_attributes WHERE file_id = ? AND step_key = ?",
                 (file_id, step_key))
    rows = []
    for key, items in values.items():
        for ordinal, value in enumerate(items):
            text = "" if value is None else str(value).strip()
            if text:
                rows.append((file_id, step_key, key, text, ordinal))
    if rows:
        conn.executemany(
            "INSERT INTO file_attributes (file_id, step_key, key, value,"
            " ordinal) VALUES (?,?,?,?,?)", rows)


def drop(conn, step_key: str, file_id: int) -> None:
    conn.execute("DELETE FROM file_attributes WHERE file_id = ? AND step_key = ?",
                 (file_id, step_key))


def drop_file(conn, file_id: int) -> None:
    """Everything anyone ever said about a file, and its projection.

    The delete path. Neither table hangs off `items`, so nothing else on the
    retention route reaches them — a purged file used to leave its attributes
    behind, invisible because every reader joins `files`, and wrong the moment
    an id came back."""
    conn.execute("DELETE FROM file_attributes WHERE file_id = ?", (file_id,))
    conn.execute("DELETE FROM file_field_values WHERE file_id = ?", (file_id,))


def read(conn, file_id: int, steps: list[str]) -> dict[str, list[str]]:
    """Everything the given steps say about one file, in the order given.

    `steps` is a PRECEDENCE, not a filter: the first step in the list that has
    a value for a key wins it. Callers pass `work.attribute_steps`, which
    orders them latest-first — the last word wins, so a lookup refines what a
    filename rule guessed without either of them naming the other."""
    if not steps:
        return {}
    marks = ",".join("?" for _ in steps)
    rows = conn.execute(
        f"""SELECT step_key, key, value FROM file_attributes
            WHERE file_id = ? AND step_key IN ({marks})
            ORDER BY ordinal, step_key, key""", (file_id, *steps)).fetchall()
    by_step: dict[str, dict[str, list[str]]] = {}
    for r in rows:
        by_step.setdefault(r["step_key"], {}).setdefault(r["key"], []).append(
            r["value"])
    out: dict[str, list[str]] = {}
    for step in steps:
        for key, values in by_step.get(step, {}).items():
            out.setdefault(key, values)
    return out


def first(conn, file_id: int, steps: list[str], key: str) -> str | None:
    """The winning value of one key, or None."""
    values = read(conn, file_id, steps).get(key) or []
    return values[0] if values else None


def project(conn, file_id: int, values: dict[str, list[str]],
            step_key: str = "", catalog: dict | None = None) -> None:
    """Write the LIVE values of one projection step's fields.

    The counterpart of the column writes in `store.attributes`: `values` is
    what the live steps say about this file, already resolved by `read`. Same
    rule as the columns — a field the live steps no longer mention is cleared,
    because the projection is a statement about what is known NOW and a stale
    value is exactly the kind of thing that then gets filtered on and believed.

    Keyed by the PROJECTION step since 2026-08-26, so every pipeline holds its
    own answer and a research pointed at one of them is filtered by its facets
    and not by the primary pipeline's. Every field goes in here, the five with
    a column on `files` included: the columns are the primary pipeline's copy,
    and a data state that is not it has nowhere else to read `doc_type`.
    """
    conn.execute("DELETE FROM file_field_values WHERE file_id = ?"
                 " AND step_key = ?", (file_id, step_key))
    conn.executemany(
        "INSERT INTO file_field_values (file_id, field, step_key, value, num,"
        " ordinal) VALUES (?,?,?,?,?,?)",
        [(file_id, key, step_key, text, num, ordinal)
         for key, text, num, ordinal in rows(values, catalog)])


def rows(values: dict[str, list[str]], catalog: dict | None):
    """(field, text, number, ordinal) for every value worth a row.

    Yielded in (field, ordinal) order, which is the order `projected_rows`
    reads them back in: the two are compared against each other.

    `catalog` is the data state's field registry — the declarations of the
    graph that is projecting, not the process-global ones. It decides the
    NUMBER beside the text and nothing else: a field whose type has no number
    line stores NULL there, and so does a value the rule got wrong. Without a
    catalogue every row is text-only, which is a projection that still answers
    every question except arithmetic.
    """
    from mpa_corpus import fields as declarations

    for key in sorted(values):
        for ordinal, value in enumerate(values[key]):
            text = "" if value is None else str(value).strip()
            if text:
                yield key, text, declarations.numeric(
                    (catalog or {}).get(key), text), ordinal


def projected(conn, file_id: int, step_key: str = "") -> dict[str, list[str]]:
    """What one projection step holds for a file — the read side of `project`."""
    out: dict[str, list[str]] = {}
    for r in conn.execute(
            "SELECT field, value FROM file_field_values WHERE file_id = ?"
            " AND step_key = ? ORDER BY field, ordinal", (file_id, step_key)):
        out.setdefault(r["field"], []).append(r["value"])
    return out


def projected_rows(conn, file_id: int, step_key: str = "") -> list[tuple]:
    """The same rows as `projected`, NUMBERS INCLUDED.

    What the projection compares against before it rewrites. `projected` alone
    would say "unchanged" for a row whose text is right and whose number is
    missing — which is every row written before the column existed, and every
    row of a field whose declared type has just become a comparable one. The
    step would then never fill it, and a range over that field would quietly
    match nothing.
    """
    return [(r["field"], r["value"], r["num"], r["ordinal"])
            for r in conn.execute(
                "SELECT field, value, num, ordinal FROM file_field_values"
                " WHERE file_id = ? AND step_key = ?"
                " ORDER BY field, ordinal", (file_id, step_key))]
