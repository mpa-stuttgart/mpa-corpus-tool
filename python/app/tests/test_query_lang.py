"""The server side of the query language (backend.data.search.lang).

Two things are checked here: that the compilation says what the AST means
(filters as SQL with their boolean structure, text terms for the ladder), and
that it refuses everything the registry does not cover — the client is not a
trust boundary (docs/develop/query-language.md §10).

The ASTs are written the way the client's parser emits them; the shapes are
pinned in `js/app/src/lib/query/parser.test.ts`.
"""
from __future__ import annotations

import pytest

from backend.data.search import lang, shared
from backend.data.search.adapters import sqlite as sqlite_adapter
from backend.data.search.lang import MAX_CLAUSES, QueryError
from mpa_corpus import fields as declarations
from mpa_corpus import graph as pipelines

#: WHICH FIELDS this suite's corpus has. Since 2026-08-29 that is a property of
#: the data state and not of the module under test: a field is declared by the
#: step that states it, so `verfahren:` means something only where a graph said
#: it does. This is the seeded MPA graph's declaration — the same rows a fresh
#: instance starts with — folded together with the built-in columns.
CATALOG = declarations.json({
    "nodes": [{"node_id": "attributes", "kind": "store.attributes",
               "params": {"fields": [dict(f) for f in pipelines._SEED_FIELDS]}}],
    "edges": [],
})


def compile_ast(node, scope=None, **kw):
    """`lang.compile_ast` against the corpus above.

    A wrapper rather than a scope argument on fifty call sites: what these
    tests are about is what an AST COMPILES TO, and which fields exist is the
    fixture they run in — the same way `db` is.
    """
    return lang.compile_ast(node, {**(scope or {}), "fields": CATALOG}, **kw)


def text(value, mode="analyzed"):
    return {"kind": "text", "mode": mode, "value": value, "span": [0, 0]}


def flt(field, op=":", *values):
    return {"kind": "filter", "field": field, "op": op,
            "values": [{"raw": str(v), "value": v} for v in values],
            "span": [0, 0]}


def ast(root):
    return {"version": 1, "root": root, "diagnostics": []}


# --- the registry mirrors the client's ---------------------------------------


def test_nothing_about_the_filter_bar_is_written_in_this_module():
    """The registry is DERIVED, all of it (2026-08-29).

    Two entries used to be hand-written here — `doc_type` and `year` — with
    fourteen German aliases beside them, and they were the last claim this
    module made about what an archive can know about a file. Both are
    declarations now: `doc_type` is a built-in because it is a COLUMN, and the
    other six of the filter bar come from the graph that states them.

    So a registry asked without a data state knows the columns and nothing
    else, and that is the honest answer rather than an empty one: the columns
    exist whatever any pipeline says."""
    bare = lang.registry()
    assert set(bare) == {"doc_type"}
    assert {"process", "material_group", "standard", "customer", "year"} <= set(
        lang.registry(CATALOG))
    # And the spellings come with them, so `jahr:` is the declaration's
    # `name_de` and not a row in a constant here.
    assert lang.aliases(CATALOG)["jahr"] == "year"
    assert lang.aliases(CATALOG)["kunde"] == "customer"


def test_aliases_resolve_like_in_the_ui():
    """`jahr:` still resolves, and the year is now answered by the generic
    predicate — so the field id leads the parameters, as it does for every
    field without a column."""
    compiled = compile_ast(ast(flt("jahr", ":", 2004)))
    assert "= ?" in compiled.sql and compiled.params == ["year", 2004]


# --- filters -> SQL ----------------------------------------------------------


def test_empty_query_compiles_to_nothing():
    compiled = compile_ast(ast(None))
    assert (compiled.sql, compiled.params, compiled.text) == ("", [], "")


def test_enum_filter_becomes_an_in_list():
    """`doc_type` is answered out of the projection since 2026-08-26, like every
    other field. It had a predicate on the column until then, and that was the
    last clause in the query language that could only mean the primary
    pipeline's answer — the column is what the document list sorts by, not what
    a research scoped to a run reads."""
    compiled = compile_ast(ast(flt("doc_type", ":", "Bericht", "Gutachten")))
    assert compiled.sql == (
        " AND EXISTS (SELECT 1 FROM file_field_values v"
        " WHERE v.file_id = d.id AND v.field = ? AND v.step_key = ''"
        " AND v.value IN (?,?))")
    assert compiled.params == ["doc_type", "Bericht", "Gutachten"]


