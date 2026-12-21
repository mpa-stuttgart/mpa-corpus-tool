/**
 * What a step surface on the runs page reads on demand: failed items, the
 * trouble per document, the human-review queue, stored results, a trace, a
 * vector. Re-exported by `./runs`.
 */
/* --- failed items ------------------------------------------------------------
 *
 * A step that used up an item's attempt budget writes a final error row, and
 * the item stops being pending — otherwise a poison item would be retried
 * forever. That is the right default and a dead end: the usual cause is a model
 * that was down for ten minutes. So the failures are readable (with the report
 * page and the crop they belong to) and can be put back into the queue.
 */
export interface StepErrorItem {
    target_kind: string;
    target_id: number;
    /** `error` = budget spent and out of the queue, `attempt` = still pending. */
    outcome: string;
    attempts: number;
    error: string;
    /** Collapsed message key — the bucket this failure shares with its like. */
    group: string;
    at: string;
    figure_id?: number | null;
    /** The content type of the failed item — `mpa/figure` for a crop, a
     *  plugin's own for anything it made. Decides where its picture comes
     *  from (`pictureUrl`). */
    item_type?: string | null;
    place?: string | null;
    doc_id?: number | null;
    filename?: string | null;
    /** The project holding the file — what the host opens it in. */
    project_id?: number | null;
}

export interface StepErrorGroup {
    group: string;
    /** One real message from the bucket, as an example. */
    message: string;
    count: number;
}

export interface StepErrors {
    node_id: string;
    label: string | null;
    kind: string;
    /** Finally failed — these are the ones that need a person. */
    total: number;
    /** Still pending, but carrying failed attempts. */
    retrying_total: number;
    /** True when the picture was drawn from a sample of a much larger pile. */
    sampled: boolean;
    groups: StepErrorGroup[];
    items: StepErrorItem[];
    retrying: StepErrorItem[];
}

/* --- the same trouble, seen from the document -------------------------------
 *
 * Per step the question is "what is failing here". From the corpus it is "which
 * reports are giving trouble" — the same failures grouped by the document their
 * item belongs to, across every step of the pipeline. The item ids travel with
 * it, so putting a whole report back into the queue is the ordinary per-step
 * retry, once per affected step.
 */
export interface ProblemStep {
    node_id: string;
    label: string | null;
    kind: string;
    errors: number;
    retrying: number;
    target_ids: number[];
}

export interface ProblemDocument {
    doc_id: number;
    filename: string;
    /** The project holding the file — what the host opens it in. */
    project_id?: number | null;
    errors: number;
    retrying: number;
    last_at: string;
    steps: ProblemStep[];
}

/** One step with trouble, its failures beside what it finished: a handful of
 *  errors under a step that finished thousands is not a step that is failing. */
export interface ProblemStepSummary {
    node_id: string;
    label: string | null;
    kind: string;
    errors: number;
    retrying: number;
    /** Items the step finished; null while that has not been counted. */
    done: number | null;
    last_at: string;
}

export interface ProblemDocuments {
    documents: ProblemDocument[];
    total: number;
    sampled: boolean;
    steps?: ProblemStepSummary[];
}

/** What goes back into the queue: named items, one error group, or everything. */
export type StepRetry =
    | { target_ids: number[] }
    | { group: string }
    | { everything: true };

/* --- human review ------------------------------------------------------------
 *
 * A `human.review` step is the one step the worker never runs: its queue is
 * derived like all other open work and waits for a person. The endpoints under
 * these types are that person's surface — see what is queued with every stored
 * statement about the figure, then decide. The decision routes the item out of
 * the step through the chosen port (accepted/corrected/rejected), exactly like
 * any other outcome.
 */

/** One stored statement about a queued figure, named after the step that made
 *  it (the crosscheck's comparison sentence travels along — it is what put the
 *  item into the queue). */
