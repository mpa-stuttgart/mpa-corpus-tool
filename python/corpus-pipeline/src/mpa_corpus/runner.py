"""Executing one step on a batch of items.

Each node kind has an executor here. They are deliberately thin: the actual work
(rendering, detection, prompts, embedding) stays in the service modules that
have always done it — `figures`, `metadata`, `embeddings` —
and the executor only supplies the node's parameters, reads the right upstream
version and writes the result under the node's `step_key`.

Two rules hold for all of them:

  * **Read your own predecessor, not the projection.** A description is grounded
    in the page text of the text version this node hangs off, not in whatever
    `pages.text` currently shows. Otherwise switching the projection would
    silently change what an already-computed step was based on.
  * **Write under your own step_key.** That is what makes a second pipeline free
    when it shares a step, and what makes an edit non-destructive.

Executors take a LIST of items and return {item_id: outcome port}. Most of them
loop internally; the embedding steps genuinely batch (one /api/embed call for
16 texts), and the scheduler exploits that by draining a step in slices while
its model is loaded.
"""
from __future__ import annotations

import json
import logging
import re
import time
from contextlib import closing

from mpa_corpus import content, cpu, exclusions, holdings, usage
from mpa_corpus import nodes as node_types
from mpa_corpus import model_tags
from mpa_corpus import projection, statements
from mpa_corpus import work
from mpa_corpus.parallel import compute, workers_for
from mpa_corpus.spelling import spell

_log = logging.getLogger("mpa_corpus.runner")


class NotReady(RuntimeError):
    """The slice found nothing to work ON yet — a scheduler-level condition,
    not a failure of the step and not of any item in it.

    A step can be offered work its INPUT is not finished with. `work.pending`
    settles a report when every one of its parts has settled, and a part
    settles at the step that divides or transcribes it — while the text
    `llm.extract` reads is the one a step further down the branch PUBLISHES.
    Between those two moments the report is pending and there is nothing to
    read, and `extract_one` has always said so in as many words ("no text
    yet").

    What it said it to was a `RuntimeError`, which the guard counted, which
    after three raised, which the scheduler read as a failing step. So a step
    that was merely EARLY climbed the same ladder as one pointed at a model
    the deployment does not serve — 60s, 300s, 900s, half an hour, and half an
    hour from then on. Watched on the deployed instance on 2026-09-08:
    `llm.extract` retrying every thirty minutes for six hours against a text
    layer that was never coming, because the OCR step that would have made it
    was aborting on a thread race.

    Raised instead when a slice produced nothing AND everything in it was
    waiting. The scheduler holds it briefly, blames nobody, and does not let
    the wait grow — see `scheduler._hold_after_failure`. Nothing is charged to
    an item: waiting is not an attempt, and an item that waits three times must
    not end up settled as an error.
    """


_EXECUTORS: dict = {}


def _executor(kind: str):
    def deco(fn):
        _EXECUTORS[kind] = fn
        return fn
    return deco


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


#: `Ctx.record`'s default: the row's CPU is what the slice spent since the
#: previous one.
MEASURED = object()