def test_tag_filter_reads_the_projection():
    """`doc_tags_active` until 2026-08-25 — a view over a table only
    `llm.extract` could write. It is `file_field_values` now: the live answer
    of whichever attribute step said it last, whoever contributed that step."""
    compiled = compile_ast(ast(flt("process", ":", "FSW")))
    assert "file_field_values" in compiled.sql
    assert compiled.params == ["process", "FSW"]


def test_year_operators():
    """The year is a stated attribute since 2026-08-25, so its comparisons run
    over `file_field_values`; over its `num` column since 2026-08-29, which is
    the value on its number line rather than a CAST around the text. The
    OPERATORS are the point of this test and they did not move."""
    assert compile_ast(ast(flt("year", ":>", 2000))).params == ["year", 2000]
    assert " > ?" in compile_ast(ast(flt("year", ":>", 2000))).sql
    assert " >= ?" in compile_ast(ast(flt("year", ":>=", 2000))).sql
    assert "v.num" in compile_ast(
        ast(flt("year", ":>", 2000))).sql
    between = compile_ast(ast(flt("year", "..", 2010, 2000)))
    assert "BETWEEN ? AND ?" in between.sql
    # A reversed range is a typo, not an empty result set.
    assert between.params == ["year", 2000, 2010]


def test_customer_is_a_substring_match_and_honours_wildcards():
    """The field id leads the parameters now, because one generic predicate
    answers every field without a column and has to say WHICH one."""
    plain = compile_ast(ast(flt("customer", ":", "Muster")))
    assert plain.params == ["customer", "%Muster%"] and "ESCAPE" not in plain.sql

    pattern = compile_ast(ast(flt("customer", ":", "Muster*")))
    assert pattern.params == ["customer", "Muster%"] and "ESCAPE" in pattern.sql

    # A literal % in the input must not become a wildcard.
    escaped = compile_ast(ast(flt("customer", ":", "100%*")))
    assert escaped.params == ["customer", "100\\%%"]


def test_exists_and_its_negation():
    compiled = compile_ast(ast(flt("standard", "exists")))
    # `v.step_key = ''` is the LIVE projection — the row the primary pipeline
    # writes beside its own step-keyed one. A query compiled for a data state
    # names that state's steps instead (`shared.steps_sql`).
    assert compiled.sql == (" AND EXISTS (SELECT 1 FROM file_field_values v"
                            " WHERE v.file_id = d.id AND v.field = ?"
                            " AND v.step_key = '')")
    assert compiled.params == ["standard"]

    negated = compile_ast(ast({"kind": "not", "child": flt("standard", "exists")}))
    assert negated.sql.startswith(" AND NOT (EXISTS")


def test_boolean_structure_survives():
    compiled = compile_ast(ast({"kind": "and", "children": [
        {"kind": "group", "child": {"kind": "or", "children": [
            flt("doc_type", ":", "Bericht"),
            flt("doc_type", ":", "Gutachten"),
        ]}},
        {"kind": "not", "child": flt("year", ":<", 1990)},
    ]}))
    year = ("EXISTS (SELECT 1 FROM file_field_values v"
            " WHERE v.file_id = d.id AND v.field = ? AND v.step_key = ''"
            " AND v.num < ?)")
    doc = ("EXISTS (SELECT 1 FROM file_field_values v"
           " WHERE v.file_id = d.id AND v.field = ? AND v.step_key = ''"
           " AND v.value IN (?))")
    assert compiled.sql == (
        f" AND (((({doc}) OR ({doc})))"
        f" AND (NOT ({year})))")
    assert compiled.params == ["doc_type", "Bericht", "doc_type", "Gutachten",
                               "year", 1990]