export interface ReviewStatement {
    node_id: string;
    label: string | null;
    kind: string;
    role: string;
    text: string | null;
    verdict: string | null;
    comparison: string | null;
    at: string;
}

export interface ReviewDecisionInfo {
    outcome: string;
    decided_by: string | null;
    /** Adopted wholesale (the "everything in first" pass), not considered —
     *  what the later rework pass filters by. */
    bulk?: boolean;
    at: string;
}

/** One declared fact about a queued report, and who says what about it.
 *
 *  Every DECLARED field appears, not only the stated ones: a correction may
 *  fill a fact nothing has said yet, which is exactly the case a person is
 *  there to settle. */
export interface ReviewFact {
    field: string;
    name: Record<string, string>;
    type: string;
    vocabulary: string;
    /** What the projection would publish if this step stayed silent — the
     *  machine's answer, and the thing being reviewed. */
    live: string[];
    /** The same values broken out per step: "the register says one thing and
     *  the model another" is the whole reason somebody is looking. */
    said: { node_id: string; label: string | null; kind: string;
            values: string[] }[];
}

export interface ReviewItem {
    figure_id: number;
    /** What kind of item this actually is. A human-review step works on
     *  whatever its branch produced — a crop out of a PDF or a plugin's
     *  photograph — and the two get their pictures from different addresses.
     *  The field is still called `figure_id` because that is what the decision
     *  endpoint takes back; it is the ITEM's id. */
    item_type?: string;
    figure_kind: string | null;
    caption: string | null;
    ref_no: string | null;
    /** Null for an item that sits on no page — a picture that IS its file. No
     *  page number is invented for it. */
    place: string;
    doc_id: number;
    filename: string;
    statements: ReviewStatement[];
    /** An ATTRIBUTE queue's subject is a file, and what is reviewed about it
     *  is its facts rather than a statement. Empty for a picture queue. */
    facts: ReviewFact[];
    /** Null while the item is still open. */
    decision: ReviewDecisionInfo | null;
}

export interface ReviewQueue {
    node_id: string;
    label: string | null;
    kind: string;
    /** What is being reviewed: `mpa/file` for an attribute queue, an item type
     *  for a picture one. The step declares it (`work.item_type`), so the
     *  surface asks the queue rather than the node's name. */
    subject: string;
    pending_total: number;
    decided_total: number;
    counts: Record<string, number>;
    /** True when more is open than the fetched page shows. */
    sampled: boolean;
    open: ReviewItem[];
    decided: ReviewItem[];
}

export type ReviewDecision =
    | {
          figure_id: number;
          decision: "accepted" | "corrected" | "rejected" | "reopen";
          /** A picture queue's correction: the endorsed text. */
          text?: string;
          /** A FILE queue's correction: what the report really says, per
           *  field. Only `corrected` carries one — accepting means the
           *  machine's answer stands, and pinning a copy of it would outvote
           *  the next extraction with a snapshot of the one before it. */
          values?: Record<string, string[]>;
      }
    /** Wholesale: every open item adopts its most refined statement, so the
     *  corpus is complete first and the rework happens on decided items. */
    | { decision: "accepted"; all_open: true };

/* --- Step results: every result openable ---------------------------------- */

/** The stored output of one item at one step, shaped per completion kind
 *  (page text, metadata, statement, outcome, vector, rendition). */