class Ctx:
    """What an executor needs to know about where it sits in the graph."""

    def __init__(self, conn, pipeline: dict, node: dict, on_item=None):
        self.conn = conn
        self.pipeline = pipeline
        self.node = node
        self.kind = node["kind"]
        self.key = node["step_key"]
        self.type = node_types.get(self.kind)
        # A model TAG resolves here, where the step runs — never in its key,
        # so moving a tag recomputes nothing (`mpa_corpus.model_tags`).
        # `{holdings}` is the opposite: substituted with the text the graph
        # was keyed with and carries (`mpa_corpus.holdings`), so the step
        # computes with what its key says.
        self.params = model_tags.resolve_params(
            self.kind, holdings.fill(self.kind, node["params"],
                                     pipeline.get("holdings") or ""),
            conn)
        self.on_item = on_item
        #: The content type of ONE item of work for this node INSTANCE.
        #:
        #: Not `self.type.input_type`, which is what the kind declared and is
        #: `ANY_VISUAL` for the whole vision family — a facet, not a type. What
        #: an item actually is comes from the topology, so two describe nodes
        #: in one pipeline can be working on crops and on photographs at the
        #: same time, under different fingerprints, without either knowing the
        #: other exists.
        self.item_type = work.item_type(pipeline, node)
        #: What `step_results.target_kind` holds for those items. Derived from
        #: the content type rather than spelled at every call site: the three
        #: built-ins carry words older than the type system ('document' for
        #: mpa/file), and a plugin type carries its own id.
        self.target_kind = content.target_kind(self.item_type)
        #: The CPU this slice spent since its last row (`mpa_corpus.cpu`).
        self.cpu = cpu.Meter()

    def working_on(self, item_id: int, filename: str | None = None,
                   place: str | None = None,
                   doc_id: int | None = None) -> None:
        """Announce the item that is going into the model NOW.

        A step that takes twenty seconds per figure spends its whole slice
        looking identical from the outside; the page can say how many are done
        but not what is on the table. With this it can — report, page, crop —
        and it is also the only way to see WHICH document a step is hanging on
        when one item takes minutes. The rows the executors loop over carry the
        document already, so this costs no query.

        `doc_id` is what the runs page needs to OPEN it. The name alone was
        enough while a file was addressed by name; it is not an address in a
        tree, where two projects may each hold a `Bericht.pdf`.

        `place` is WHERE in the file, in words, and it is a string because the
        type that owns the address renders it (`content.render_locator`). It
        was `page_no: int` until 2026-08-25 — a field the core read out of
        somebody else's locator by name, which every consumer then had to put
        the word "page" in front of. That word is wrong for a sheet and absent
        for a picture that is a whole file.

        A no-op without a listener: the dry run and the tests pass none."""
        if self.on_item is None:
            return
        self.on_item({
            "target_id": int(item_id),
            "doc_id": int(doc_id) if doc_id is not None else None,
            "filename": filename,
            "place": place or "",
            # The runs page shows a picture beside the card when there is one
            # to show. WHICH types have one is the type's own declaration, and
            # the card addresses it through the one door for the picture of an
            # item — so a crop, a page and a plugin's photograph are the same
            # case. It named `mpa/figure` and nothing else, which is what a
            # corpus with one kind of picture looks like from the runs page.
            "item_type": self.item_type,
            "figure_id": (int(item_id) if content.is_visual(self.item_type)
                          else None),
        })

    # -- graph lookups --------------------------------------------------------
    def _upstream(self, node_id: str) -> list[str]:
        return [e["from_node"] for e in self.pipeline["edges"]
                if e["to_node"] == node_id]

    def _find_up(self, predicate) -> dict | None:
        """Nearest predecessor satisfying `predicate` (breadth-first upwards)."""
        seen, queue = set(), list(self._upstream(self.node["node_id"]))
        while queue:
            node_id = queue.pop(0)
            if node_id in seen:
                continue
            seen.add(node_id)
            n = next((x for x in self.pipeline["nodes"]
                      if x["node_id"] == node_id), None)
            if n is None:
                continue
            if predicate(n):
                return n
            queue.extend(self._upstream(node_id))
        return None

    def statement_step(self) -> str | None:
        """step_key of the text this node reads — the nearest upstream step
        that offers one. What a review builds on and what a metadata step
        reads.

        There were two of these, `text_step` walking the graph itself for a
        `W_TEXT` producer and `description_step` walking it for a
        `C_STATEMENT` completion, and they were the same walk over the same
        edges looking for the same thing under two names."""
        steps = self.statement_steps()
        return steps[0] if steps else None

    def statement_steps(self) -> list[str]:
        """The statement-bearing steps upstream, nearest first — the
        precedence the projection and the embedding resolve a figure's
        text of record with (`work.statement_steps`: human decision before
        quality analysis before first interpretation, and on the text spine the
        OCR pass before the text layer; the crosscheck's probe is never one of
        them, because its node declares `W_STATEMENT` and not `W_TEXT`)."""
        return work.statement_steps(self.pipeline, self.node["node_id"])

    def pipeline_is_active(self, file_id: int | None = None) -> bool:
        """Whether this step writes the LIVE state — the projected rows that
        belong to no step, the five columns on `files`, a rendition marked
        `live`. Everything else it writes is under its own key and is nobody
        else's business.

        The ADOPTED RUN, not merely the primary pipeline, since 0059: a
        pipeline has more than one version of itself now, so "my pipeline is
        primary" is true of every run of it at once — two of them would take
        the live columns off each other every slice, and the scheduler counts
        that work as pending for only one of them (`_candidates` asks the same
        question and would never offer the other one the work it kept
        redoing).

        Without a run — a dry run, a direct call, a test — the old rule stands:
        a graph that is not attached to a run cannot be the adopted one, and
        the primary pipeline is the closest true answer.

        Per domain (`mpa_corpus.domains`, 2026-10-15): the adopted run of the
        pipeline's domain, and with `file_id` only for a file of a project the
        domain holds — a project shared into it is computed for its data state
        and stays live in its own.
        """
        if not self._live_in_domain():
            return False
        if file_id is None:
            return True
        from mpa_corpus import domains
        return domains.owns_file(self.conn, self.pipeline, int(file_id))

    def _live_in_domain(self) -> bool:
        from mpa_corpus import domains, runs
        from mpa_corpus import graph as pipelines
        domain = domains.of_graph(self.pipeline)
        run_id = self.pipeline.get("run_id")
        if run_id is not None:
            adopted = runs.used_id(self.conn, domain)
            if adopted is not None:
                return int(adopted) == int(run_id)
        return pipelines.primary_id(self.conn, domain) \
            == int(self.pipeline.get("id") or 0)

    def publisher(self, type_id: str) -> str:
        """The step this branch's projection of `type_id` is written under.

        What a maker projects, it projects on behalf of that step — see
        `work.projection_step`. Empty when the graph has no projection for the
        type, which is a row no pipeline claims and every one of them reads."""
        return work.projection_step(self.pipeline, type_id)

    # -- helpers --------------------------------------------------------------
    def item_text(self, type_id: str, item_id: int) -> str:
        """The text of one item, as THIS branch reads it: the nearest upstream
        step that has one, else what the corpus publishes.

        The TYPE is a parameter and not `self.item_type`, because the two are
        not the same question. A step that grounds a crop in the page it was
        cut from is working on crops and asking about a page — reading the
        page's text under the crop's type found nothing where the tables are
        narrow and, where they are general, found whatever item shared the
        number.
        """
        text = statements.of_record(self.conn, type_id, item_id,
                                    self.statement_steps())
        if text:
            return text
        row = self.conn.execute(
            "SELECT text FROM item_text WHERE item_type = ? AND item_id = ?"
            " AND step_key = ?",
            (type_id, item_id, self.publisher(type_id))).fetchone()
        return (row["text"] if row else "") or ""

    def record(self, target_kind: str, target_id: int, outcome: str,
               detail: dict | None = None, ms: int | None = None,
               cpu_ms: int | None | object = MEASURED) -> None:
        """Settle one item. `cpu_ms` is what the row says the item cost in
        CPU milliseconds: by default what this slice spent since its previous
        row (`mpa_corpus.cpu`), else the number given, None for unknown.
        Measured, never keyed: nothing hashed reads it."""
        if cpu_ms is MEASURED:
            cpu_ms = self.cpu.take()
        self.conn.execute(
            """INSERT OR REPLACE INTO step_results (step_key, target_kind,
                   target_id, outcome, detail, ms, cpu_ms, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (self.key, target_kind, target_id, outcome,
             json.dumps(detail, ensure_ascii=False) if detail else None,
             ms, cpu_ms, _now()))


def run(conn, pipeline: dict, node: dict, item_ids: list[int],
        on_item=None) -> dict[int, str]:
    """Execute one step on a batch. Returns {item_id: outcome}; raises on a
    failure the scheduler should back off from (a dead LLM, not a bad page).

    `on_item` is called with the item about to go into the model — that is what
    lets the runs page name the document a step is working on, and the one it is
    hanging on."""
    ctx = Ctx(conn, pipeline, node, on_item=on_item)
    fn = _EXECUTORS.get(node["kind"])
    own = fn is not None
    if fn is None:
        # A kind that came from a manifest has no executor here — its code is
        # in the plugin, and one module stands in for all of them.
        from mpa_corpus.executors import remote

        if remote.is_remote(node["kind"]):
            fn = remote.run
        else:
            raise NotImplementedError(f"no executor for {node['kind']}")
    # Counted from here, on this thread; pool calls deposit into it. What no
    # row took goes to the slice as a whole (`usage.leftover`); a plugin's
    # rows carry its own part, which the meter never sees.
    ctx.cpu = cpu.Meter()
    with cpu.metering(ctx.cpu):
        try:
            if ctx.type is not None and ctx.type.answers_the_bytes:
                return _with_copies(ctx, fn, item_ids)
            return fn(ctx, item_ids)
        finally:
            usage.leftover(ctx.cpu.take(), whole=own)


def _with_copies(ctx: Ctx, fn, item_ids: list[int]) -> dict[int, str]:
    """Run a step that answers the bytes (`NodeType.answers_the_bytes`):
    an item whose twin in a copy of its file has an answer at this step gets
    that answer recalled, two copies in the slice are computed once, and
    only the rest goes to the executor (`mpa_corpus.copies`)."""
    from mpa_corpus import copies
    from mpa_corpus.executors import remote

    plan = copies.plan(ctx.conn, ctx.key, ctx.item_type, ctx.target_kind,
                       list(item_ids))
    out: dict[int, str] = {}
    rest = list(plan.rest)
    for item_id, (twin, twin_file) in plan.twins.items():
        outcome = remote.recall(ctx, item_id, twin, twin_file)
        if outcome is None:
            rest.append(item_id)
        else:
            out[item_id] = outcome
    if rest:
        try:
            out.update(fn(ctx, rest))
        except NotReady:
            if not out:
                raise
    files = copies.files_of(ctx.conn, ctx.item_type, sorted(set(
        plan.later.values())))
    for item_id, first in plan.later.items():
        outcome = (remote.recall(ctx, item_id, first, files[first])
                   if first in out and first in files else None)
        if outcome is not None:
            out[item_id] = outcome
    recalled = len(out) - sum(1 for i in rest if i in out)
    if recalled:
        _log.info("%s: %d of %d item(s) recalled from copies of their files",
                  ctx.kind, recalled, len(item_ids))
    return out


# --- Page text ----------------------------------------------------------------

def _parts_of(ctx: Ctx, file_id: int, type_id: str = "") -> list[int]:
    """The part ids of one file's CURRENT generation, in document order.

    Ordered by `items.ordinal`, which is the host's own position and the one
    thing that is an order for every kind of part. This was `_pages_of` and
    returned {page number -> id}, read out of the locator — the last place the
    engine took a page key out of an address it does not own, and it was here
    because the document assembly reported page NUMBERS that a retrieval hit
    was later resolved back through. It reports item ids now (inventory item 6),
    so there is nothing left to count.

    Two generations of a file stand side by side while the newer one is being
    derived (`mpa_corpus.retention`), so a step that goes looking for the parts
    of a report has to say which bytes it means. It means the ones it just
    read.
    """
    type_id = type_id or content.PAGE
    return [int(r["id"]) for r in ctx.conn.execute(
        "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id"
        " WHERE i.file_id = ? AND i.type = ? AND i.file_version = f.content_version"
        " ORDER BY i.ordinal", (file_id, type_id))]


def _write_page_text(ctx: Ctx, page_id: int, text: str) -> None:
    """One candidate reading of an item — a page, a sheet, the single unit a
    picture is. Where it lands is the type's own declaration
    (`content.DerivedStorage`)."""
    statements.put_reading(ctx.conn, ctx.item_type, page_id, ctx.key, text)


@_executor("store.item")
def _run_store_item(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    """Publish an item and embed what was published — the two halves of saying
    "this is what the corpus holds about this thing".

    The text of record follows the path the item actually took, nearest first:
    a human decision beats the quality analysis beats the first interpretation;
    an OCR pass beats the text layer it was routed away from. The crosscheck's
    probe is never among them, because its node declares `W_STATEMENT` and not
    `W_TEXT`.

    What the MAKER knew — a caption, a table's exact cell text — sits beside it
    in `item_text.label` and is not touched here: a description does not
    replace a caption, which is why the projection has two columns and not one.

    Only what actually differs is written, so activating a pipeline that shares
    its upstream costs nothing.

    Under THIS step's key, beside whatever the other pipelines publish. It is
    the same row a maker wrote when it first saw the item — a divider projects
    on behalf of the step that owes the row (`Ctx.publisher`), so a part is a
    search hit from the moment it exists and this step corrects it rather than
    adding a second one next to it.

    **And the vector is written from the same string, in the same slice, under
    the same key.** It was `embed.items`, a node of its own that resolved the
    text a second time through the same precedence and stored it under a key
    nothing related to the published row — so "which text is this vector of"
    was a question the corpus could not answer, and a trace view had to
    rebuild the string a third time to show a person what went in. Merged, the
    vector and the text it is a vector OF are two columns of one step.

    Ordered: publish first, embed second. A vector is of what the corpus says,
    so embedding before the projection has settled would vectorise the
    previous answer for exactly one slice — invisible, and wrong until the
    next edit happens to touch the item again.
    """
    steps = ctx.statement_steps()
    if not steps:
        return {}
    from mpa_corpus import embed as embeddings, runtime

    started = time.monotonic()
    unit = ctx.item_type
    out: dict[int, str] = {}
    merged = work.merges(ctx.pipeline)
    items = _items_for_projection(ctx, item_ids)
    enabled = bool(ctx.params.get("embed"))
    admitted = (work.gate_open(ctx.conn, ctx.pipeline, ctx.node, unit,
                              [r["id"] for r in items], channel=exclusions.VECTOR)
                if enabled else set())
    batch = max(int(ctx.params["batch"]), runtime.config().embedding_batch_size)
    minimum = max(1, int(ctx.params.get("min_chars") or 0))
    maximum = int(ctx.params["max_chars"])
    timing = {"prepare": 0.0, "model": 0.0, "write": 0.0, "calls": 0}
    from mpa_corpus import copies
    twins = copies.item_twins(ctx.conn, unit, sorted(admitted)) if admitted else {}

    def prepare():
        for offset in range(0, len(items), batch if enabled else 400):
            began = time.monotonic()
            chunk = items[offset:offset + (batch if enabled else 400)]
            ids = [r["id"] for r in chunk]
            origins = statements.origins_of(ctx.conn, unit, ids, steps, merged)
            standing = projection.current_rows(ctx.conn, unit, ids, ctx.key)
            changed, touched_files = [], set()
            rows, texts = [], []
            for item in chunk:
                wanted, said_by = origins[item["id"]]
                existing = standing.get(item["id"])
                if projection.put_item_text(
                        ctx.conn, unit, item["id"], item["file_id"], wanted,
                        ordinal=item["ordinal"] or 0,
                        locator=projection.decode_locator(item["locator"]),
                        file_version=item["file_version"] or 1, step_key=ctx.key,
                        source_step=said_by or None, existing_row=existing):
                    touched_files.add(item["file_id"])
                    changed.append(item["id"])
                out[item["id"]] = "out"
                if item["id"] not in admitted:
                    continue
                # New rows may inherit a maker's label from another publisher.
                label = ((existing["label"] or "") if existing is not None
                         else _label_of(ctx, unit, item["id"]))
                text = embeddings.item_text(label, wanted)
                if len(text) >= minimum:
                    rows.append(item)
                    texts.append(text[:maximum])
            # A failed or interrupted request must leave no vector of the old
            # text beside the new publication, including behind a closed gate.
            # Nor a refusal of the old text: the new one gets its own chance.
            _drop_vectors(ctx, unit, changed, commit=False)
            _drop_refusals(ctx, changed)
            rows, texts = _vectors_of_copies(ctx, unit, twins, rows, texts)
            projection.rebuild_files(ctx.conn, touched_files, step_key=ctx.key)
            ctx.conn.commit()
            timing["prepare"] += time.monotonic() - began
            if rows:
                first = rows[0]
                ctx.working_on(first["id"], first["filename"],
                               content.render_locator(unit, projection.decode_locator(first["locator"])),
                               first["file_id"])
                yield rows, texts

    if enabled:
        _embed_published(ctx, unit, prepare(), timing)
    else:
        for _ in prepare():
            pass
    _log.info("publication type=%s items=%d prepare_s=%.3f model_calls=%d "
              "model_seconds_sum=%.3f vector_write_s=%.3f wall_s=%.3f",
              unit, len(out), timing["prepare"], timing["calls"], timing["model"],
              timing["write"], time.monotonic() - started)
    return out


def _vectors_of_copies(ctx: Ctx, unit: str, twins: dict[int, int],
                       rows: list, texts: list[str]) -> tuple[list, list[str]]:
    """The rows still to embed, after every one whose twin in a copy of its
    file (`mpa_corpus.copies`) holds a vector of the very string this one
    would embed has that vector written for it. The string and not the
    address decides: a passage's context line names its report, so a copy
    under another name embeds another string and is embedded itself."""
    if not twins:
        return rows, texts
    from mpa_corpus import visuals
    table, id_col = getattr(content.derived(unit), visuals.TEXT_CHANNEL)
    kept, copied = [], []
    for row, text in zip(rows, texts):
        twin = twins.get(row["id"])
        found = (_twin_vector(ctx, unit, table, id_col, twin, text)
                 if twin is not None else None)
        if found is None:
            kept.append((row, text))
        else:
            copied.append((unit, row["id"], ctx.key, found["model"],
                           int(found["dim"]), bytes(found["vector"]), _now()))
    if copied:
        ctx.conn.executemany(
            f"""INSERT OR REPLACE INTO {table} (item_type, {id_col}, step_key,
                    model, dim, vector, embedded_at) VALUES (?,?,?,?,?,?,?)""",
            copied)
        _log.info("%s: %d vector(s) taken from copies of their files",
                  ctx.kind, len(copied))
    return [r for r, _ in kept], [t for _, t in kept]


def _twin_vector(ctx: Ctx, unit: str, table: str, id_col: str, twin: int,
                 text: str):
    """The twin's vector under this step, if it is a vector of `text`."""
    from mpa_corpus import embed as embeddings
    said = ctx.conn.execute(
        "SELECT text, label FROM item_text WHERE item_type = ? AND item_id = ?"
        " AND step_key = ?", (unit, twin, ctx.key)).fetchone()
    if said is None:
        return None
    theirs = embeddings.item_text(said["label"] or "", said["text"] or "")
    if theirs[:int(ctx.params["max_chars"])] != text:
        return None
    row = ctx.conn.execute(
        f"SELECT model, dim, vector FROM {table} WHERE item_type = ?"
        f" AND {id_col} = ? AND step_key = ?",
        (unit, twin, ctx.key)).fetchone()
    if row is None or row["model"] != ctx.params["model"]:
        return None
    return row


def _drop_vectors(ctx: Ctx, unit: str, item_ids: list[int], *, commit: bool = True) -> None:
    """Remove this step's text vectors of these items."""
    if not item_ids:
        return
    from mpa_corpus import visuals
    table, id_col = getattr(content.derived(unit), visuals.TEXT_CHANNEL)
    for start in range(0, len(item_ids), 500):
        chunk = item_ids[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        ctx.conn.execute(
            f"DELETE FROM {table} WHERE item_type = ? AND step_key = ?"
            f" AND {id_col} IN ({marks})", (unit, ctx.key, *chunk))
    if commit:
        ctx.conn.commit()


def _drop_refusals(ctx: Ctx, item_ids: list[int]) -> None:
    """Forget that the embedding service refused these items' texts — the
    only error rows this step writes (`_embed_published`)."""
    for start in range(0, len(item_ids), 500):
        chunk = item_ids[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        ctx.conn.execute(
            "DELETE FROM step_results WHERE step_key = ? AND target_kind = ?"
            f" AND outcome = 'error' AND target_id IN ({marks})",
            (ctx.key, ctx.target_kind, *chunk))


def _embed_published(ctx: Ctx, unit: str, batches, timing: dict) -> None:
    """The vector half of `store.item` — of exactly the text just published.

    `embeddings.item_text` builds the same string as the published-text reader:
    what
    goes into the model is the published text TOGETHER with what the item's
    maker already knew (a caption, a sheet name), and that pairing is one
    function so the trace view cannot show a person a different one.

    An item under `min_chars` is skipped and stays skipped: it is out of scope
    for the vector, not pending for it (`work._kind_scope`). Its text is
    published all the same — that is the whole difference between a threshold
    on this step and the two separate scopes the two nodes had.

    A text the service will not embed is that item's error, not its batch's
    (`embed.embed_each`): the vectors that came back are stored, the refused
    item gets a final `error` row with the service's sentence, which settles
    its vector half (`work._vector_pending_sql`) and shows in the run view,
    and a later change of its text takes the row away again
    (`_drop_refusals`). Only a failure that is not a refusal fails the slice.
    """
    from mpa_corpus import embed as embeddings
    from mpa_corpus import runtime, visuals

    model = ctx.params["model"]

    def ask(batch):
        return embeddings.embed_each(batch[1], model=model,
                                     num_ctx=int(ctx.params["num_ctx"]))

    with closing(compute(batches, ask, workers_for(ctx.kind),
                         buffer=runtime.config().embedding_prefetch)) as results:
        for result in results:
            if result.error:
                raise result.error
            timing["calls"] += 1
            timing["model"] += result.ms / 1000
            began = time.monotonic()
            vectors, refused = result.value
            rows = result.source[0]
            visuals.store_vectors(ctx, unit, visuals.TEXT_CHANNEL,
                                  [(r["id"], v) for r, v in zip(rows, vectors)
                                   if v is not None])
            for index, reason in refused.items():
                item_id = rows[index]["id"]
                _log.warning("item %s at step %s: %s did not embed its text: %s",
                             item_id, ctx.key[:8], model, reason)
                ctx.record(ctx.target_kind, item_id, "error",
                           {"error": f"embedding refused: {reason}"[:300],
                            "model": model}, cpu_ms=None)
            if refused:
                ctx.conn.commit()
            timing["write"] += time.monotonic() - began


def _label_of(ctx: Ctx, unit: str, item_id: int) -> str:
    """What the item's MAKER called it, from the row this step owns."""
    row = ctx.conn.execute(
        "SELECT label FROM item_text WHERE item_type = ? AND item_id = ?"
        " AND step_key = ?", (unit, item_id, ctx.key)).fetchone()
    return (row["label"] if row else "") or ""


def _items_for_projection(ctx: Ctx, item_ids: list[int]) -> list[dict]:
    """The rows the projection needs about its items: where they belong, in
    what order and at what address. Read through the type's declared storage,
    so a type with a table of its own is not a special case here."""
    unit = ctx.item_type
    table, id_col, type_where, type_params = work._from(unit, alias="p")
    file_col = content.storage(unit).file_column or "file_id"
    ph = ",".join("?" for _ in item_ids)
    where = f" AND {type_where}" if type_where else ""
    rows = ctx.conn.execute(
        f"""SELECT p.{id_col} AS id, p.{file_col} AS file_id,
                   p.locator AS locator, p.ordinal AS ordinal,
                   p.file_version AS file_version, d.filename AS filename
            FROM {table} p JOIN files d ON d.id=p.{file_col}
            WHERE p.{id_col} IN ({ph}){where}""",
        (*item_ids, *type_params)).fetchall()
    return [dict(r) for r in rows]


# --- What a file IS, and what is known about it -------------------------------
#
# One reader for the file row, then the deterministic steps over it: which
# branch it goes down, what its name says, what the register says, and which of
# those answers is the live one. What used to happen once, in the importer,
# before any of this existed.

def _file_rows(conn, file_ids: list[int]):
    ph = ",".join("?" for _ in file_ids)
    return conn.execute(
        f"""SELECT id, name, filename, path_in_project, content_type, file_size
            FROM files WHERE id IN ({ph})""", file_ids).fetchall()


@_executor("route.file")
def _run_route_file(ctx: Ctx, file_ids: list[int]) -> dict[int, str]:
    """Which branch a file goes down, decided off what the corpus recorded.

    Committed per file for the same reason the attribute steps are: no model is
    involved, but the outcome is what every downstream step's scope is derived
    from, and a lost slice would re-route a whole corpus.

    A lookup, not a walk down a list: the rules are a table over one fact,
    each value to one outcome (`mpa_corpus.file_routes`).
    """
    from mpa_corpus import file_routes
    from mpa_corpus import plugins as contract

    routes = file_routes.table(ctx.params)
    out: dict[int, str] = {}
    for row in _file_rows(ctx.conn, file_ids):
        name = row["filename"] or row["name"] or ""
        extension = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
        facts = {
            "plugin": contract.claimant_of(row["content_type"] or "", extension),
            "content_type": row["content_type"] or "",
            "extension": extension,
            "name": name,
            "size": int(row["file_size"] or 0),
        }
        ctx.working_on(row["id"], name, doc_id=row["id"])
        outcome = routes.outcome_of(facts)
        ctx.record(ctx.target_kind, row["id"], outcome, detail=facts)
        ctx.conn.commit()
        out[row["id"]] = outcome
    return out


@_executor("attr.regex")
def _run_attr_regex(ctx: Ctx, file_ids: list[int]) -> dict[int, str]:
    """Named capture groups off the file's name (or its path in the project).

    Committed per file: no model is involved, but the rows are a statement of
    record and a lost slice would leave half a corpus described by a rule that
    no longer exists."""
    from mpa_corpus import attributes as store
    from mpa_corpus.executors import attributes as ops

    source = ctx.params.get("source") or "filename"
    out: dict[int, str] = {}
    for row in _file_rows(ctx.conn, file_ids):
        ctx.working_on(row["id"], row["filename"] or row["name"],
                       doc_id=row["id"])
        text = (row["path_in_project"] if source == "path"
                else (row["filename"] or row["name"] or ""))
        found = ops.apply_patterns(
            text or "", ctx.params.get("patterns"), ctx.params.get("cleanup"),
            bool(ctx.params.get("stop_after_match")))
        store.put(ctx.conn, ctx.key, row["id"], found)
        outcome = "out" if found else "unmatched"
        ctx.record(ctx.target_kind, row["id"], outcome,
                   detail={"source": text, "fields": sorted(found)})
        ctx.conn.commit()
        out[row["id"]] = outcome
    return out


@_executor("attr.lookup")
def _run_attr_lookup(ctx: Ctx, file_ids: list[int]) -> dict[int, str]:
    """One attribute in, a reference row's columns out.

    Reads the source value from the steps UPSTREAM of this node, never from the
    projected column: a lookup must refine what its own predecessor said, not
    whatever the active pipeline happens to show."""
    from mpa_corpus import attributes as store
    from mpa_corpus.executors import attributes as ops

    steps = work.attribute_steps(ctx.pipeline, ctx.node["node_id"])
    reference = str(ctx.params.get("reference") or "register")
    rows = ops.load_reference(ctx.conn, reference)
    mapping = [m for m in (ctx.params.get("mapping") or ()) if isinstance(m, dict)]
    source_field = str(ctx.params.get("source_field") or "")
    out: dict[int, str] = {}
    for row in _file_rows(ctx.conn, file_ids):
        ctx.working_on(row["id"], row["filename"] or row["name"],
                       doc_id=row["id"])
        value = store.first(ctx.conn, row["id"], steps, source_field) or ""
        hit = ops.lookup(value, rows, reference,
                         match=str(ctx.params.get("match") or "exact"),
                         how=str(ctx.params.get("normalize") or "none"),
                         min_length=int(ctx.params.get("min_length") or 1)) \
            if value else None
        found: dict[str, list[str]] = {}
        for entry in mapping:
            target = str(entry.get("to") or "").strip()
            column = str(entry.get("from") or "").strip()
            if hit and target and column and hit.get(column):
                found[target] = [str(hit[column])]
        store.put(ctx.conn, ctx.key, row["id"], found)
        outcome = "out" if found else "unmatched"
        ctx.record(ctx.target_kind, row["id"], outcome,
                   detail={"value": value, "fields": sorted(found)})
        ctx.conn.commit()
        out[row["id"]] = outcome
    return out


@_executor("attr.derive")
def _run_attr_derive(ctx: Ctx, file_ids: list[int]) -> dict[int, str]:
    """Values out of the values above: a year off a date, a spelling cleaned,
    a blank filled.

    Reads the steps UPSTREAM of this node, resolved the ordinary way, and
    states only what its rules produced. Echoing the rest of what it read back
    would pin every upstream value under a step that computed none of them,
    and the next edit to the rule that really produced one would leave this
    copy standing.
    """
    from mpa_corpus import attributes as store
    from mpa_corpus.executors import attributes as ops

    steps = work.attribute_steps(ctx.pipeline, ctx.node["node_id"])
    rules = ctx.params.get("derivations") or ()
    vocab = ops.mapping_table(ctx.conn, rules)
    out: dict[int, str] = {}
    for row in _file_rows(ctx.conn, file_ids):
        ctx.working_on(row["id"], row["filename"] or row["name"],
                       doc_id=row["id"])
        found = ops.derive(store.read(ctx.conn, row["id"], steps), rules, vocab)
        store.put(ctx.conn, ctx.key, row["id"], found)
        outcome = "out" if found else "unmatched"
        ctx.record(ctx.target_kind, row["id"], outcome,
                   detail={"fields": sorted(found)})
        ctx.conn.commit()
        out[row["id"]] = outcome
    return out


def _name_project(conn, file_id: int, known: dict) -> None:
    """Give a project the title its primary file turned out to have.

    A project created around a bulk-imported PDF is named after the file,
    because at import time the file's name is the only thing anybody has read.
    Once a rule has read a title out of that name, the project can carry it —
    and this is the only place that knows both.

    It renames ONLY while the project is still called exactly what its primary
    file is called. That is the test for "nobody has named this": the moment a
    person types a name, or another step's title differs, the project keeps
    what it has. A derivation may fill a blank; it may not overwrite a
    decision."""
    title = (known.get("title_guess") or [None])[0]
    if not title:
        return
    row = conn.execute(
        """SELECT p.id AS project_id, p.name AS project_name, f.name AS file_name
           FROM projects p JOIN files f ON f.id = p.primary_file_id
           WHERE p.primary_file_id = ?""", (file_id,)).fetchone()
    if row is None or row["project_name"] != row["file_name"]:
        return
    conn.execute("UPDATE projects SET name = ? WHERE id = ?",
                 (title, row["project_id"]))


@_executor("store.attributes")
def _run_store_attributes(ctx: Ctx, file_ids: list[int]) -> dict[int, str]:
    """Project the live attributes: a row per field for THIS step, and the
    column-backed fields on `files` when this is the primary pipeline.

    A field the live steps say nothing about is CLEARED, not left standing.
    The projection is a statement about what is known now, and a stale value
    that no rule produces any more is exactly the kind of thing that then gets
    filtered on and believed.

    Two shapes because they answer to two owners. `file_field_values` is
    step-keyed, so every pipeline holds its own facets and a research pointed
    at one of them is filtered by what IT read. The five columns are one per
    corpus — the document list sorts and displays out of them — so only the
    primary pipeline writes them, and it converges on activation because
    `work._projection_sql` keeps them in its pending set."""
    from mpa_corpus import attributes as store
    from mpa_corpus import fields

    steps = work.attribute_steps(ctx.pipeline, ctx.node["node_id"])
    columns = fields.columns()
    # A field is projected into `file_field_values` — same statement, a row
    # instead of a column. Without it a plugin's field is stored with its
    # provenance and answers no question at all: which files carry it is a
    # subselect over a step precedence, and the search ladder has no business
    # knowing what a pipeline is. Every registered field goes into the rows,
    # the five with a column included: a data state that is not the primary
    # pipeline has nowhere else to read `doc_type` from, and reading the column
    # would filter one pipeline's research by another's extraction.
    # As of THIS pipeline: what a data state knows about a file is what the
    # steps that made it declared they know (`fields.catalog`). A projection
    # that read the process-global registry would write the fields of whichever
    # graph happened to be open beside it.
    catalog = fields.catalog(ctx.pipeline)
    projected_fields = sorted(
        {*columns, *(f.id for f in fields.contributed(ctx.pipeline))})
    if not steps or not projected_fields:
        return {}
    domain_live = ctx.pipeline_is_active()
    out: dict[int, str] = {}
    ph = ",".join("?" for _ in file_ids)
    named = sorted(columns.items())
    projected = ", ".join(column for _, column in named)
    rows = ctx.conn.execute(
        f"SELECT id, {projected} FROM files WHERE id IN ({ph})",
        file_ids).fetchall()
    for row in rows:
        known = store.read(ctx.conn, row["id"], steps)
        if not known:
            # Nothing upstream has said ANYTHING about this file, so this step
            # owns none of its columns. The holdings were labelled by the
            # importer before any of this existed; a pipeline whose rule list
            # is still empty must not erase that on activation.
            out[row["id"]] = "out"
            continue
        # Live only for a file of a project its domain holds.
        active = domain_live and ctx.pipeline_is_active(row["id"])
        if active:
            sets, values = [], []
            for field_id, column in named:
                found = known.get(field_id) or []
                wanted = fields.cast(field_id, found[0] if found else None,
                                     ctx.pipeline)
                if row[column] == wanted:
                    continue
                sets.append(f"{column} = ?")
                values.append(wanted)
            if sets:
                ctx.conn.execute(
                    f"UPDATE files SET {', '.join(sets)} WHERE id = ?",
                    (*values, row["id"]))
            _name_project(ctx.conn, row["id"], known)
        live = {f: known.get(f) or [] for f in projected_fields}
        # Compared as ROWS, numbers included: a row whose text is right and
        # whose number is missing — every row written before the column
        # existed — reads as unchanged otherwise, and the step that is supposed
        # to fill it never would.
        want_rows = list(store.rows(live, catalog))
        if store.projected_rows(ctx.conn, row["id"], ctx.key) != want_rows:
            store.project(ctx.conn, row["id"], live, ctx.key, catalog)
        if active and store.projected_rows(ctx.conn, row["id"]) != want_rows:
            # The LIVE row, under the empty key: what a read that names no data
            # state sees, which is every display in the app and every filter
            # the user types without having picked a run. One writer, the
            # primary pipeline, exactly as for the columns beside it.
            store.project(ctx.conn, row["id"], live, "", catalog)
        out[row["id"]] = "out"
    ctx.conn.commit()
    return out


# --- Document metadata --------------------------------------------------------

@_executor("llm.extract")
def _run_extract(ctx: Ctx, doc_ids: list[int]) -> dict[int, str]:
    from mpa_corpus.executors import metadata
    from mpa_corpus import domains, fields
    # What this step ASKS FOR — its own rows and not the catalogue's
    # declarations. The catalogue answers "what does this corpus know", which
    # is a question about the projection; what this call may state is what
    # this node asked. They are two tables on purpose (`fields.Ask`): a prompt
    # rendered from a node one edge downstream would change without re-keying
    # the step that renders it.
    asked = fields.asked(ctx.params.get("ask"))
    vocab = metadata.load_vocab(ctx.conn, asked,
                                bool(ctx.params.get("show_aliases")),
                                domains.of_graph(ctx.pipeline))
    text_step = ctx.statement_step()
    # What this file is divided into, off the graph — the parts whose text this
    # step reads. Not the word `pages`: a file divided into sheets has its text
    # in sheets, and asking for pages answers nothing for one.
    part_type = work.upstream_part_type(ctx.pipeline, ctx.node["node_id"])
    # What an earlier attribute step already put on the file's ROW, so the
    # prompt can say what is known rather than ask for it again. The
    # column-backed fields, by their bare IDS — it was `doc_type`, selected by
    # name and rendered with what that column means in this archive written
    # into the sentence around it.
    #
    # Ids and not names since 2026-08-31, for two reasons that agree. What a
    # field is CALLED is the declaration's, and the declaration sits on the
    # projection one edge downstream, where nothing this prompt renders may
    # read it (`fields.Ask`). And the model answers under ids, so a hint
    # spelled the same way is a hint in the vocabulary of the question.
    columns_by_id = fields.columns()
    known = sorted(columns_by_id)
    columns = ", ".join(f"d.{columns_by_id[f]}" for f in known)
    out: dict[int, str] = {}
    waiting = 0
    guard = _SliceGuard(ctx)
    ph = ",".join("?" for _ in doc_ids)
    docs = ctx.conn.execute(
            f"""SELECT d.id, d.filename, d.parts, d.native_chars, {columns}
                FROM files d WHERE d.id IN ({ph})""", doc_ids).fetchall()
    workers = workers_for("llm.extract")
    publish_step = ctx.publisher(part_type)

    def sources():
        for doc in docs:
            ctx.working_on(doc["id"], doc["filename"], doc_id=doc["id"])
            inputs = (metadata.select_input_pages(ctx.conn, doc["id"],
                       doc["parts"], ctx.params, text_step, part_type, publish_step)
                      if workers > 1 else None)
            yield dict(doc), inputs

    def ask(source):
        doc, inputs = source
        extra = {"prepared_inputs": inputs, "persist": False} if workers > 1 else {}
        return metadata.extract_one(None if workers > 1 else ctx.conn, doc, vocab,
                                    model=ctx.params["model"], step_key=ctx.key,
                                    params=ctx.params, text_step=text_step,
                                    part_type=part_type, publish_step=publish_step,
                                    asked=asked, known=known, **extra)

    with closing(compute(sources(), ask, workers)) as results:
        for result in results:
            doc, _ = result.source
            if result.error:
                guard.failed(doc["id"], result.error)
                continue
            res = result.value
            if res.get("status") == metadata.NOT_READY:
                waiting += 1
                continue
            if res.get("status") != "ok":
                guard.failed(doc["id"], RuntimeError(
                    f"Metadaten {doc['filename']}: {res.get('status')}"))
                continue
            if workers > 1:
                metadata.save_meta(ctx.conn, doc["id"], res["meta"], step_key=ctx.key)
            ctx.record(ctx.target_kind, doc["id"], "out",
                       detail={"parts": ", ".join(
                                   str(p) for p in res.get("source_pages") or ()),
                               "model": res.get("model") or "", "raw": res.get("raw")},
                       ms=int(float(res.get("duration_s") or 0) * 1000))
            guard.ok(doc["id"])
            out[doc["id"]] = "out"
    if not out and waiting:
        # An empty slice is charged to the step (`scheduler`: "the step claimed
        # work and delivered none"), and that is right when the step could have
        # delivered. Here it could not: say so, so the hold is a short flat one
        # rather than the failure ladder.
        raise NotReady(f"{waiting} report(s) have no text published yet")
    return out


# --- Figures ------------------------------------------------------------------

# --- Items that have a picture ------------------------------------------------
#
# Everything below used to start from a JOIN over `figures`, `pages` and
# `files`, which meant every vision step could only ever see a rectangle on a
# page of a PDF. It goes through `mpa_corpus.visuals` now: the item's TYPE says
# where its bytes are, what grounds it and where its statement goes, so the
# same describe step serves a crop and a photograph that arrived as its own
# file. The executors below are unchanged in what they ask a model — only in
# where they get the picture from.


def _visuals(ctx: Ctx, item_ids: list[int]):
    from mpa_corpus import visuals
    return visuals.load(ctx, item_ids)


def _png(ctx: Ctx, item) -> bytes:
    from mpa_corpus import visuals
    del ctx
    return _seeable(visuals.png(item))


class Unseeable(Exception):
    """A picture no vision model accepts (`visuals.unseeable`), raised before
    the call instead of by the model on every attempt. Every model step that
    is handed a picture settles such an item in its own terms (`_unseen`)."""

    def __init__(self, size: str):
        super().__init__(f"no vision model accepts a picture of {size}")
        self.size = size


def _seeable(data: bytes) -> bytes:
    """The picture, if a vision model can be shown it; `Unseeable` if not."""
    from mpa_corpus import visuals
    size = visuals.unseeable(data)
    if size:
        raise Unseeable(size)
    return data


def _unseen(ctx: Ctx, item, result) -> dict | None:
    """`{"unseen": "WxH"}` when this result is a picture no model was shown,
    None for anything else.

    The caller writes what its step says about the item, settled, and then
    `guard.ok(item.id, answered=False)`: the item is done, and it says
    nothing about whether the model answers."""
    from mpa_corpus import visuals
    if not isinstance(result.error, Unseeable):
        return None
    _log.info("item %s at step %s not shown to a model: %s",
              item.id, ctx.key[:8], result.error.size)
    return {visuals.UNSEEN: result.error.size}


def _context_for(ctx: Ctx, item) -> str:
    from mpa_corpus import visuals
    return visuals.context_for(ctx, item)


def _save_description(ctx: Ctx, item, role: str, text: str | None,
                      verdict: str | None = None, detail: dict | None = None,
                      ms: int | None = None) -> None:
    from mpa_corpus import visuals
    # A model's own words: they come in here, so here they get the one
    # spelling (`mpa_corpus.spelling`).
    visuals.save_statement(ctx, item, role, spell(text) if text else text,
                           verdict=verdict, detail=detail, ms=ms)


def _upstream_description(ctx: Ctx, item) -> str:
    step = ctx.statement_step()
    return statements.text_of(ctx.conn, item.type, item.id, step) if step else ""



class _SliceGuard:
    """Failure policy for a model loop over many items, learned from the
    qwen3.6 restart livelock: one transient 500 aborted a 20-minute slice whose
    single commit then lost EVERYTHING, and the scheduler picked the same step
    again — no progress, forever.

    Per item: success commits immediately; a failure while the model has
    already answered in this slice charges the ITEM one attempt (step_results
    outcome 'attempt', counter in detail) and moves on — at `max_attempts` the
    row flips to outcome 'error', which is final: it fires the error port and
    `work.pending_sql` stops offering the item. A failure while the model has
    answered NOTHING yet is treated as the model's, not the item's: nothing is
    charged, and after three in a row the slice raises so the scheduler backs
    off.

    That arm is only honest because of the ORDER it is given the items in. An
    item that has stumbled before is put at the back of the slice
    (`work.next_items`), so the slice opens on one nobody has failed on and
    "nothing has succeeded yet" really does mean the model. Under a plain id
    order the poison item led every slice for ever: never charged, so never at
    `max_attempts`, so never settled — and a batch that began with three of
    them raised, held the step, and got the same three back.

    Works for C_GENERIC nodes as well since work.pending_sql treats an
    'attempt' row as still pending there: on success the outcome row simply
    REPLACES the attempt row (same primary key), on the final failure the
    'error' row settles the item without ever counting as an arrival.
    """

    def __init__(self, ctx: Ctx, target_kind: str | None = None):
        self.ctx = ctx
        # Defaults to the node's own item type — spelling it out was
        # right for exactly the three kinds that existed then.
        self.kind = target_kind or ctx.target_kind
        self.succeeded = False
        self.dead_streak = 0

    def ok(self, item_id: int | None = None, *, answered: bool = True) -> None:
        """One item is through.

        With the item's id the row that counted its stumbles goes too: it did
        its job, the item is finished, and a leftover 'attempt' row makes every
        later count read a finished item as still in trouble. (Live proof: a
        six-minute outage of the model left twelve rows behind, and the runs
        page reported twelve items "in Wiederholung" for eleven hours after
        they had all been described.)

        Only rows whose outcome is `attempt` go, which is what makes this safe
        on a C_GENERIC node where the row IS the completion: a caller that has
        already recorded its result (`llm.extract` since 2026-08-25) has
        replaced the attempt row with that result, and this matches nothing.
        The guard used to run on nodes with a domain completion table only, and
        the docstring said so.

        `answered=False` is an item settled without asking the model (a sliver
        no vision model accepts, `visuals.unseeable`): its attempt row goes all
        the same, but it vouches for nothing about the model, so a dead model
        after it still raises instead of charging the items behind it."""
        if answered:
            self.succeeded = True
            self.dead_streak = 0
        if item_id is not None:
            self.ctx.conn.execute(
                "DELETE FROM step_results WHERE step_key = ? AND target_kind = ?"
                " AND target_id = ? AND outcome = 'attempt'",
                (self.ctx.key, self.kind, item_id))
        self.ctx.conn.commit()

    def failed(self, item_id: int, exc: Exception) -> None:
        """A failure that MIGHT be the model's rather than the item's.

        Before anything in this slice has succeeded there is no way to tell the
        two apart, so nothing is CHARGED and three in a row raise instead — the
        scheduler backs off rather than marking a corpus of good items failed
        because a GPU was restarting.

        Not charged is not unrecorded, though, and for a long time it was both.
        Two things went missing with the row:

        * **the message.** An item that keeps stumbling here said nothing about
          why anywhere — the runs page had a count and no sentence, and the
          only report was the step-level one, which names the last slice and
          not this item.
        * **its place in the queue.** `work.next_items` sends an item that has
          stumbled to the back, and it reads that off this very row. With no
          row the newest item stayed the newest: it led every slice, failed
          first, was never charged for exactly that reason, and came back at
          the head next time. The ordering could not reach the one item it was
          written for.
        """
        _log.warning("item %s failed at step %s: %s",
                     item_id, self.ctx.key[:8], exc)
        if not self.succeeded:
            self.note(item_id, exc)
            self.dead_streak += 1
            if self.dead_streak >= 3:
                raise exc
            return
        self.charge(item_id, exc)

    def note(self, item_id: int, exc: Exception) -> None:
        """Record that this item stumbled here, WITHOUT counting it.

        The ceiling is untouched — that is the whole distinction this guard
        draws — so a restarting GPU still cannot walk a corpus of good items to
        `max_attempts`. What the row buys is the two things above: the latest
        message, and a place at the back of the queue."""
        self._write(item_id, self._attempts_of(item_id), exc)

    def charge(self, item_id: int, exc: Exception) -> None:
        """Charge the ITEM an attempt, with no doubt about whose fault it is.

        For a failure that is definitely not the model's — a plugin that
        answered with something the host will not write, say. There is nothing
        to back off from there: the same answer would come back, and the item's
        own attempt ceiling is the right place for it to end."""
        self._write(item_id, self._attempts_of(item_id) + 1, exc)

    def died(self, item_ids: list[int], exc: Exception,
             alone: bool | None = None,
             cause: str = "the plugin process ended") -> list[int]:
        """The plugin's process ended while these items were unfinished;
        returns the ones that are settled as an error for it.

        Not an attempt: a process ends for its machine's reasons too (memory
        another slice took, a rollout), and charging every item that was in
        flight would walk good pages to `max_attempts` (`remote.run`). But
        not nothing either, because one file that ends the process every time
        came back in every slice, for ever (2026-12-17). So the guard counts
        DEATHS per item, the way `ocr_seats` counts a crashed Tesseract: an
        item that was in flight with others becomes a suspect, a suspect is
        sent alone (`remote.run`), and an item that was alone when the
        process died `FATAL_DEATHS` times is the item's fault — settled as a
        final `error` naming what happened. A restart hits whatever happens
        to be running and does not reach the count twice for the same item.

        A slice that stalled (`SliceCut.stalled`) counts the same way, for the
        items it was computing when it was cut (`cause`): a document that
        computes for hours every time is as much the item's fault as one that
        ends the process. `alone` is whether the request held only these
        items; by default, whether there is one.
        """
        alone = len(item_ids) == 1 if alone is None else alone
        settled = []
        for item_id in item_ids:
            detail = self._detail_of(item_id)
            deaths = int(detail.get("deaths") or 0) + (1 if alone else 0)
            fatal = deaths >= FATAL_DEATHS
            reason = (f"{cause} {deaths} times while working on this item"
                      f" alone: {exc}" if fatal else
                      f"{cause} during this item: {exc}")
            _log.warning("item %s at step %s: %s", item_id, self.ctx.key[:8],
                         reason)
            self._write(item_id, int(detail.get("attempts") or 0),
                        RuntimeError(reason), final=fatal,
                        marks={"deaths": deaths, "suspect": True})
            if fatal:
                settled.append(item_id)
        return settled

    def suspects(self, item_ids: list[int]) -> set[int]:
        """Which of these items a process has died under (`died`)."""
        if not item_ids:
            return set()
        out: set[int] = set()
        for start in range(0, len(item_ids), 500):
            chunk = item_ids[start:start + 500]
            marks = ",".join("?" for _ in chunk)
            for row in self.ctx.conn.execute(
                    "SELECT target_id, detail FROM step_results WHERE step_key = ?"
                    " AND target_kind = ? AND outcome = 'attempt'"
                    f" AND target_id IN ({marks})", (self.ctx.key, self.kind, *chunk)):
                if _parsed(row["detail"]).get("suspect"):
                    out.add(int(row["target_id"]))
        return out

    def _detail_of(self, item_id: int) -> dict:
        row = self.ctx.conn.execute(
            "SELECT detail FROM step_results WHERE step_key = ?"
            " AND target_kind = ? AND target_id = ?",
            (self.ctx.key, self.kind, item_id)).fetchone()
        return _parsed(row["detail"]) if row is not None else {}

    def _attempts_of(self, item_id: int) -> int:
        try:
            return int(self._detail_of(item_id).get("attempts", 0))
        except (ValueError, TypeError):
            return 0

    def _write(self, item_id: int, attempts: int, exc: Exception, *,
               final: bool = False, marks: dict | None = None) -> None:
        """The one row every way writes, and the one place the ceiling is read.

        A final `error` is never downgraded to an `attempt`: a settled item is
        not handed to the step again, so this cannot happen through the
        scheduler — but the row is an INSERT OR REPLACE and resurrecting an
        item the corpus has given up on would be a silent one.

        What `died` counted stays on the row whatever writes it next, so a
        process death is not forgotten by the stumble after it."""
        limit = int(self.ctx.params.get("max_attempts") or 3)
        outcome = "error" if final or attempts >= limit else "attempt"
        before = self._detail_of(item_id)
        if outcome == "attempt" and self.ctx.conn.execute(
                "SELECT 1 FROM step_results WHERE step_key = ?"
                " AND target_kind = ? AND target_id = ? AND outcome = 'error'",
                (self.ctx.key, self.kind, item_id)).fetchone() is not None:
            return
        detail = {"attempts": attempts, "error": str(exc)[:300]}
        detail.update({k: before[k] for k in ("deaths", "suspect") if before.get(k)})
        detail.update(marks or {})
        self.ctx.record(self.kind, item_id, outcome, detail)
        self.ctx.conn.commit()


#: How often a plugin's process may end while an item is the only one it is
#: working on before the item is believed to be the cause (`_SliceGuard.died`).
FATAL_DEATHS = 2


def _parsed(detail) -> dict:
    try:
        value = json.loads(detail or "{}")
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


@_executor("vision.structure")
def _run_structure(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    """Structured read of a picture (axes, units, legend, cells) BEFORE anyone
    interprets it. Stored as its own statement so the interpreter can be handed
    it as grounding."""
    from mpa_corpus.llm import ollama_chat
    import base64
    out: dict[int, str] = {}
    guard = _SliceGuard(ctx)
    def ask(item):
        param = "prompt_table" if item.kind == "table" else "prompt_figure"
        prompt = (ctx.params.get(param) or _STRUCTURE_TASK_PROMPTS[param]).format(
            kind_label=item.kind_label, caption=item.caption)
        png = _png(ctx, item)
        return ollama_chat(prompt, images=[base64.b64encode(png).decode()],
                           model=ctx.params["model"],
                           num_ctx=int(ctx.params["num_ctx"]),
                           num_predict=int(ctx.params["max_tokens"]),
                           sampling=_sampling(ctx))

    with closing(compute(_visuals(ctx, item_ids), ask, workers_for(ctx.kind))) as results:
        for result in results:
            item = result.source
            ctx.working_on(item.id, item.filename, item.place, item.file_id)
            if (unseen := _unseen(ctx, item, result)) is not None:
                _save_description(ctx, item, "structure", "", detail=unseen)
                guard.ok(item.id, answered=False)
                out[item.id] = "out"
                continue
            if result.error:
                guard.failed(item.id, result.error)
                continue
            _save_description(ctx, item, "structure",
                              _structure_plain(result.value.text.strip()), ms=result.ms)
            guard.ok(item.id)
            out[item.id] = "out"
    return out


# PaddleOCR-VL's trained task prompts — free-form instructions make the 0.9B
# task model echo the prompt or loop (see nodes.py).
_STRUCTURE_TASK_PROMPTS = {"prompt_table": "Table Recognition:",
                           "prompt_figure": "OCR:"}

_TABLE_CELL_RE = re.compile(r"<(?:fcel|ecel|lcel|ucel|xcel)>")


def _structure_plain(text: str) -> str:
    """Table Recognition answers in PaddleOCR-VL's cell markup (<fcel>…<nl>).
    The stored statement is search text and describe grounding, not render
    input — flatten it to one pipe-separated line per table row."""
    if not _TABLE_CELL_RE.search(text):
        return text
    lines = []
    for raw in text.split("<nl>"):
        cells = [c.strip() for c in _TABLE_CELL_RE.split(raw)]
        if cells and not cells[0]:
            cells = cells[1:]
        if any(cells):
            lines.append(" | ".join(cells).rstrip())
    return "\n".join(lines)


def _sampling(ctx: "Ctx", *, structured: bool = False):
    """The decoding parameters this step was configured with.

    Read off `ctx.params` rather than defaulted at the call, because a sampler
    is a node parameter and therefore part of the step fingerprint: what an
    operator set on the canvas is what decoded the row, and the row can say so.
    The preset only fills in what a stored graph predates.
    """
    from mpa_corpus import sampling as sampler

    return sampler.from_params(
        ctx.params,
        fallback=sampler.STRUCTURED if structured else sampler.PROSE)


@_executor("vision.describe")
def _run_describe(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    from mpa_corpus import visuals
    from mpa_corpus.executors import describe
    out: dict[int, str] = {}
    structure_step = None
    n = ctx._find_up(lambda x: x["kind"] == "vision.structure")
    if n is not None:
        structure_step = n["step_key"]
    guard = _SliceGuard(ctx)
    def prepare():
        for item in _visuals(ctx, item_ids):
            ctx.working_on(item.id, item.filename, item.place, item.file_id)
            context = _context_for(ctx, item)
            structure = (visuals.statement(ctx.conn, item.type, item.id,
                                           structure_step)
                         if structure_step else "")
            yield item, context, structure

    def ask(source):
        item, context, structure = source
        return describe.describe(
            _png(ctx, item), item.kind, ctx.params["model"], context=context,
            prompt=ctx.params["prompt"], structure=structure,
            num_ctx=int(ctx.params["num_ctx"]),
            max_tokens=int(ctx.params["max_tokens"]), sampling=_sampling(ctx))

    with closing(compute(prepare(), ask, workers_for(ctx.kind))) as results:
        for result in results:
            item = result.source[0]
            if (unseen := _unseen(ctx, item, result)) is not None:
                _save_description(ctx, item, "interpret", "", detail=unseen)
                guard.ok(item.id, answered=False)
                out[item.id] = "out"
                continue
            if result.error:
                guard.failed(item.id, result.error)
                continue
            _save_description(ctx, item, "interpret", result.value, ms=result.ms)
            guard.ok(item.id)
            out[item.id] = "out"
    return out


@_executor("vision.analyze")
def _run_analyze(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    """The deep reading of a part, as an item of its own under it.

    Per part: draw it (through the type's owner, at the resolution its kind
    of file calls for), hand the model the picture and the part's composed
    text, insist on the shape of the answer once (`executors.analyze.read`),
    and make ONE `mpa/analysis` item under the part carrying the Markdown —
    through the one door every item comes in by, so a re-run replaces what
    this step made for this part and takes the old item's projection, vector
    and statements with it (`items.make`, guarantee 1).

    The Markdown is written twice, and the two rows are two claims. The
    projection row goes in with the item, under the publisher of this branch
    (`Ctx.publisher`), so the analysis is findable from the moment it exists —
    a maker projects on behalf of the step that owes the row. The READING goes
    in under THIS step's key, because that is where the projection looks for
    the text it publishes (`work.statement_steps` → `statements.of_record`):
    `items.make` writes a reading only for a subdivision, and an analysis is
    not one. Without the second row the projection would compare the
    published text against nothing, publish the empty string, and embed it.

    Never a reading of the PART. The page keeps its text layer; that is the
    whole of the decision this kind exists for (see the kind's declaration).
    """
    from mpa_corpus import items as item_door, visuals
    from mpa_corpus.executors import analyze

    steps = ctx.statement_steps()
    publish = ctx.publisher(content.ANALYSIS)
    p = ctx.params
    guard = _SliceGuard(ctx)
    out: dict[int, str] = {}
    measured: dict[int, tuple[int, int]] = {}
    def prepare():
        for item in _visuals(ctx, item_ids):
            ctx.working_on(item.id, item.filename, item.place, item.file_id)
            if item.file_id not in measured:
                row = ctx.conn.execute(
                    "SELECT COALESCE(native_chars, 0) AS chars,"
                    " COALESCE(parts, 0) AS parts FROM files WHERE id = ?",
                    (item.file_id,)).fetchone()
                measured[item.file_id] = ((int(row["chars"]), int(row["parts"]))
                                          if row else (0, 0))
            chars, parts = measured[item.file_id]
            dpi = analyze.dpi_for(chars, parts, int(p["scan_chars"]),
                                  int(p["dpi"]), int(p["dpi_scan"]))
            grounding = (statements.of_record(ctx.conn, item.type, item.id, steps)
                         if steps else "")
            prompt = analyze.render_prompt(
                p.get("prompt") or analyze.DEFAULT_ANALYZE_PROMPT, grounding,
                int(p["context_chars"]))
            yield item, dpi, grounding, prompt

    def ask(source):
        item, dpi, _, prompt = source
        return analyze.read(
            _seeable(visuals.png(item, params={"dpi": dpi})), prompt, p["model"],
            num_ctx=int(p["num_ctx"]), max_tokens=int(p["max_tokens"]),
            sampling=_sampling(ctx))

    with closing(compute(prepare(), ask, workers_for(ctx.kind))) as results:
        for result in results:
            item, dpi, grounding, _ = result.source
            if (unseen := _unseen(ctx, item, result)) is not None:
                # No deep reading, so no item under the part: the page keeps
                # its text, and the step is done with it.
                ctx.record(ctx.target_kind, item.id, "out", unseen)
                guard.ok(item.id, answered=False)
                out[item.id] = "out"
                continue
            if result.error:
                guard.failed(item.id, result.error)
                continue
            text, detail = result.value
            text = spell(text)
            made = item_door.make(
                ctx.conn, type_id=content.ANALYSIS, file_id=item.file_id,
                file_version=item.file_version, step_key=ctx.key,
                entries=[{"text": text,
                          "meta": {"model": p["model"], "dpi": dpi,
                                   "headings": detail["headings"],
                                   "grounded": bool(grounding)}}],
                parent_id=item.id, where=f"{ctx.kind} item {item.id}",
                publish_step=publish)
            for analysis_id in made:
                statements.put_reading(ctx.conn, content.ANALYSIS, analysis_id,
                                       ctx.key, text)
            detail.update({"dpi": dpi, "grounded": bool(grounding),
                           "item_id": made[0] if made else None})
            ctx.record(ctx.target_kind, item.id, "out", detail, ms=result.ms)
            guard.ok(item.id)
            out[item.id] = "out"
    return out


@_executor("llm.review")
def _run_review(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    """Quality analysis: sees the crop AND the previous description, and returns
    a corrected version. Guarded and committed per item like every other model
    loop — a transient 500 in a twenty-minute slice must not lose the slice,
    and a poison figure must not livelock the scheduler (the exact failure
    _SliceGuard exists for; this loop simply lacked it)."""
    from mpa_corpus.llm import ollama_chat
    import base64
    out: dict[int, str] = {}
    guard = _SliceGuard(ctx)

    def prepare():
        for item in _visuals(ctx, item_ids):
            ctx.working_on(item.id, item.filename, item.place, item.file_id)
            yield item, (ctx.params.get("prompt") or _DEFAULT_REVIEW_PROMPT).format(
                previous=_upstream_description(ctx, item),
                context=_context_for(ctx, item), kind_label=item.kind_label)

    def ask(source):
        item, prompt = source
        return ollama_chat(prompt,
                           images=[base64.b64encode(_png(ctx, item)).decode()],
                           model=ctx.params["model"],
                           num_ctx=int(ctx.params["num_ctx"]),
                           num_predict=int(ctx.params["max_tokens"]),
                           sampling=_sampling(ctx))

    with closing(compute(prepare(), ask, workers_for(ctx.kind))) as results:
        for result in results:
            item = result.source[0]
            if (unseen := _unseen(ctx, item, result)) is not None:
                _save_description(ctx, item, "review", "", detail=unseen)
                guard.ok(item.id, answered=False)
                out[item.id] = "out"
                continue
            if result.error:
                guard.failed(item.id, result.error)
                continue
            _save_description(ctx, item, "review", result.value.text.strip(),
                              ms=result.ms)
            guard.ok(item.id)
            out[item.id] = "out"
    return out


_DEFAULT_REVIEW_PROMPT = (
    "Du prüfst die Beschreibung einer {kind_label} aus einem Prüfbericht der MPA "
    "Stuttgart auf fachliche Richtigkeit und Vollständigkeit.\n\n"
    "Bisherige Beschreibung:\n\"\"\"\n{previous}\n\"\"\"\n\n"
    "Kontext von der Seite:\n\"\"\"\n{context}\n\"\"\"\n\n"
    "Prüfe anhand des Bildes: Stimmen Achsen, Einheiten, Werkstoffbezeichnungen "
    "und Kennwerte? Fehlt Wesentliches? Gib die KORRIGIERTE Beschreibung zurück "
    "(1–3 Sätze), sonst nichts.")


@_executor("llm.crosscheck")
def _run_crosscheck(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    """Independent plausibility check by a different model. It deliberately does
    NOT see the previous description while looking at the crop — showing it
    first would turn the check into agreement. The comparison happens
    afterwards, and only then does the verdict fall."""
    from mpa_corpus.llm import ollama_chat
    import base64
    out: dict[int, str] = {}
    guard = _SliceGuard(ctx)

    def prepare():
        for item in _visuals(ctx, item_ids):
            ctx.working_on(item.id, item.filename, item.place, item.file_id)
            yield (item,
                   (ctx.params.get("prompt") or _DEFAULT_CROSSCHECK_PROMPT).format(
                       context=_context_for(ctx, item), kind_label=item.kind_label),
                   _upstream_description(ctx, item))

    def ask(source):
        item, prompt, previous = source
        own = ollama_chat(
            prompt, images=[base64.b64encode(_png(ctx, item)).decode()],
            model=ctx.params["model"], num_ctx=int(ctx.params["num_ctx"]),
            num_predict=int(ctx.params["max_tokens"]),
            sampling=_sampling(ctx))
        # The comparison gets the step's full token budget: a reasoning
        # model (phi4) burns most of a small one on its chain and the
        # verdict word never arrives — 200 hard-coded tokens silently
        # turned every check into "consistent".
        compare = ollama_chat(
            (ctx.params.get("compare_prompt")
             or _DEFAULT_COMPARE_PROMPT).format(a=previous, b=own.text.strip()),
            model=ctx.params["model"], num_ctx=int(ctx.params["num_ctx"]),
            num_predict=int(ctx.params["max_tokens"]),
            sampling=_sampling(ctx))
        return own, compare

    with closing(compute(prepare(), ask, workers_for(ctx.kind))) as results:
        for result in results:
            item = result.source[0]
            if (unseen := _unseen(ctx, item, result)) is not None:
                # Unchecked is never counted as passed: a person looks at it.
                _save_description(ctx, item, "crosscheck", "",
                                  verdict="conflict", detail=unseen)
                ctx.record(ctx.target_kind, item.id, "conflict")
                guard.ok(item.id, answered=False)
                out[item.id] = "conflict"
                continue
            if result.error:
                guard.failed(item.id, result.error)
                continue
            own, compare = result.value
            verdict = _compare_verdict(compare.text)
            _save_description(ctx, item, "crosscheck", own.text.strip(),
                              verdict=verdict,
                              detail={"comparison": compare.text.strip()})
            ctx.record(ctx.target_kind, item.id, verdict)
            guard.ok(item.id)
            out[item.id] = verdict
    return out


_DEFAULT_CROSSCHECK_PROMPT = (
    "Beschreibe diese {kind_label} aus einem Prüfbericht der MPA Stuttgart knapp "
    "und sachlich (1–3 Sätze): Art, dargestellter Gegenstand, bei Diagrammen "
    "Achsen und Kernaussage.\n\nKontext von der Seite:\n\"\"\"\n{context}\n\"\"\"")

_DEFAULT_COMPARE_PROMPT = (
    "Zwei unabhängige Beschreibungen derselben Abbildung:\n\n"
    "A:\n\"\"\"\n{a}\n\"\"\"\n\nB:\n\"\"\"\n{b}\n\"\"\"\n\n"
    "Widersprechen sie sich in einer SACHLICHEN Aussage (Werkstoff, Kennwert, "
    "Achse, Einheit, Art der Darstellung)? Unterschiedliche Ausführlichkeit ist "
    "kein Widerspruch. Antworte mit genau einem Wort: WIDERSPRUCH oder EINIG.")


def _compare_verdict(text: str) -> str:
    """The comparison's one word, read defensively. A reasoning model that
    never closed its <think> block (token budget ran out) leaves its chain in
    the text — grepping THAT for the word would find deliberation, not a
    verdict. Unreadable means `conflict`: the safe side is a human looking at
    the figure, never a check silently counted as passed."""
    from mpa_corpus.llm import strip_think
    plain = strip_think(text or "")
    if "<think>" in plain:
        return "conflict"
    last_conflict = None
    for m in re.finditer(r"\bWIDERSPRUCH\b|\bEINIG\b", plain, re.IGNORECASE):
        last_conflict = m.group(0).upper() == "WIDERSPRUCH"
    if last_conflict is None:
        return "conflict"
    return "conflict" if last_conflict else "consistent"


@_executor("llm.classify")
def _run_classify(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    """Route items by a model's judgement. The outcome labels are the user's —
    an answer that matches none of them leaves through `other`, so nothing
    disappears silently."""
    from mpa_corpus.llm import ollama_chat
    import base64
    outcomes = list(ctx.params.get("outcomes") or [])
    labels = [o["id"] for o in outcomes if isinstance(o, dict) and o.get("id")]
    rendered = "\n".join(
        f"- {o['id']}: {o.get('description', '')}" for o in outcomes
        if isinstance(o, dict) and o.get("id"))
    out: dict[int, str] = {}
    guard = _SliceGuard(ctx)

    def prepare():
        for item in _visuals(ctx, item_ids):
            ctx.working_on(item.id, item.filename, item.place, item.file_id)
            yield item, (ctx.params.get("prompt") or _DEFAULT_CLASSIFY_PROMPT).format(
                outcomes=rendered, context=_context_for(ctx, item),
                description=_upstream_description(ctx, item),
                kind_label=item.kind_label)

    def ask(source):
        item, prompt = source
        return ollama_chat(prompt,
                           images=[base64.b64encode(_png(ctx, item)).decode()],
                           model=ctx.params["model"],
                           num_ctx=int(ctx.params["num_ctx"]),
                           num_predict=int(ctx.params["max_tokens"]),
                           sampling=_sampling(ctx, structured=True),
                           structured=True)

    with closing(compute(prepare(), ask, workers_for(ctx.kind))) as results:
        for result in results:
            item = result.source[0]
            if (unseen := _unseen(ctx, item, result)) is not None:
                # No judgement, so it leaves through `other` like an answer
                # that names no label.
                ctx.record(ctx.target_kind, item.id, "other", detail=unseen)
                guard.ok(item.id, answered=False)
                out[item.id] = "other"
                continue
            if result.error:
                guard.failed(item.id, result.error)
                continue
            outcome = _match_outcome(result.value.text, labels)
            ctx.record(ctx.target_kind, item.id, outcome,
                       detail={"answer": result.value.text.strip()[:500]},
                       ms=result.ms)
            guard.ok(item.id)
            out[item.id] = outcome
    return out


_DEFAULT_CLASSIFY_PROMPT = (
    "Du sortierst eine {kind_label} aus einem Prüfbericht der MPA Stuttgart ein.\n\n"
    "Bisherige Beschreibung:\n\"\"\"\n{description}\n\"\"\"\n\n"
    "Kontext von der Seite:\n\"\"\"\n{context}\n\"\"\"\n\n"
    "Mögliche Einstufungen:\n{outcomes}\n\n"
    "Antworte mit GENAU EINER der Kennungen, sonst nichts.")


def _match_outcome(answer: str, labels: list[str]) -> str:
    """First label the answer names. Word-boundary match so `einfach` does not
    swallow `einfach_aber_unklar`; longest label first for the same reason."""
    text = (answer or "").strip().lower()
    for label in sorted(labels, key=len, reverse=True):
        if re.search(rf"(?<![\w-]){re.escape(label.lower())}(?![\w-])", text):
            return label
    return "other"


@_executor("route.rule")
def _run_route(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    """Deterministic pre-sorting without a model — the cheap half of the
    decision the Advanced pipeline otherwise spends a model round on.
    Committed per item: no model is involved, but a blob read can still fail,
    and a lost slice would re-route everything."""
    rules = [r for r in (ctx.params.get("rules") or []) if isinstance(r, dict)]
    out: dict[int, str] = {}
    for item in _visuals(ctx, item_ids):
        ctx.working_on(item.id, item.filename, item.place, item.file_id)
        text = _upstream_description(ctx, item) or (item.content_md or "")
        # The same five facts as before, read off the item rather than off a
        # `figures` row. A type that carries no cell content answers 0.0 to
        # `digit_ratio` and 0 to `caption_length`, which is what a rule over
        # them should conclude about a picture nobody has captioned.
        facts = {
            "kind": item.kind,
            "has_table": 1 if item.kind == "table" else 0,
            "digit_ratio": _digit_ratio(item.content_md or text),
            "caption_length": len(item.caption or ""),
            "description_length": len(text),
        }
        outcome = "other"
        for rule in rules:
            if _rule_matches(rule, facts):
                outcome = rule.get("id") or "other"
                break
        ctx.record(ctx.target_kind, item.id, outcome, detail=facts)
        ctx.conn.commit()
        out[item.id] = outcome
    return out


def _digit_ratio(text: str) -> float:
    if not text:
        return 0.0
    digits = sum(1 for c in text if c.isdigit())
    return round(digits / len(text), 4)


def _rule_matches(rule: dict, facts: dict) -> bool:
    value = facts.get(rule.get("field"))
    if value is None:
        return False
    target = rule.get("value")
    op = rule.get("op") or "=="
    try:
        if op in (">", ">=", "<", "<="):
            value, target = float(value), float(target)
        if op == ">":
            return value > target
        if op == ">=":
            return value >= target
        if op == "<":
            return value < target
        if op == "<=":
            return value <= target
        if op == "!=":
            return str(value) != str(target)
        return str(value) == str(target)
    except (TypeError, ValueError):
        return False


@_executor("human.review")
@_executor("human.attributes")
def _run_human_review(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    """Decide every item by the step's default, and leave the decision open.

    One body for both review kinds, because the machine half of a review is
    the same whatever is being reviewed: settle every subject with the
    provisional answer, mark it `auto`, and let a person come back. What the
    two kinds do not share is the SUBJECT (a picture, a file) and the
    STATEMENT a correction writes (a candidate text, a set of attributes), and
    neither of those is here — a correction arrives through the decision route.

    It PARKED them until 2026-08-28 — recorded an outcome of `pending`, which
    matches no port, so the item never left the step and everything below a
    review waited on a click. The analysis a reviewer needs in order to judge
    is exactly the analysis that queue was holding up, and a queue that stops
    a pipeline is one nobody gets to the bottom of.

    No statement goes with an automatic decision, deliberately. A decision's
    statement is what a PERSON endorsed, and it wins over what it endorsed by
    being nearer; writing one here would republish what is underneath as if
    somebody had looked at it. Saying nothing leaves the projection choosing
    exactly as it would without this step, which is what "nobody has decided
    yet" means — and for attributes it is what keeps `attributes.read` falling
    through to the step above.

    A row that is already there is left alone — a person's decision is not
    something a re-run overwrites, and neither is an automatic one, which
    would otherwise take the item back out of the queue it is sitting in.
    """
    outcome = str(ctx.params.get("default_decision") or "accepted")
    detail = json.dumps({node_types.AUTO_DECISION: True},
                         ensure_ascii=False)
    now = _now()
    out: dict[int, str] = {}
    for item_id in item_ids:
        existing = ctx.conn.execute(
            "SELECT outcome FROM step_results WHERE step_key = ?"
            " AND target_kind = ? AND target_id = ?",
            (ctx.key, ctx.target_kind, item_id)).fetchone()
        if existing is not None:
            out[item_id] = str(existing["outcome"])
            continue
        ctx.conn.execute(
            """INSERT OR REPLACE INTO step_results (step_key, target_kind,
                   target_id, outcome, detail, ms, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (ctx.key, ctx.target_kind, item_id, outcome, detail, None, now))
        out[item_id] = outcome
    ctx.conn.commit()
    return out


# --- Blocks, document graph, evidence units (2026-08-18) ---------------------

def _blocks_of_page(ctx: Ctx, page_id: int,
                    steps: list[tuple[str, str]] | None = None) -> list[dict]:
    """The blocks of a part, from the first upstream block step that has any
    (branch-routed producers cover disjoint parts).

    Blocks are ITEMS since 2026-08-25 — children of the part, `indexable=False`
    — so this reads `items` and not a table of its own. Which type they are
    comes with the step: ids are per type, and the producer is a plugin's now,
    so the reader cannot know the name.

    Three columns become the block dict the document graph has always used:
    the rectangle and the block kind out of the LOCATOR, the producer's own
    verbatim text out of `item_text.label` (not `text` — that is the published
    reading and a model may outbid it), and everything else out of `meta_json`.
    """
    steps = steps if steps is not None else work.layout_steps(
        ctx.pipeline, ctx.node["node_id"])
    for step, block_type in steps:
        rows = ctx.conn.execute(
            "SELECT i.id, i.locator, i.meta_json,"
            " COALESCE(it.label, '') AS label"
            " FROM items i LEFT JOIN item_text it"
            "   ON it.item_type = i.type AND it.item_id = i.id"
            "      AND it.step_key = ?"
            " WHERE i.parent_id = ? AND i.type = ? AND i.step_key = ?"
            " ORDER BY i.ordinal",
            (ctx.publisher(block_type), page_id, block_type, step)).fetchall()
        if not rows:
            continue
        out = []
        for r in rows:
            locator = _json_or(r["locator"], {})
            detail = _json_or(r["meta_json"], None)
            out.append({"id": r["id"], "type": block_type,
                        "kind": str(locator.get("kind") or "text"),
                        "source": str((detail or {}).get("source") or ""),
                        "text": r["label"] or "",
                        "bbox": (locator.get("x0"), locator.get("y0"),
                                 locator.get("x1"), locator.get("y1")),
                        "detail": detail})
        return out
    return []


def _json_or(raw, fallback):
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except ValueError:
        return fallback


@_executor("read.pair")
def _run_read_pair(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    """A reading is a part and a text. This is where the two are put together
    when they come from different steps.

    Nothing here invents a text. Every text in this corpus is already written
    against an item (`item_statements`, one row per item and step), so what a
    pairing can do is RE-ADDRESS one: say that the words written about that
    item are the reading of this one. The type relation decides how, and the
    registry already knows the relation:

    * the same type — adopt the row unchanged, under this step's key. The
      reading of record can then be this branch's without the branch owning a
      model.
    * a type BELOW this one — assemble: the pieces in their own order, joined
      by blank lines. Blocks into a page, pages into a file.
    * a type ABOVE this one — inherit: the parent's words become this item's
      reading. The page a figure was cut from is what a reader of the figure
      has to go on.

    Nearest first, like every other reading question (`work.reading_steps`):
    the first upstream step that has something for an item wins, so branch-
    routed producers covering disjoint items each answer for their own share.

    An item nobody has words for leaves by `empty` rather than by `out` with
    a blank reading: an empty row would shadow the step below it in the
    precedence, which is the rule `text.compose` had to learn as well.
    """
    steps = work.reading_steps(ctx.pipeline, ctx.node["node_id"])
    if not steps:
        return {}
    unit = ctx.item_type
    out: dict[int, str] = {}
    for item_id in item_ids:
        text = ""
        for key, produced in steps:
            if produced == unit:
                text = statements.text_of(ctx.conn, unit, item_id, key)
            elif content.descends_from(produced, unit):
                text = _assembled(ctx, unit, item_id, produced, key)
            elif content.descends_from(unit, produced):
                text = _inherited(ctx, unit, item_id, produced, key)
            if text:
                break
        if text:
            statements.put_reading(ctx.conn, unit, item_id, ctx.key, text)
        out[item_id] = "out" if text else "empty"
    ctx.conn.commit()
    return out


def _assembled(ctx: Ctx, unit: str, item_id: int, piece_type: str,
               key: str) -> str:
    """The readings of what lies below one item, in the order the pieces sit
    in — the same order they were made in (`items.ordinal`), because a page
    read out of its blocks upside down is not a reading of the page."""
    rows = ctx.conn.execute(
        """SELECT s.text AS text FROM items p
           JOIN item_statements s ON s.item_id = p.id AND s.item_type = p.type
                AND s.step_key = ?
           WHERE p.parent_id = ? AND p.type = ?
           ORDER BY p.ordinal""",
        (key, item_id, piece_type)).fetchall()
    return "\n\n".join((r["text"] or "").strip() for r in rows
                        if (r["text"] or "").strip())


def _inherited(ctx: Ctx, unit: str, item_id: int, parent_type: str,
               key: str) -> str:
    """What the item this one sits IN says. One step up the item tree, not the
    type tree: a figure's page is a row with an id, and the two are related by
    `items.parent_id` — or, for a part of a file, by the file it belongs to.
    """
    row = ctx.conn.execute(
        "SELECT parent_id, file_id FROM items WHERE id = ?", (item_id,)
    ).fetchone() if unit != content.FILE else None
    if row is None:
        return ""
    if row["parent_id"] is not None:
        text = statements.text_of(ctx.conn, parent_type, int(row["parent_id"]),
                                  key)
        if text:
            return text
    if parent_type == content.FILE and row["file_id"] is not None:
        return statements.text_of(ctx.conn, content.FILE, int(row["file_id"]),
                                  key)
    return ""


@_executor("text.compose")
def _run_text_compose(ctx: Ctx, page_ids: list[int]) -> dict[int, str]:
    """One reading covering all parts: per part the nearest upstream step that
    has something to say (`statements.pick_sql`).

    It used to pick by ROW EXISTENCE — a blank reading from the branch that
    handled the page beat a non-blank one from a branch that did not. Since the
    readings and the descriptions are one table there is one rule, and it is
    the descriptions' one: a step that ran and has nothing to say does not
    shadow the step below it. Routed producers cover disjoint parts, so the two
    rules differ only where two branches read the same part and the nearer one
    came back empty — and there the text is the better answer."""
    steps = work.statement_steps(ctx.pipeline, ctx.node["node_id"])
    if not steps:
        return {}
    joins, picked, params = statements.pick_sql(ctx.item_type, steps,
                                                alias="u")
    table, _id_col, type_where, type_params = work._from(ctx.item_type, alias="u")
    where = f" AND {type_where}" if type_where else ""
    ph = ",".join("?" for _ in page_ids)
    rows = ctx.conn.execute(
        f"SELECT u.id AS id, {picked} AS text FROM {table} u{joins}"
        f" WHERE u.id IN ({ph}){where}",
        (*params, *page_ids, *type_params)).fetchall()
    out: dict[int, str] = {}
    for r in rows:
        _write_page_text(ctx, r["id"], r["text"] or "")
        out[r["id"]] = "out"
    ctx.conn.commit()
    return out


@_executor("text.chunk")
def _run_text_chunk(ctx: Ctx, part_ids: list[int]) -> dict[int, str]:
    """Cut each part's reading of record into passages and make them items.

    The reading is the nearest upstream text (`statement_steps`, which is what
    every reader of a part resolves by), the cut is `executors.chunk` and the
    door is `items.make` — per PART, so a part cut again replaces exactly its
    own passages (guarantee 1) and takes their vectors and projection with
    them. Each passage gets its reading under this step's key, which is what
    the projection below publishes and embeds; the context line goes in as the
    item's `label`, and `store.item` embeds label and text as one string.

    The reading that was cut is recorded under this step's key as well — the
    part's own statement — because that is what the value-based completion
    compares against the reading of record (`work._composed_sql`): a better
    reading arriving later makes the part pending again, and the passages of
    the old one are replaced rather than kept.
    """
    from mpa_corpus import items as item_door
    steps = ctx.statement_steps()
    if not steps:
        return {}
    p = ctx.params
    unit = ctx.item_type
    publish = ctx.publisher(content.PASSAGE)
    with_context = bool(p.get("context", True))
    out: dict[int, str] = {}
    ph = ",".join("?" for _ in part_ids)
    rows = ctx.conn.execute(
        f"""SELECT i.id AS id, i.file_id AS file_id,
                   i.file_version AS file_version, i.locator AS locator,
                   COALESCE(NULLIF(d.filename, ''), d.name) AS filename
            FROM items i JOIN files d ON d.id = i.file_id
            WHERE i.id IN ({ph}) AND i.type = ?""",
        (*part_ids, unit)).fetchall()
    for row in rows:
        text = statements.of_record(ctx.conn, unit, int(row["id"]), steps)
        place = content.render_locator(
            unit, projection.decode_locator(row["locator"]))
        ctx.working_on(row["id"], row["filename"], place, row["file_id"])
        entries = _passage_entries(text, p, row["filename"] or "", place,
                                   with_context)
        made = item_door.make(
            ctx.conn, type_id=content.PASSAGE, file_id=int(row["file_id"]),
            file_version=int(row["file_version"] or 1), step_key=ctx.key,
            entries=entries, parent_id=int(row["id"]),
            publish_step=publish)
        for passage_id, entry in zip(made, entries):
            # Spelled as `items.make` wrote it, or the reading and the row
            # published from it would differ.
            statements.put_reading(ctx.conn, content.PASSAGE, passage_id,
                                   ctx.key, spell(entry["text"]))
        _write_page_text(ctx, int(row["id"]), text)
        out[int(row["id"])] = "out" if made else "empty"
    ctx.conn.commit()
    return out


def _passage_entries(text: str, p: dict, filename: str, place: str,
                     with_context: bool) -> list[dict]:
    """The `items.make` entries for one part's reading cut into passages."""
    from mpa_corpus.executors import chunk as chunking
    pieces = chunking.chunk_text(
        text, target_chars=int(p["target_chars"]),
        overlap_chars=int(p["overlap_chars"]),
        min_chars=int(p["min_chars"]))
    entries = []
    for index, piece in enumerate(pieces, 1):
        label = ""
        if with_context:
            label = chunking.context_line(
                filename, place,
                chunking.nearest_heading(text, piece["start"]))
        entries.append({
            "text": piece["text"], "label": label, "ordinal": index - 1,
            "locator": {"index": index},
            "meta": {"start": piece["start"], "end": piece["end"],
                     "context": label or None},
        })
    return entries


@_executor("docgraph.link")
def _run_docgraph_link(ctx: Ctx, page_ids: list[int]) -> dict[int, str]:
    """Semantic linking per part: the model sees the part's picture + the block
    inventory and returns ids and labels — headings, caption/reference/
    interpretation links, unit groupings, page-break flags. Validated against
    the block list; it can connect only what exists.

    It opened the PDF itself until 2026-08-25, purely to draw the page. It asks
    the type instead now (`visuals.png`), which is the same door a crop has
    used since the crops became the PDF plugin's — so this step works over any
    part type whose owner can draw one, and needs no format of its own.
    """
    import base64

    from mpa_corpus import links as item_links
    from mpa_corpus.executors import docgraph
    from mpa_corpus.llm import ollama_chat, strip_think
    steps = work.layout_steps(ctx.pipeline, ctx.node["node_id"])
    out: dict[int, str] = {}
    guard = _SliceGuard(ctx)
    def prepare():
        for item in _visuals(ctx, page_ids):
            ctx.working_on(item.id, item.filename, item.place, item.file_id)
            blocks = _blocks_of_page(ctx, item.id, steps)
            if not blocks:
                statements.put(ctx.conn, item.type, item.id, ctx.key,
                               _ROLE_STRUCTURE, detail={"blocks": 0})
                ctx.conn.commit()
                out[item.id] = "out"
                continue
            prompt = (ctx.params.get("prompt") or docgraph.DEFAULT_LINK_PROMPT
                      ).format(blocks=docgraph.render_block_list(
                          blocks, int(ctx.params["excerpt_chars"])))
            yield item, blocks, prompt

    def ask(source):
        item, blocks, prompt = source
        res = ollama_chat(prompt, images=[base64.b64encode(_png(ctx, item)).decode()],
                          model=ctx.params["model"], num_ctx=int(ctx.params["num_ctx"]),
                          num_predict=int(ctx.params["max_tokens"]),
                          sampling=_sampling(ctx, structured=True), structured=True)
        parsed = docgraph.parse_link_answer(strip_think(res.text), {b["id"] for b in blocks})
        if parsed is None:
            raise RuntimeError("link answer carries no readable JSON")
        return parsed, res.text

    with closing(compute(prepare(), ask, workers_for(ctx.kind))) as results:
        for result in results:
            item, blocks, _ = result.source
            if (unseen := _unseen(ctx, item, result)) is not None:
                statements.put(ctx.conn, item.type, item.id, ctx.key,
                               _ROLE_STRUCTURE,
                               detail={**unseen, "blocks": len(blocks)})
                guard.ok(item.id, answered=False)
                out[item.id] = "out"
                continue
            if result.error:
                guard.failed(item.id, result.error)
                continue
            parsed, answer = result.value
            block_type = blocks[0]["type"]
            item_links.put(ctx.conn, ctx.key, [
                {"from_type": block_type, "from_id": ln["from"],
                 "to_type": block_type, "to_id": ln["to"], "kind": ln["kind"]}
                for ln in parsed["links"]])
            detail = {**parsed, "blocks": len(blocks), "answer": answer.strip()[:4000],
                      "ms": result.ms}
            statements.put(ctx.conn, item.type, item.id, ctx.key, _ROLE_STRUCTURE, detail=detail)
            guard.ok(item.id)
            out[item.id] = "out"
    return out


#: What `docgraph.link` says about a part: how its blocks relate. A statement
#: with a role, like every other thing a step says about an item — it was a
#: table called `page_semantics`, whose whole shape was (item, step, detail).
_ROLE_STRUCTURE = "structure"

#: A block BELONGS to an evidence unit — the membership that resolves a unit
#: back to the blocks it was assembled from, and through them to the part they
#: sit on and their rectangle. It was `evidence_unit_blocks`, a table for the
#: one kind of membership the platform had; a link says the same thing, typed
#: at both ends, and is cleaned by the rule every other link is.
_LINK_MEMBER = "member_of"


def _page_semantics_of(ctx: Ctx, item_type: str, page_id: int,
                       link_step: str | None) -> dict | None:
    if not link_step:
        return None
    detail = statements.detail_of(ctx.conn, item_type, page_id, link_step)
    return detail if isinstance(detail, dict) else None


def _assembly_parts(ctx: Ctx, all_parts: list[int], part_type: str,
                    steps, link_step: str | None) -> tuple[list[dict], dict]:
    """The parts with blocks on them, as `assemble_document` reads them, and
    the item type of every block by its id."""
    parts, block_type_of = [], {}
    for part_id in all_parts:
        blocks = _blocks_of_page(ctx, part_id, steps)
        if not blocks:
            continue
        for step, block_type in steps:
            for b in blocks:
                block_type_of.setdefault(b["id"], block_type)
        parts.append({"part": part_id, "blocks": blocks,
                      "semantics": _page_semantics_of(
                          ctx, part_type, part_id, link_step)})
    return parts, block_type_of


def _assemble(p: dict, parts: list[dict]) -> dict:
    """`docgraph.assemble_document` under the node's parameters."""
    from mpa_corpus.executors import docgraph
    return docgraph.assemble_document(
        parts,
        max_unit_chars=int(p["max_unit_chars"]),
        min_unit_chars=int(p["min_unit_chars"]),
        table_rows=bool(p["table_rows"]),
        max_rows_per_table=int(p["max_rows_per_table"]),
        section_units=bool(p["section_units"]),
        section_excerpt_chars=int(p["section_excerpt_chars"]),
        max_context_chars=int(p["max_context_chars"]))


def _write_doc_sections(ctx: Ctx, file_id: int,
                        sections: list[dict]) -> dict[int, int]:
    """Replace the file's section tree under this step; the row id of each
    section by its index."""
    ctx.conn.execute(
        "DELETE FROM doc_sections WHERE file_id = ? AND step_key = ?",
        (file_id, ctx.key))
    section_ids: dict[int, int] = {}
    for idx, sec in enumerate(sections):
        cur = ctx.conn.execute(
            """INSERT INTO doc_sections (file_id, step_key, parent_id, level,
                   title, part_from, part_to, heading_block, seq)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (file_id, ctx.key,
             section_ids.get(sec["parent"]) if sec["parent"] is not None
             else None,
             sec["level"], sec["title"], sec["part_from"], sec["part_to"],
             sec["heading_block"], sec["seq"]))
        section_ids[idx] = cur.lastrowid
    return section_ids


def _evidence_by_parent(all_parts: list[int], units: list[dict],
                        section_ids: dict[int, int]
                        ) -> dict[int | None, list[dict]]:
    """The evidence entries for `items.make`, grouped by their parent part."""
    # Grouped by the part a unit BEGINS on, because that is its parent and
    # `make` replaces per parent. Every part gets a call, empty ones
    # included: a part that had units last run and none this one is only
    # cleared by being asked about.
    by_parent: dict[int | None, list[dict]] = {None: []}
    for part_id in all_parts:
        by_parent[part_id] = []
    for unit in units:
        entry = {
            "text": unit["text"],
            # What the MAKER knows — the caption, the section path — beside
            # what the corpus reads. Nothing supersedes it.
            "label": unit["title"] or "",
            "ordinal": len(by_parent.get(unit["part_from"], ())),
            "meta": {"kind": unit["kind"],
                     "context": unit["context"] or None,
                     "part_to": unit["part_to"],
                     "section": section_ids.get(unit["section"])
                     if unit["section"] is not None else None},
            "blocks": unit["blocks"],
        }
        by_parent.setdefault(unit["part_from"], []).append(entry)
    return by_parent


def _memberships(made: list[int], entries: list[dict],
                 block_type_of: dict) -> list[dict]:
    """The member links from each made unit's blocks to the unit."""
    membership = []
    for unit_id, entry in zip(made, entries):
        for seq, block_id in enumerate(entry["blocks"]):
            membership.append({
                "from_type": block_type_of.get(block_id, ""),
                "from_id": block_id,
                "to_type": content.EVIDENCE, "to_id": unit_id,
                "kind": _LINK_MEMBER, "detail": {"seq": seq}})
    return membership


@_executor("docgraph.assemble")
def _run_docgraph_assemble(ctx: Ctx, doc_ids: list[int]) -> dict[int, str]:
    """Deterministic fold of the per-part blocks + semantics into the section
    tree and the evidence units (`docgraph.assemble_document`).

    A unit is an ITEM since 2026-08-25 (`content.EVIDENCE`): a child of the
    part it begins on, not indexable and not citable, made through the one door
    every other item comes in by. Three consequences worth knowing before
    touching this:

      * There is no wholesale delete run any more. `items.make` replaces what
        THIS step made for THIS parent, in the same transaction, and dropping
        an item takes with it what was said about it, its projection, its
        vectors and every link touching it. That is guarantee 1, and it is why
        `make` is called for every part of the file — including the ones with
        nothing on them, which is how last run's units there are cleared.
      * Where a unit sits is `items.parent_id`. It was `page_from`, a number a
        retrieval hit was later resolved back through by looking for the part
        that carried that page.
      * `context` is the semantic enrichment and stays SEPARATE from the
        verbatim text, as it always has — in `meta`, beside the unit's kind and
        the part it runs to.
    """
    from mpa_corpus import items as item_door, links
    link = work.find_upstream(ctx.pipeline, ctx.node["node_id"], "docgraph.link")
    link_step = link["step_key"] if link else None
    steps = work.layout_steps(ctx.pipeline, ctx.node["node_id"])
    p = ctx.params
    out: dict[int, str] = {}
    ph = ",".join("?" for _ in doc_ids)
    for doc in ctx.conn.execute(
            f"SELECT id, filename, content_version FROM files WHERE id IN ({ph})",
            doc_ids):
        ctx.working_on(doc["id"], doc["filename"], doc_id=doc["id"])
        file_id, version = int(doc["id"]), int(doc["content_version"])
        part_type = (work.item_type(ctx.pipeline, link) if link
                     else content.PAGE)
        all_parts = _parts_of(ctx, file_id, part_type)
        parts, block_type_of = _assembly_parts(ctx, all_parts, part_type,
                                               steps, link_step)
        result = _assemble(p, parts)
        now = _now()
        section_ids = _write_doc_sections(ctx, file_id, result["sections"])
        by_parent = _evidence_by_parent(all_parts, result["units"],
                                        section_ids)
        membership: list[dict] = []
        made_units = 0
        for parent_id, entries in by_parent.items():
            made = item_door.make(
                ctx.conn, type_id=content.EVIDENCE, file_id=file_id,
                file_version=version, step_key=ctx.key,
                entries=[{k: v for k, v in e.items() if k != "blocks"}
                         for e in entries],
                parent_id=parent_id,
                publish_step=ctx.publisher(content.EVIDENCE))
            made_units += len(made)
            membership += _memberships(made, entries, block_type_of)
        links.add(ctx.conn, ctx.key,
                  [m for m in membership if m["from_type"]])

        ctx.conn.execute(
            """INSERT OR REPLACE INTO doc_graphs (file_id, step_key, sections,
                   units, links, created_at) VALUES (?,?,?,?,?,?)""",
            (file_id, ctx.key, len(result["sections"]), made_units,
             result["links"], now))
        ctx.conn.commit()
        out[file_id] = "out"
    return out


def _unembedded_evidence(ctx: Ctx, file_id: int, assemble_step: str) -> list:
    """The evidence units of one file's assembly that have no vector under
    this step yet, with their published text."""
    vectors, id_col = content.derived(content.EVIDENCE).vectors
    return ctx.conn.execute(
        f"""SELECT i.id, i.meta_json, COALESCE(it.text, '') AS text
            FROM items i LEFT JOIN item_text it
              ON it.item_type = i.type AND it.item_id = i.id
                 AND it.step_key = ?
            WHERE i.file_id = ? AND i.type = ? AND i.step_key = ?
              AND NOT EXISTS (SELECT 1 FROM {vectors} v
                              WHERE v.item_type = i.type
                                AND v.{id_col} = i.id
                                AND v.step_key = ?)
            ORDER BY i.id""",
        (ctx.publisher(content.EVIDENCE), file_id, content.EVIDENCE,
         assemble_step, ctx.key)
    ).fetchall()


def _evidence_batches(ctx: Ctx, rows: list, batch: int,
                      include_context: bool, max_chars: int):
    """Yield each batch of units with its vectors, embedded as it is asked
    for."""
    from mpa_corpus import embed as embeddings
    for i in range(0, len(rows), batch):
        chunk = rows[i:i + batch]
        texts = [embeddings.evidence_embed_text(
            {"text": r["text"],
             "context": (_json_or(r["meta_json"], {}) or {}).get("context")},
            include_context=include_context, max_chars=max_chars)
            for r in chunk]
        vecs = embeddings.embed_texts(
            texts, model=ctx.params["model"],
            num_ctx=int(ctx.params["num_ctx"]))
        yield chunk, vecs


@_executor("embed.evidence")
def _run_embed_evidence(ctx: Ctx, doc_ids: list[int]) -> dict[int, str]:
    """Embed the evidence units of a document (verbatim text + the separately
    stored context, capped) — the fine-grained dense channel beside the part's
    own vector. Marker per document when every unit carries one.

    Into `item_vectors`, keyed by (type, id) like every other embedding, since
    2026-08-25. It had a table of its own, `evidence_vectors`, with a bare
    `evidence_id` — the last of the narrow vector tables, and the reason the
    matrix loader knew a fourth name and the fusion carried an arm wired by
    hand.

    Still a node of its own, and deliberately: it runs over a FILE and picks
    the units of one assembly step, where `store.item` runs over the items of
    a type the topology resolved. What they share is the table they write to,
    which is what `graph.vector_channels` reads.
    """
    from mpa_corpus import visuals
    assemble = work.find_upstream(ctx.pipeline, ctx.node["node_id"],
                                  "docgraph.assemble")
    if assemble is None:
        return {}
    include_context = bool(ctx.params["include_context"])
    max_chars = int(ctx.params["max_chars"])
    from mpa_corpus import runtime
    batch = max(int(ctx.params["batch"]), runtime.config().embedding_batch_size)
    out: dict[int, str] = {}
    waiting = 0
    guard = _SliceGuard(ctx)
    ph = ",".join("?" for _ in doc_ids)
    for doc in ctx.conn.execute(
            f"SELECT id, filename FROM files WHERE id IN ({ph})", doc_ids):
        ctx.working_on(doc["id"], doc["filename"], doc_id=doc["id"])
        rows = _unembedded_evidence(ctx, doc["id"], assemble["step_key"])
        try:
            for chunk, vecs in _evidence_batches(ctx, rows, batch,
                                                 include_context, max_chars):
                visuals.store_vectors(ctx, content.EVIDENCE,
                                      visuals.TEXT_CHANNEL,
                                      [(r["id"], v) for r, v in zip(chunk, vecs)])
        except Exception as exc:   # noqa: BLE001
            guard.failed(doc["id"], exc)
            continue
        ctx.conn.execute(
            """INSERT OR REPLACE INTO doc_evidence_vectors (file_id, step_key,
                   created_at) VALUES (?,?,?)""",
            (doc["id"], ctx.key, _now()))
        guard.ok(doc["id"])
        out[doc["id"]] = "out"
    return out


@_executor("embed.visual")
def _run_embed_visual(ctx: Ctx, item_ids: list[int]) -> dict[int, str]:
    """Visual embedding of a picture — finds a diagram by what it SHOWS,
    complementing the description embedding. Works on a PDF crop and on a
    photograph that arrived as its own file alike: both answer `visuals.png`,
    and the model behind this has never known the difference."""
    from mpa_corpus import visual, visuals
    out: dict[int, str] = {}
    guard = _SliceGuard(ctx)
    def ask(item):
        return visual.embed_images([_png(ctx, item)], model=ctx.params["model"])[0]

    with closing(compute(_visuals(ctx, item_ids), ask, workers_for(ctx.kind))) as results:
        for result in results:
            item = result.source
            ctx.working_on(item.id, item.filename, item.place, item.file_id)
            if (unseen := _unseen(ctx, item, result)) is not None:
                # No vector to store: the outcome row settles it
                # (`work._done_clause`), and it does not arrive downstream.
                ctx.record(ctx.target_kind, item.id, visuals.UNSEEN, unseen)
                guard.ok(item.id, answered=False)
                out[item.id] = visuals.UNSEEN
                continue
            if result.error:
                guard.failed(item.id, result.error)
                continue
            visuals.store_vectors(ctx, ctx.item_type, visuals.VISUAL_CHANNEL,
                                  [(item.id, result.value)])
            guard.ok(item.id)
            out[item.id] = "out"
    return out


# Pass-through kinds: nothing to execute, they only shape the graph.
for _kind in ("source.documents", "merge"):
    _EXECUTORS[_kind] = lambda ctx, ids: {}