def test_predicates_are_null_safe_so_negation_keeps_the_empty_reports():
    """The property, two ways of holding it.

    A predicate over a COLUMN names it `IS NOT NULL` first; only then does
    `NOT (…)` include the reports where the field is unset. A predicate over
    the projection gets it for free — an EXISTS is true or false and never
    NULL — which is why moving the four facets off `doc_meta` and `doc_tags`
    could not lose it by accident."""
    # Every field holds it the second way since 2026-08-26. `doc_type` was the
    # last one holding it the first way — `IS NOT NULL` in front of a column —
    # and an `IS NOT NULL` in front of an EXISTS would be noise rather than the
    # guarantee.
    for node in (flt("doc_type", ":", "Bericht"), flt("year", ":", 2004),
                 flt("customer", ":", "Muster")):
        assert compile_ast(ast(node)).sql.strip().startswith("AND EXISTS (")
    for node in (flt("customer", ":", "Muster"), flt("standard", ":", "DIN")):
        sql = compile_ast(ast(node)).sql
        assert sql.startswith(" AND EXISTS (") and "NULL" not in sql


def test_an_or_branch_without_a_filter_drops_the_whole_disjunction():
    # `status:open OR rechnung` must not narrow the result set to status:open —
    # the text branch has no SQL, so the filter side has to give way.
    compiled = compile_ast(ast({"kind": "or", "children": [
        flt("doc_type", ":", "Bericht"), text("rechnung")]}))
    assert compiled.sql == ""
    assert compiled.text == "rechnung"


# --- full-text terms ---------------------------------------------------------


def test_text_terms_go_to_the_ladder_in_source_order():
    compiled = compile_ast(ast({"kind": "and", "children": [
        text("rechnung"), text("offene rechnung", "phrase")]}))
    assert compiled.text == 'rechnung "offene rechnung"'
    assert compiled.exclude == []


def test_negated_text_terms_become_exclusions():
    compiled = compile_ast(ast({"kind": "and", "children": [
        text("schweißen"), {"kind": "not", "child": text("laser")}]}))
    assert compiled.text == "schweißen"
    assert compiled.exclude == ["laser"]


def test_exclusions_reach_the_fts_query():
    gated = sqlite_adapter.exclude_expr('"schweißen"*', ["laser", "riss*"])
    assert gated == '("schweißen"*) NOT ("laser" OR "riss"*)'


def test_wildcards_and_exactness_are_reported_honestly():
    exact = compile_ast(ast(text("Rechnung", "exact")))
    assert exact.text == '"Rechnung"'
    assert "case_sensitive_unsupported" in exact.notes

    single = compile_ast(ast(text("re?hnung", "wildcard")))
    assert single.text == "re*hnung"
    assert "single_char_wildcard" in single.notes

    fuzzy = compile_ast(ast(text("rechnung", "fuzzy")))
    assert fuzzy.text == "rechnung" and "fuzzy_expanded" in fuzzy.notes


def test_an_or_over_text_terms_says_that_it_is_approximated():
    compiled = compile_ast(ast({"kind": "or", "children": [
        text("bank"), text("sparkasse")]}))
    assert compiled.text == "bank sparkasse"
    assert "text_boolean_approximated" in compiled.notes
    hints = compiled.hints("de")
    assert hints and hints[0].startswith("ODER")


# --- the trust boundary ------------------------------------------------------


def test_unknown_field_is_rejected():
    with pytest.raises(QueryError):
        compile_ast(ast(flt("passwort", ":", "x")))


def test_unsupported_operator_is_rejected():
    with pytest.raises(QueryError):
        compile_ast(ast(flt("doc_type", ":>", "Bericht")))


def test_non_numeric_value_on_a_number_field_is_rejected():
    with pytest.raises(QueryError):
        compile_ast(ast(flt("year", ":", "zweitausend")))


def test_unknown_node_kind_is_rejected():
    with pytest.raises(QueryError):
        compile_ast(ast({"kind": "sql", "value": "DROP TABLE documents"}))


def test_caps_are_enforced_server_side():
    with pytest.raises(QueryError):
        compile_ast(ast({"kind": "and", "children":
                         [text(f"t{i}") for i in range(MAX_CLAUSES + 1)]}))
    deep = text("a")
    for _ in range(10):
        deep = {"kind": "group", "child": deep}
    with pytest.raises(QueryError):
        compile_ast(ast(deep))


def test_values_travel_as_parameters_never_as_sql():
    compiled = compile_ast(ast(flt("customer", ":", "'; DROP TABLE documents--")))
    assert "DROP" not in compiled.sql
    assert compiled.params == ["customer", "%'; DROP TABLE documents--%"]


# --- the seam into the search layer ------------------------------------------