export interface StepOutput {
    kind: "text" | "attributes" | "statement" | "outcome" | "vector" | "rendition"
        | "detect" | "vector_set" | "semantics" | "docgraph";
    at?: string | null;
    /** kind=text | statement: the stored text (a preview in lists). */
    text?: string | null;
    char_count?: number | null;
    /** kind=statement */
    role?: string | null;
    verdict?: string | null;
    comparison?: string | null;
    /** kind=attributes: what the step SAID about the file, by field id.
     *  Four named columns of `doc_meta` plus the categories of `doc_tags`
     *  until 2026-08-25 — one built-in step's own tables, so the two
     *  rule-based attribute steps showed nothing here and a plugin's
     *  extraction could not appear at all. */
    fields?: { field: string; values: string[] }[];
    /** kind=attributes: where the excerpts came from, in the words of the type
     *  that owns them ("S. 1, S. 2"). A note about the CALL, not a fact. */
    source_parts?: string | null;
    raw_json?: string | null;
    /** kind=outcome */
    outcome?: string | null;
    detail?: Record<string, unknown> | null;
    ms?: number | null;
    /** kind=vector */
    dim?: number | null;
    model?: string | null;
    /** kind=rendition: the whole file said again — an OCR'd scan, a preview.
     *  `rendition` is the word whoever made it chose; `live` says whether a
     *  reader is served THIS one. Was `kind=ocr`, a shape for the one built-in
     *  step that made one. */
    rendition?: string | null;
    blob_key?: string | null;
    media_type?: string | null;
    live?: boolean | null;
    note?: string | null;
    /** kind=detect: crops found on the page. */
    figures?: number | null;
    /** kind=detect, full output only: the detections themselves. */
    detected?: {
        figure_id: number;
        item_type: string;
        figure_kind: string;
        caption: string | null;
        ref_no: string | null;
    }[];
    /** kind=vector_set (evidence embedding): unit vectors stored per report. */
    count?: number | null;
    /** kind=semantics | docgraph: the document-graph counters. */
    links?: number | null;
    units?: number | null;
    sections?: number | null;
    headings?: number | null;
    /** kind=text at a layout step: blocks stored alongside the page text. */
    blocks?: number | null;
    block_list?: {
        block_id: number;
        block_kind: string;
        source: string;
        bbox: number[];
        text: string | null;
    }[];
    /** kind=semantics */
    continues_prev?: boolean | null;
    continues_next?: boolean | null;
    /** kind=docgraph, full output only: the assembled units. */
    unit_list?: {
        evidence_id: number;
        unit_kind: string | null;
        title: string | null;
        /** Where the unit begins, in the words of the type that owns the part
         *  it sits on. It was `pages`, a pair of numbers out of a table of its
         *  own — an evidence unit is an item since 2026-08-25 and sits where
         *  its parent sits. */
        place: string;
        text: string | null;
    }[];
}

export interface StepResultItem {
    target_id: number;
    figure_id: number | null;
    /** The content type these items are — the node instance's, resolved from
     *  the graph. A vision step declares a FACET rather than a type, so this
     *  is `mpa/figure` for one describe node and a plugin's picture type for
     *  another in the same pipeline. It is what `pictureUrl` needs to know
     *  where a thumbnail comes from. */
    item_type?: string;
    place: string;
    filename: string | null;
    doc_id: number | null;
    output: StepOutput | null;
}

export interface StepResults {
    node_id: string;
    label: string | null;
    kind: string;
    input_type: string;
    total: number;
    offset: number;
    limit: number;
    items: StepResultItem[];
}

/** The report page, crop or document one real example belongs to. */
export interface StepExampleItem {
    target_id: number;
    figure_id: number | null;
    /** Which type it is — one door for the picture of any item. Resolved by
     *  the server, because a step's declared input may be a FACET. */
    item_type: string;
    caption: string | null;
    place: string;
    filename: string | null;
    doc_id: number | null;
    /** source.documents only: how many parts the file is divided into, and
     *  WHICH kind of part — the word beside the number comes from the type
     *  (`contentTypeUnit`), because 12 is 12 pages for a report and 12 sheets
     *  for a spreadsheet. Was `pages` until 2026-08-25. */
    parts: number | null;
    part_type: string | null;
}

/** ONE real stored result of a step — the example behind an editor card:
 *  which item, what the step read, what it stored. `offset` cycles. */
