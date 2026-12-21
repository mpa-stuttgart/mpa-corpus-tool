"""Full-text search over the report index (BM25).

Public surface of the search package -- used by backend, agent, RAG, benchmark
and the CLI (python -m backend.data.search "…"):
  search_pages()           direct BM25 search (user input)
  search_pages_tolerant()  the search ladder (stopwords, variants, synonyms, …)
  search_pages_ladder()    like tolerant, but also returns the resolved query
                           (for the pagination cursor)
  search_prepared()        run a resolved query with order + offset (cursor pages)
  list_documents()         document level by metadata filters (order + offset)
  snippet_hits()           marked found terms of a snippet
  encode_cursor/decode_cursor, order constants  pagination building blocks
  STOPWORDS, _filter_sql   backend-neutral building blocks (rag/embeddings)

Structure:
  shared.py             backend-neutral logic + the one search ladder (run_ladder)
  registry.py           selects the adapter by MPA_DB_BACKEND
  adapters/sqlite.py    FTS5 primitives
  adapters/postgres.py  pg_textsearch primitives
"""
from __future__ import annotations

from mpa_corpus.spelling import spell

from . import shared
from .registry import get_adapter
from .shared import (  # noqa: F401
    DEFAULT_SEARCH_ORDER, FIELD_ORDER, HOST_ORDERS, STOPWORDS,
    decode_cursor, default_list_order, encode_cursor, list_documents,
    list_orders, search_orders, snippet_hits, _filter_sql)


def search_pages(conn, query, limit=10, any_term=False, filters=None):
    """Direct BM25 search of the active backend (user input)."""
    return get_adapter().search_pages(conn, spell(query), limit, any_term,
                                      filters)


def search_pages_ladder(conn, query, limit=10, filters=None,
                        order=DEFAULT_SEARCH_ORDER, lang=shared.DEFAULT_LANG,
                        exclude=None, no_file_hits=False, strict=False):
    """The search ladder of the active backend, full 4-tuple:
    (hits, hints, trace, resolved_query). The resolved query feeds the
    pagination cursor. `exclude` holds full-text terms that must not occur
    (negated terms of the advanced search, backend.data.search.lang);
    `no_file_hits` drops the filename rung, for a query scoped to the page text
    (`inhalt:`); `strict` stops after the exact rung, without rewriting the
    terms (the query language's default)."""
    return shared.run_ladder(get_adapter(), conn, query, limit, filters,
                             order=order, lang=lang, exclude=exclude,
                             no_file_hits=no_file_hits, strict=strict)


def search_pages_tolerant(conn, query, limit=10, filters=None,
                          order=DEFAULT_SEARCH_ORDER, lang=shared.DEFAULT_LANG):
    """The search ladder of the active backend (trace, hints, hits) -- the
    classic 3-tuple for RAG/agent, which do not paginate."""
    hits, hints, ladder, _ = shared.run_ladder(
        get_adapter(), conn, query, limit, filters, order=order, lang=lang)
    return hits, hints, ladder


def search_prepared(conn, resolved_query, limit=10, filters=None,
                    order=DEFAULT_SEARCH_ORDER, offset=0):
    """Run an already-resolved full-text query (from a cursor) with order and
    offset -- the page-2+ path, no ladder recomputation."""
    return get_adapter().run_prepared(conn, resolved_query, limit, filters,
                                      order=order, offset=offset)


