"""The filter surface is a DECLARATION, and both ends read the same one.

Until 2026-08-29 the six filters of the MPA's corpus were written into the
engine (`mpa_corpus.fields`), into the extraction prompt, into the search
ladder, into `lang.FIELDS`, into `/api/filters`, into `registry.ts`, into
`FilterState` and into the agent's tool schema. Eight places, all agreeing by
hand, and every one of them a claim by the SOFTWARE about what a report is.

A field is declared by the step that states it now, and everything above reads
that declaration. This module is the guard on the two seams where a copy could
still creep back in:

  * the JS fixture that stands in for a seeded corpus in the query-language
    tests (`js/app/src/lib/query/testCorpus.ts`). It is not generated — a
    browser test must not need a database — so it can drift, and a drift there
    is a suite that passes against a corpus nobody has.
  * the shape `/api/filters` publishes, against what the compiler accepts.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from mpa_corpus import fields, graph as pipelines

FIXTURE = (Path(__file__).resolve().parents[3]
           / "js/app/src/lib/query/testCorpus.ts")


def _seed_catalog() -> dict[str, fields.Field]:
    """The fields a freshly seeded MPA pipeline declares."""
    return fields.catalog({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": [dict(f) for f in pipelines._SEED_FIELDS]}}],
        "edges": [],
    })


def _fixture_text() -> str:
    """The browser fixture, read as what it is.

    `encoding="utf-8"` and not the default: `read_text()` without one takes
    the locale's preferred encoding, which on a German Windows is cp1252 — so
    every name in here with an umlaut came back mojibake and "Prüfdatum" was
    reported missing from a file that says it (2026-09-02). The repository is
    UTF-8 everywhere; the platform's guess about it is not interesting.
    """
    if not FIXTURE.exists():          # a checkout without the JS side
        pytest.skip("js/app is not present")
    return FIXTURE.read_text(encoding="utf-8")


def _fixture_ids() -> list[str]:
    """The field ids the browser fixture declares, in order."""
    return re.findall(r'^\s{8}id: "([^"]+)",$', _fixture_text(), re.M)


def test_the_browser_fixture_is_the_corpus_the_seed_draws():
    """Same fields, same names. A test that writes `verfahren:FSW` has to be
    writing about a corpus somebody could actually have."""
    declared = _seed_catalog()
    queryable = {f.id for f in declared.values() if not f.column or f.facet}
    assert set(_fixture_ids()) == queryable

    text = _fixture_text()
    for field_id in _fixture_ids():
        f = declared[field_id]
        for locale, name in f.name.items():
            assert f'"{locale}": "{name}"' in text or f'de: "{name}"' in text, (
                f"{field_id}: the fixture does not call it {name!r} in {locale}")


def test_a_declared_type_reaches_the_query_language():
    """The one mapping between the two vocabularies — a field's semantic type
    and the query language's. An unmapped type would silently answer as free
    text, so a range over it would stop working with nothing said."""
    from backend.data.search import lang

    catalog = fields.json({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": [{"id": f"f_{kind}", "type": kind}
                                         for kind in fields.FIELD_TYPES]}}],
        "edges": []})
    registry = lang.registry(catalog)
    for kind in fields.FIELD_TYPES:
        assert f"f_{kind}" in registry, kind
    assert registry["f_int"]["ops"] == {":", ":>", ":>=", ":<", ":<=", ".."}
    assert registry["f_multi"]["multi"] is True
    assert registry["f_date"]["type"] == "text"


def test_the_agent_is_offered_the_declared_facets(db):
    """The model's filter arguments are the badges, from the same list. They
    were eight hand-written properties carrying the MPA's vocabulary in their
    descriptions, so a deployment's own fact was reachable by every surface
    except the one that does the research."""
    from backend.services.agentgraph import tools

    conn = db.connect()
    args = tools._filter_args(conn, fields.json({
        "nodes": [{"node_id": "attributes", "kind": "store.attributes",
                   "params": {"fields": [dict(f)
                                         for f in pipelines._SEED_FIELDS]}}],
        "edges": []}))
    conn.close()
    # A comparable field contributes its two ends, everything else itself.
    assert {"customer", "material_group", "process", "standard",
            "year_from", "year_to"} <= set(args)
    # And nothing that is not a facet: `material` and `topic` are reachable
    # through the query language and are not worth an argument in a schema the
    # model re-reads every round.
    assert {"material", "topic", "year"}.isdisjoint(args)
    assert json.dumps(args)   # serialisable as a tool schema