def _state(**filters) -> dict:
    """A filter dict carrying a data state — which is what says WHICH FIELDS
    exist, and therefore which flat parameters mean anything (2026-08-29). A
    call that never went through `shared.with_state` knows no fields, and a
    filter naming one is dropped rather than guessed at."""
    return {**filters, shared.STATE: {"fields": CATALOG,
                                      "attribute_steps": None,
                                      "text_steps": []}}


def test_filter_sql_picks_up_an_ast_from_the_filter_dict():
    sql, params = shared._filter_sql(
        _state(_ast=ast(flt("doc_type", ":", "Bericht"))))
    assert "file_field_values" in sql and params == ["doc_type", "Bericht"]


def test_flat_params_and_an_ast_can_coexist():
    sql, params = shared._filter_sql(
        _state(year_from=2000, _ast=ast(flt("doc_type", ":", "Bericht"))))
    # A bound is an EXISTS over `num` like every other clause since 2026-08-29,
    # so it carries the field it names and the number it compares against.
    assert params == ["year", 2000.0, "doc_type", "Bericht"]


def test_a_flat_filter_is_answered_by_the_field_it_names():
    """The six hand-written clauses, gone (2026-08-29). Each of the three
    shapes is now the declared TYPE of the field and not its name: an `int`
    compares, an `enum`/`multi` is an IN over the live values, free text is a
    substring. All three are an EXISTS over the projection, so all three name
    the field they filter on — the comparison reads `num`, the number written
    beside the text."""
    sql, params = shared._filter_sql(
        _state(process=["WIG", "MAG"], customer="Muster", year_to=2010))
    assert params == ["customer", "%Muster%", "process", "WIG", "MAG",
                      "year", 2010.0]
    assert "LIKE ?" in sql and "IN (?,?)" in sql and "<= ?" in sql


def test_a_filter_naming_a_field_this_state_does_not_declare_is_dropped():
    """A saved link outlives a graph. Refusing it would turn somebody's
    bookmark into a 400 the moment the adopted run stopped declaring a field;
    answering it out of another state's rows would be worse."""
    sql, params = shared._filter_sql(_state(mandant="ACME"))
    # Nothing but the holdings, which every search is within.
    assert (sql, params) == shared.holdings_sql()


# --- the per-query ceiling ----------------------------------------------------


def test_a_runaway_query_is_interrupted_not_endured():
    import sqlite3

    from backend.data.search.shared import QueryTimeout, query_timeout

    conn = sqlite3.connect(":memory:")
    endless = """WITH RECURSIVE spin(n) AS (
                     SELECT 1 UNION ALL SELECT n + 1 FROM spin WHERE n < 100000000)
                 SELECT COUNT(*) FROM spin"""
    with pytest.raises(QueryTimeout):
        with query_timeout(conn, 0.05):
            conn.execute(endless).fetchone()
    # The handler is cleared afterwards — the next query runs unhindered.
    with query_timeout(conn, 0):
        assert conn.execute("SELECT 1").fetchone()[0] == 1


def test_a_finished_query_is_left_alone():
    import sqlite3

    from backend.data.search.shared import query_timeout

    conn = sqlite3.connect(":memory:")
    with query_timeout(conn, 5):
        assert conn.execute("SELECT 42").fetchone()[0] == 42


# --- text scopes and regular expressions -------------------------------------
#
# Both were added after the first acceptance round: a term can say WHERE it is
# looked for, and a `/pattern/` term is a regular expression. Neither goes to the
# search ladder — they are SQL, which is what makes them strict.


def scoped(value, scope=None, mode="analyzed"):
    node = {"kind": "text", "mode": mode, "value": value, "span": [0, 0]}
    if scope:
        node["scope"] = scope
    return node


def test_a_title_term_searches_the_metadata_not_the_page_text():
    compiled = compile_ast(ast(scoped("zugversuch", "title")))
    assert "d.title_guess" in compiled.sql and "d.filename" in compiled.sql
    assert compiled.params == ["%zugversuch%"]
    # It must not ALSO be handed to the ladder, or the word would be searched
    # in the page text as well and the scope would mean nothing.
    assert compiled.text == ""
    assert "title_scope" in compiled.notes


def test_a_title_term_honours_wildcards_like_the_customer_filter():
    # Always a substring match — the searched expression glues four columns
    # together, so anchoring `titel:schweiß*` to its start would find nothing.
    compiled = compile_ast(ast(scoped("MPA-9*", "title", "wildcard")))
    assert compiled.params == ["%MPA-9%%"] and "ESCAPE" in compiled.sql
    assert compile_ast(ast(scoped("schweiß", "title"))).params == ["%schweiß%"]


