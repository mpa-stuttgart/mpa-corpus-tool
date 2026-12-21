"""The corpus pipeline: PDFs in, a searchable and embedded corpus out.

What this package is:

  * `nodes` — the catalogue of step kinds: ports, parameters, which parameters
    change the output, how "done" is recognised for one item,
  * `graph` — pipelines, their nodes and edges, and the STEP FINGERPRINT that
    holds the whole design up: `step_key = sha256(kind, output-affecting
    params, predecessors' keys)`. Every derived row carries the key of the node
    that made it, so two pipelines sharing a step share its results, an edit
    makes a new step instead of destroying the old one, and moving a node on a
    canvas costs nothing,
  * `work` — the derivation: what is still open for a step, as a query over the
    corpus rather than a queue. Idempotent, resumable, no broker,
  * `runner` and `executors` — one thin executor per node kind, over OCR, page
    transcription, figure detection and description, metadata extraction, the
    document graph and the embeddings,
  * `runs` and `scheduler` — the run ledger, and the loop that picks the next
    STEP (not the next item, which would switch models per item and never
    finish on a shared GPU).

What it is not: a database, a file store, a model endpoint, a tracing backend.
Those are `ports`, and a host hands them over once through `runtime.configure`.
The SQL adapter for the corpus schema ships along (`store`), because the
derivation is a query.
"""