export interface StepExample {
    node_id: string;
    kind: string;
    input_type: string;
    /** False for pure topology (merge): nothing is computed or stored. */
    supported: boolean;
    total: number;
    offset: number;
    item: StepExampleItem | null;
    step: TraceStep | null;
}

/** One step of an item's trace: the stored result IN FULL plus the input the
 *  step read — the check that a number on the graph means what it claims. */
export interface TraceStep {
    node_id: string;
    label: string | null;
    kind: string;
    input_type: string;
    target_id: number;
    status: "done" | "open" | "error" | "retrying";
    error: string | null;
    output: StepOutput | null;
    input: {
        pages?: { place: string; text: string }[];
        context?: string;
        previous?: string;
        structure?: string;
        embedded_text?: string;
        page_image?: string;
        /** The picture the step was handed — the page render, the crop, the
         *  photograph. Shown inline, because for a transcription or a
         *  description it IS the input, and a reading cannot be judged against
         *  a page nobody can see. */
        image_url?: string;
        /** A step whose code is in another process: which plugin, and the
         *  request the host sent it — `remote.build_request` verbatim, not a
         *  description of it. Every plugin step showed nothing here until
         *  2026-08-31, this being a branch per built-in kind. */
        plugin?: string;
        payload?: Record<string, unknown>;
        /** Admin only: the parameters the step ran with. A plugin's carry its
         *  prompts, so they follow the same rule prompts do. */
        params?: Record<string, unknown>;
        /** Admin only: the rendered prompt the model was given, verbatim. */
        prompt?: string;
        /** Admin only, crosscheck: the second (comparison) prompt. */
        compare_prompt?: string;
        error?: string;
    } | null;
}

export interface ItemTrace {
    pipeline_id: number;
    /** The value `step_results.target_kind` holds. A closed union no
     *  longer: the three built-ins keep the words they were written with,
     *  anything a plugin adds carries its own type id. */
    target_kind: string;
    target_id: number;
    /** The content type id behind `target_kind` — `mpa/figure` for a crop, a
     *  plugin's own for anything it made. */
    item_type?: string;
    doc_id: number | null;
    filename: string | null;
    /** The project holding the file — what the host opens it in. */
    project_id?: number | null;
    place: string;
    /** The picture this trace is about, whatever kind it is. Still called
     *  `figure` because that is the field the panel has always read; a
     *  photograph fills the same shape and says so in `item_type`. */
    figure: { figure_id: number; figure_kind: string; caption: string | null;
              ref_no: string | null; item_type?: string } | null;
    /** What the corpus HOLDS about this item — the text of record and the
     *  vectors over it. Null for something the corpus does not publish (a
     *  whole file, an item type nobody registered).
     *
     *  Before the steps, because the steps answer "how did it get there" and
     *  this answers "what is there": the view showed six step outputs and
     *  never the state they add up to. */
    published: {
        text: string;
        label: string;
        chars: number;
        indexed: boolean;
        vectors: ItemVector[];
    } | null;
    steps: TraceStep[];
}

export interface VectorNeighbor {
    target_id: number;
    figure_id: number | null;
    doc_id: number | null;
    /** The project its file sits in. A reader is reached by file id alone; the
     *  file's DIVISION is reached through the page that draws the project's
     *  tree, and a neighbour may be any file of the corpus. */
    project_id: number | null;
    filename: string | null;
    place: string;
    score: number;
    preview: string | null;
}

/** ONE stored vector, opened: components, norm, the exact embedded text and
 *  the nearest neighbours in the same vector set. */
/** One vector that exists over an item — presence and provenance, never the
 *  numbers. "There is a vector of this text, made by this step, with this
 *  model" is what a person reading a report wants; the components are a
 *  debugging view and live where debugging lives. */