def test_a_content_term_goes_to_the_ladder_and_switches_the_filename_rung_off():
    compiled = compile_ast(ast(scoped("zugversuch", "content")))
    assert compiled.sql == "" and compiled.text == "zugversuch"
    assert compiled.content_only is True
    # Without the scope the filename rung stays on — that is the default search.
    assert compile_ast(ast(text("zugversuch"))).content_only is False


def test_a_negated_content_term_stays_an_exclusion():
    compiled = compile_ast(ast({"kind": "and", "children": [
        text("zugversuch"), {"kind": "not", "child": scoped("laser", "content")}]}))
    assert compiled.exclude == ["laser"] and compiled.content_only is False
    assert compiled.text == "zugversuch"


def test_an_exclusion_without_a_search_word_becomes_sql():
    # There is no rung for the ladder to gate, and `() NOT (laser)` is an FTS
    # syntax error, not an empty result — the query used to end in a 500.
    compiled = compile_ast(ast({"kind": "not", "child": text("laser")}))
    assert compiled.exclude == [] and compiled.text == ""
    assert compiled.sql == (" AND NOT EXISTS (SELECT 1 FROM items_fts"
                            " JOIN item_text ix ON ix.id = items_fts.rowid"
                            " WHERE ix.file_id = d.id"
                            " AND ix.file_version = d.content_version"
                            " AND items_fts MATCH ?)")
    assert compiled.params == ['"laser"'] and "exclude_only" in compiled.notes


def test_a_filter_with_only_an_exclusion_keeps_both_halves():
    compiled = compile_ast(ast({"kind": "and", "children": [
        flt("doc_type", ":", "Bericht"), {"kind": "not", "child": text("riss")}]}))
    assert compiled.sql.startswith(" AND EXISTS (SELECT 1 FROM"
                                   " file_field_values v")
    assert "NOT EXISTS" in compiled.sql
    assert compiled.params == ["doc_type", "Bericht", '"riss"']


def test_a_regex_becomes_a_scan_over_the_projected_text():
    """Over `item_text`, not `pages`: the gate and the scan behind it have to
    read the same text, or a report qualifies here and then shows no find.
    Scoped to the current generation, to the part types and past what an
    operator has switched off, like every other retrieval path — all of it out
    of `shared.scope_sql`, so a rung cannot be scoped one way while the rest of
    the ladder is scoped another. The type list rides in the parameters."""
    compiled = compile_ast(ast(scoped("1\\.4\\d{3}", mode="regex")))
    assert compiled.sql == (" AND EXISTS (SELECT 1 FROM item_text ix"
                            " WHERE ix.file_id = d.id"
                            " AND ix.file_version = d.content_version"
                            " AND ix.item_type IN (?)"
                            " AND NOT EXISTS (SELECT 1 FROM item_exclusions x"
                            " WHERE x.item_type = ix.item_type"
                            " AND x.item_id = ix.item_id"
                            " AND x.step_key = ix.step_key"
                            " AND x.channel = 'text')"
                            " AND ix.text REGEXP ?)")
    assert compiled.params == ["mpa/page", "1\\.4\\d{3}"]
    assert compiled.text == "" and "regex_scan" in compiled.notes


def test_a_regex_can_be_scoped_to_the_title():
    compiled = compile_ast(ast(scoped("MPA[- ]?\\d+", "title", "regex")))
    assert "REGEXP ?" in compiled.sql and "d.filename" in compiled.sql
    # …and then it must not claim to have scanned the page text.
    assert compiled.notes == ["regex_title"]


def test_a_negated_regex_is_a_hard_gate():
    compiled = compile_ast(ast({"kind": "not",
                                "child": scoped("entwurf", mode="regex")}))
    assert compiled.sql.startswith(" AND NOT (EXISTS")


def test_a_broken_or_oversized_regex_is_refused():
    with pytest.raises(QueryError):
        compile_ast(ast(scoped("rechnung(", mode="regex")))
    with pytest.raises(QueryError):
        compile_ast(ast(scoped("a" * 201, mode="regex")))


