# mpa-corpus-pipeline

Turns PDF reports into a searchable, embedded corpus: OCR, page transcription
by VLM, figure and table detection including description, metadata
extraction, document graph and four vector channels — as a graph of steps,
not as a fixed chain.

## The fingerprint

Every node gets

    step_key = sha256(kind, output-relevant parameters, step_keys of the predecessors)

and every derived row carries the `step_key` of the node that produced it.
Everything else follows from that: two pipelines that share a step share its
result. A changed prompt produces a NEW step — the old results remain, going
back costs nothing. Moving a node, renaming it or changing its batch size
costs nothing either, because these parameters do not affect the output.

Open work is **derived**, not written into a queue: open is whatever has no
result row for this step yet. A crash therefore loses at most the slice that
was running.

## What the package needs from the host application

Everything external comes through protocols in `mpa_corpus.ports` and is
passed in once:

```python
from mpa_corpus import runtime
from mpa_corpus.store import SqliteStore

store = SqliteStore("korpus.db")
store.ensure_schema()
runtime.configure(runtime.Runtime(
    store=store, blobs=my_blobs, chat=my_chat, embed=my_embedder,
    settings=my_settings, tracer=my_tracing, config=EngineConfig(...)))
```

`Store` is a port like the others — with the difference that the package
ships its adapter. The derivation is a query: "what is still open for this
step" is ONE SQL statement over `documents`, `pages`, `figures` and
`step_results`, including branch, scope and unit filters. That is exactly what
makes the scheduler cheap; broken up into row-by-row protocol calls, the
property would be gone.

A host application with its own schema implements `Store` itself. A host
application without a schema takes `schema_sqlite.sql` from the package.

## Getting started

```python
from mpa_corpus import graph, work
from mpa_corpus.testing import demo_graph, seed_document

conn = store.connect()
nodes, edges = demo_graph()
p = graph.create(conn, "Standard", nodes, edges)
seed_document(conn)
schritt = next(n for n in p["nodes"] if n["node_id"] == "transcribe")
print(work.pending_count(conn, p, schritt))   # 2 pages waiting
```

`mpa_corpus.testing` provides example graphs and seed helpers — with them you
can check your own wiring without touching a model.

## Tests

```
uv run pytest -c pyproject.toml python/corpus-pipeline/tests    # only the engine
uv run pytest                                                   # every suite of the workspace
```

Both from the repository root. `-c pyproject.toml` keeps the workspace's test
configuration: without it pytest picks this package's own `pyproject.toml`,
which does not put the repository root on the path, and the tests that import
`tools.export_pipeline` fail.

`tests/test_step_contract.py` freezes the fingerprint of every node kind: a
changed prompt, a changed default or a changed hash rule re-keys existing
results — the rows remain, the queries look under new keys, and the corpus
reads as empty without an error arising anywhere. The test makes exactly that
visible.