export interface ItemVector {
    channel: "text" | "visual";
    step_key: string;
    /** Switched off by an operator: still stored, no longer ranked. Per
     *  vector, because the two channels are switched separately — a bad visual
     *  embedding over a good description is a real thing to turn off. */
    excluded: boolean;
    model: string | null;
    dim: number;
    /** Where to open the neighbours. Null for a key no graph knows any more —
     *  then the chip is not clickable, which is better than a link that 404s.
     *  Resolved from the drafts AND from every run's own graph, so a vector
     *  made by a version somebody has since edited still names its step. */
    pipeline_id: number | null;
    node_id: string | null;
    /** The run whose version owns the key, null when the draft does. A node id
     *  means a different step under a different version, so the neighbours are
     *  asked of the one that made this vector. */
    run_id: number | null;
    step_label: string | null;
}

/** What one piece of a file SAYS, as one publishing step published it.
 *
 *  There may be several: two pipelines publish two readings of the same item
 *  (2026-08-26), and a retired key inside its grace day is another. Exactly
 *  one is `live` — the one the corpus answers with in the data state being
 *  looked at — and the rest are real, addressable and read by nobody.
 *
 *  It OWNS the vector made under the same key. One step publishes the text and
 *  embeds it since 2026-08-28, so the two are one thing here and one switch. A
 *  vector whose key published no reading is not in here; it stands on its own
 *  in `FileItem.vectors`. */
export interface ItemReading {
    step_key: string;
    step_label: string;
    pipeline_id: number | null;
    node_id: string | null;
    run_id: number | null;
    /** The reading the corpus answers with in this data state. */
    live: boolean;
    preview: string;
    truncated: boolean;
    chars: number;
    label: string;
    /** A layout block is real, addressable and deliberately not a search hit;
     *  saying so is the difference between "nothing found it" and "nothing was
     *  meant to". */
    indexed: boolean;
    /** Switched off by an operator: still drawn here, no longer found. */
    excluded: boolean;
    vector: ItemVector | null;
}

/** One piece of a file, as the corpus holds it. */
export interface FileItem {
    id: number;
    type: string;
    parent_id: number | null;
    ordinal: number;
    locator: Record<string, unknown>;
    /** Where it sits, IN WORDS, rendered by the type that owns the address. */
    place: string;
    /** What its MAKER already knew — a caption, a sheet name. Nothing
     *  supersedes it. */
    label: string;
    /** Everything it says, one entry per publishing step, live one first. */
    readings: ItemReading[];
    made_by: string;
    has_blob: boolean;
    /** What is left after the readings have taken theirs: a picture's visual
     *  embedding, and any key that published nothing. */
    vectors: ItemVector[];
    children: FileItem[];
}

/** How a file was divided, and what hangs under each piece. */
export interface FileItems {
    file_id: number;
    name: string;
    media_type: string;
    version: number;
    parts: number;
    part_type: string;
    items: FileItem[];
}

export interface VectorInfo {
    target_id: number;
    model: string;
    dim: number;
    at: string;
    norm: number;
    min: number;
    max: number;
    mean: number;
    values: number[];
    values_shown: number;
    embedded_text: string;
    neighbors: VectorNeighbor[];
}

/** Which of the three ways an item takes part in an answer is being switched:
 *  the published reading, its vector, the picture's vector. A vector CHIP says
 *  "text" for the first vector set — the collision is only in the word.
 *
 *  Sent as a LIST: a reading and the vector made of it are one switch, because
 *  they are one step's work under one key. */
export type ExclusionChannel = "text" | "vector" | "visual";

export type StepRecompute =
    | { target_ids: number[] }
    | { everything: true };

/** The text the correction editor starts from: the most refined statement the
 *  pipeline produced — the quality analysis if there is one, the first
 *  interpretation otherwise, any statement with text as a last resort. */
export function reviewPrefill(item: ReviewItem): string {
    const order = ["review", "interpret", "crosscheck", "structure"];
    for (const role of order) {
        const s = item.statements.find((x) => x.role === role && x.text);
        if (s?.text) return s.text;
    }
    return item.statements.find((s) => s.text)?.text ?? "";
}