def test_an_unknown_mode_or_scope_is_refused():
    with pytest.raises(QueryError):
        compile_ast(ast(scoped("x", mode="sql")))
    with pytest.raises(QueryError):
        compile_ast(ast(scoped("x", "passwort")))


def test_a_regex_runs_against_the_real_index():
    """The one test that proves the REGEXP function is actually registered:
    without it SQLite raises "no such function", and the whole feature would be
    a 500 in production."""
    from backend.data.store import db_sqlite

    if not db_sqlite.DB_PATH.exists():
        pytest.skip("kein Index vorhanden")
    conn = db_sqlite.connect()
    try:
        compiled = compile_ast(ast(scoped("1\\.4[0-9]{3}", mode="regex")))
        # No join any more: the compiled clause reaches every attribute
        # through `file_field_values` on its own. It used to need
        # `doc_meta_active` beside `files` because four of the six filters
        # selected columns out of it (gone).
        sql = "SELECT COUNT(*) FROM files d WHERE 1=1" + compiled.sql
        assert conn.execute(sql, compiled.params).fetchone()[0] >= 0
    finally:
        conn.close()


# --- literal by default, tolerant on request ---------------------------------
#
# The plain search field rewrites what it is given (spelling variants, DE/EN
# synonyms, material equivalence, typo correction). The query language does not:
# whoever writes it means it. `wort~` is how the tolerance is asked for.


def test_the_query_language_does_not_ask_for_the_rewriting():
    assert compile_ast(ast(text("zugversuch"))).expand is False
    assert compile_ast(ast(scoped("zugversuch", "content"))).expand is False


def test_a_tilde_term_switches_the_rewriting_back_on():
    compiled = compile_ast(ast(text("zugversuch", "fuzzy")))
    assert compiled.expand is True
    # And it says that this holds for the whole query, not just that word.
    hints = compiled.hints("de")
    assert hints and "ganze Abfrage" in hints[0]


def test_a_negated_tilde_term_does_not_widen_the_positive_side():
    compiled = compile_ast(ast({"kind": "and", "children": [
        text("zugversuch"), {"kind": "not", "child": text("laser", "fuzzy")}]}))
    assert compiled.expand is False


def test_the_strict_ladder_stops_after_the_exact_rung():
    """The rung trace is the contract with the UI's decision tree: in strict
    mode the variant rungs must be visibly SKIPPED, not silently absent."""
    from backend.data.search import shared
    from backend.data.search.adapters import sqlite as adapter
    from backend.data.store import db_sqlite

    if not db_sqlite.DB_PATH.exists():
        pytest.skip("kein Index vorhanden")
    conn = db_sqlite.connect()
    try:
        _, hints, ladder, _ = shared.run_ladder(
            adapter, conn, "zugversuch", limit=5, strict=True)
        nodes = {step["node"]: step for step in ladder}
        for node in ("variants", "and", "or"):
            assert nodes[node]["status"] == "skipped"
            assert "Suchsprache" in nodes[node]["reason"]
        # …and none of the "expanded search" hints reaches the user.
        assert not any("Erweiterte Suche" in h for h in hints)
        assert not any("Synonyme" in h for h in hints)

        # Without strict the same query is rewritten — that is the plain field.
        _, _, loose, _ = shared.run_ladder(adapter, conn, "zugversuch", limit=5)
        assert {s["node"] for s in loose} >= {"variants"}
        assert next(s for s in loose if s["node"] == "variants")["status"] == "done"
    finally:
        conn.close()


def test_strict_still_drops_filler_words_and_says_so():
    """Stopword removal stays on in strict mode: it drops filler, not meaning,
    and it names what it dropped. Switching it off would turn a question typed
    into the query language into a silent zero-result."""
    from backend.data.search import shared
    from backend.data.search.adapters import sqlite as adapter
    from backend.data.store import db_sqlite

    if not db_sqlite.DB_PATH.exists():
        pytest.skip("kein Index vorhanden")
    conn = db_sqlite.connect()
    try:
        _, hints, ladder, resolved = shared.run_ladder(
            adapter, conn, "welche berichte zugversuch", limit=5, strict=True)
        assert any(s["node"] == "stopwords" for s in ladder)
        assert any("welche" in h for h in hints)
        # …and the words the user meant are all still in the query.
        assert "berichte" in resolved and "zugversuch" in resolved
    finally:
        conn.close()
