/**
 * The analysis methods side by side — the pure half of the `/compare/methods`
 * tab: the payload of `GET /api/admin/methods`, which run stands for a method
 * by default, the feature rows a comparison is read in, which of them differ,
 * and the plain-language description of one run.
 *
 * Everything that names something goes through a {@link Namer}, so the
 * derivations stay testable without a component and the words stay in the
 * catalogue.
 */

export interface MethodSource {
    node_id: string;
    kind: string;
    label: string;
    model: string;
    /** Rows this step has stated (`item_statements`) — pages it has read. */
    readings: number;
}

export interface MethodTexts {
    texts: number;
    /** Published texts under the vector's threshold: they get no vector. */
    short: number;
    /** Published texts longer than the vector sees (`max_chars`). */
    clipped: number;
    mean_chars: number;
}

export interface MethodChannel {
    node_id: string;
    kind: string;
    label: string;
    step_key: string;
    embed: boolean;
    model: string;
    /** The content type the vectors are of. */
    item_type: string;
    /** The content type one item of the step's WORK is (a file for evidence). */
    unit: string;
    total: number | null;
    done: number | null;
    pending: number | null;
    errors: number;
    max_chars: number | null;
    min_chars: number | null;
    sources: MethodSource[];
    texts: MethodTexts | null;
    vectors: number;
    vector_model: string;
    dim: number;
    /** Other runs that hold the very same vectors (same step key). */
    shared_with?: number[];
}

export interface MethodRouter {
    node_id: string;
    kind: string;
    label: string;
    outcomes: Record<string, number>;
}

export interface MethodModel {
    node_id: string;
    kind: string;
    label: string;
    model: string;
}

export interface MethodSteps {
    counted: number;
    open: number;
    failed: number;
    pending: number;
    errors: number;
}

export interface MethodRetrieval {
    mode: string;
    reranker_model: string;
    rerank_candidates: number;
    vl_reranker_model: string;
}

export type MethodVerdict =
    | "complete" | "running" | "incomplete" | "failures" | "empty" | "unknown";

export interface MethodRun {
    run_id: number;
    number: number;
    pipeline_id: number;
    pipeline: string;
    status: string;
    started_at: string | null;
    finished_at: string | null;
    used: boolean;
    current: boolean;
    selectable: boolean;
    graph: boolean;
    node_count: number;
    channels: MethodChannel[];
    routers: MethodRouter[];
    models: MethodModel[];
    steps: MethodSteps | null;
    retrieval: MethodRetrieval | null;
    verdict: MethodVerdict;
    /** Why this run could not be read, "" when it could. */
    error?: string;
}

export interface MethodPipeline {
    id: number;
    name: string;
    description: string;
    paused: boolean;
    head: {
        current_run_id: number | null;
        current_number: number | null;
        /** Counted only when the head is no run's graph. */
        channels: MethodChannel[];
    };
}

export interface MethodContentType {
    id: string;
    name: Record<string, string>;
    name_plural: Record<string, string>;
}

export interface MethodsOverview {
    generated_at: string;
    used_run_id: number | null;
    active_pipeline_id: number | null;
    pipelines: MethodPipeline[];
    runs: MethodRun[];
    content_types: MethodContentType[];
    /** A count is under way; what is here is the last one (or nothing). */
    computing?: boolean;
    /** Why the last count failed, "" when it did not. */
    error?: string;
}

/** How the derivations name things — injected, so they need no component. */
export interface Namer {
    t: (key: string, params?: Record<string, unknown>) => string;
    /** A node kind as the pipeline editor calls it. */
    kind: (kind: string) => string;
    /** A content type in the plural ("Seiten"). */
    type: (id: string) => string;
    /** A count in the reader's locale. */
    n: (value: number) => string;
}

export const EMBEDDING_KINDS = ["store.item", "embed.evidence", "embed.visual"] as const;

/** "Standard · Lauf 3" — the same shape `runLabel` gives a data state. */
export function runName(run: Pick<MethodRun, "pipeline" | "number">, t: Namer["t"]): string {
    return t("methods.runName", { pipeline: run.pipeline, number: run.number });
}

/**
 * The run each method is compared by, one per pipeline: the version of its
 * draft (what the catalog evaluation reads), else the newest run that has a
 * graph. The ledger arrives newest first.
 */
export function defaultColumns(overview: MethodsOverview): number[] {
    const out: number[] = [];
    for (const pipeline of overview.pipelines) {
        const own = overview.runs.filter((r) => r.pipeline_id === pipeline.id && r.graph);
        const current = own.find((r) => r.current);
        const pick = current ?? own[0];
        if (pick) out.push(pick.run_id);
    }
    return out;
}

/** Vectors a channel should have and does not: items in its scope minus the
 *  vectors stored. Only for a channel whose items ARE what it embeds — the
 *  evidence step works per file and embeds per unit, so there is no such
 *  difference to take there. */
export function missingVectors(ch: MethodChannel): number | null {
    if (!ch.embed || ch.total === null || ch.unit !== ch.item_type) return null;
    return Math.max(0, ch.total - ch.vectors);
}

/** Share of the scope that has a vector, 0–100; null where it has no meaning. */
export function vectorShare(ch: MethodChannel): number | null {
    const missing = missingVectors(ch);
    if (missing === null || !ch.total) return null;
    return Math.round(((ch.total - missing) / ch.total) * 1000) / 10;
}

/** A router's outcomes, largest first, as "native 10.256 · vlm 1.146". */
export function outcomeLine(router: MethodRouter, n: Namer["n"]): string {
    return Object.entries(router.outcomes)
        .sort((a, b) => b[1] - a[1])
        .map(([port, count]) => `${port} ${n(count)}`)
        .join(" · ");
}

export type FeatureGroup = "text" | "vectors" | "models" | "search" | "graph";

export interface FeatureRow {
    key: string;
    group: FeatureGroup;
    label: string;
    /** One display value per column; "—" where a run has no such thing. */
    values: string[];
    /** A difference in HOW the method works, not in how much it holds. */
    structural: boolean;
    differs: boolean;
    /** For count rows: the largest relative spread between columns, 0–1. */
    spread: number;
    /** Raw numbers behind a count row, per column (null = none). */
    numbers?: (number | null)[];
}

const DASH = "—";

function channelKey(ch: MethodChannel): string {
    return `${ch.kind}|${ch.item_type}`;
}

/** What a channel's vectors are of: "Seiten", "Belegstellen", "Bildvektoren
 *  (Abbildungen)". */
export function channelName(ch: MethodChannel, name: Namer): string {
    if (ch.kind === "embed.evidence") return name.t("methods.channel.evidence");
    if (ch.kind === "embed.visual") {
        return name.t("methods.channel.visual", { type: name.type(ch.item_type) });
    }
    return name.type(ch.item_type);
}

function sourceLine(ch: MethodChannel, name: Namer): string {
    if (!ch.sources.length) return name.t("methods.value.ownText");
    return ch.sources
        .map((s) => s.model
            ? name.t("methods.value.sourceModel", { step: name.kind(s.kind), model: s.model,
                                                     n: name.n(s.readings) })
            : name.t("methods.value.source", { step: name.kind(s.kind),
                                                n: name.n(s.readings) }))
        .join("; ");
}

function spreadOf(numbers: (number | null)[]): number {
    const present = numbers.filter((x): x is number => x !== null);
    if (present.length < 2) return 0;
    const max = Math.max(...present);
    const min = Math.min(...present);
    return max === 0 ? 0 : (max - min) / max;
}

/**
 * The comparison as rows: one per feature, one value per column. A row
 * `differs` when its values are not all the same; `structural` rows are about
 * how a method works (text source, model, dimension, how much text a vector
 * sees, retrieval), the rest about how much it holds.
 */
export function featureRows(columns: MethodRun[], name: Namer): FeatureRow[] {
    const rows = new Map<string, FeatureRow>();
    const width = columns.length;

    function row(key: string, group: FeatureGroup, label: string,
                 structural: boolean): FeatureRow {
        let r = rows.get(key);
        if (!r) {
            r = { key, group, label, values: Array(width).fill(DASH), structural,
                  differs: false, spread: 0 };
            rows.set(key, r);
        }
        return r;
    }

    function count(key: string, group: FeatureGroup, label: string, col: number,
                   value: number, text: string) {
        const r = row(key, group, label, false);
        r.numbers ??= Array(width).fill(null);
        r.numbers[col] = value;
        r.values[col] = text;
    }

    /** The rows one channel of a run contributes, in column `col`. */
    function channelRows(ch: MethodChannel, col: number) {
        const key = channelKey(ch);
        const what = channelName(ch, name);
        if (ch.kind === "store.item") {
            row(`source:${key}`, "text", name.t("methods.feature.source", { what }), true)
                .values[col] = sourceLine(ch, name);
        }
        row(`model:${key}`, "vectors", name.t("methods.feature.model", { what }), true)
            .values[col] = ch.embed ? (ch.model || ch.vector_model || DASH)
                                    : name.t("methods.value.noVector");
        if (ch.embed) {
            row(`dim:${key}`, "vectors", name.t("methods.feature.dim", { what }), true)
                .values[col] = ch.dim ? name.n(ch.dim) : DASH;
            count(`vectors:${key}`, "vectors", name.t("methods.feature.vectors", { what }),
                  col, ch.vectors,
                  ch.total !== null && ch.unit === ch.item_type
                      ? name.t("methods.value.ofScope", { n: name.n(ch.vectors),
                                                          total: name.n(ch.total) })
                      : name.n(ch.vectors));
        }
        if (ch.kind === "store.item" && ch.embed && ch.max_chars) {
            row(`window:${key}`, "vectors", name.t("methods.feature.window", { what }), true)
                .values[col] = name.t("methods.value.window", {
                    max: name.n(ch.max_chars), min: name.n(ch.min_chars ?? 1) });
        }
        if (ch.texts && ch.embed) {
            count(`clipped:${key}`, "vectors", name.t("methods.feature.clipped", { what }),
                  col, ch.texts.clipped, name.n(ch.texts.clipped));
            count(`short:${key}`, "vectors", name.t("methods.feature.short", { what }),
                  col, ch.texts.short, name.n(ch.texts.short));
            count(`mean:${key}`, "text", name.t("methods.feature.mean", { what }),
                  col, ch.texts.mean_chars, name.n(ch.texts.mean_chars));
        }
    }

    /** The rows of a run beyond its channels: routes, models, search, graph. */
    function runRows(run: MethodRun, col: number) {
        for (const router of run.routers) {
            const key = `route:${router.kind}`;
            row(key, "text", name.t("methods.feature.route", { step: name.kind(router.kind) }),
                false).values[col] = outcomeLine(router, name.n) || DASH;
        }
        const embedding = new Set<string>(EMBEDDING_KINDS);
        const byKind = new Map<string, string[]>();
        for (const m of run.models) {
            if (embedding.has(m.kind)) continue;
            const list = byKind.get(m.kind) ?? [];
            if (!list.includes(m.model)) list.push(m.model);
            byKind.set(m.kind, list);
        }
        for (const [kind, models] of byKind) {
            row(`spend:${kind}`, "models", name.kind(kind), true).values[col] = models.join(", ");
        }
        if (run.retrieval) {
            const r = run.retrieval;
            row("search:mode", "search", name.t("methods.feature.searchMode"), true)
                .values[col] = name.t(`methods.mode.${r.mode}`);
            row("search:reranker", "search", name.t("methods.feature.reranker"), true)
                .values[col] = r.reranker_model
                    ? name.t("methods.value.reranker", { model: r.reranker_model,
                                                         n: name.n(r.rerank_candidates) })
                    : name.t("methods.value.none");
            row("search:vlReranker", "search", name.t("methods.feature.vlReranker"), true)
                .values[col] = r.vl_reranker_model || name.t("methods.value.none");
        }
        count("graph:nodes", "graph", name.t("methods.feature.nodes"), col,
              run.node_count, name.n(run.node_count));
    }

    columns.forEach((run, col) => {
        for (const ch of run.channels) channelRows(ch, col);
        runRows(run, col);
    });

    const order: FeatureGroup[] = ["text", "vectors", "models", "search", "graph"];
    const out = [...rows.values()];
    for (const r of out) {
        r.differs = width > 1 && new Set(r.values).size > 1;
        r.spread = r.numbers ? spreadOf(r.numbers) : 0;
    }
    return out.sort((a, b) => order.indexOf(a.group) - order.indexOf(b.group));
}

/** Count rows whose columns differ by less than this are noise, not a finding. */
export const NOTABLE_SPREAD = 0.05;

/**
 * The largest differences, in the order a reader should take them: how the
 * methods work first (every structural row that differs), then how much they
 * hold (count rows whose columns differ by more than {@link NOTABLE_SPREAD}),
 * largest spread first.
 */
export function largestDifferences(rows: FeatureRow[]): FeatureRow[] {
    const structural = rows.filter((r) => r.differs && r.structural);
    const counts = rows
        .filter((r) => r.differs && !r.structural && r.spread >= NOTABLE_SPREAD)
        .sort((a, b) => b.spread - a.spread);
    return [...structural, ...counts];
}

/**
 * One run in words: where its text comes from, what embeds it and how much
 * of it, what else it keeps as vectors, how it searches. Built from the same
 * numbers the rows show, so the prose cannot say what the table does not.
 */
export function describeRun(run: MethodRun, name: Namer): string[] {
    const out: string[] = [];
    if (!run.graph) return [name.t("methods.describe.noGraph")];
    for (const ch of run.channels) {
        const what = channelName(ch, name);
        if (ch.kind === "store.item") {
            out.push(ch.sources.length
                ? name.t("methods.describe.source", { what, sources: sourceLine(ch, name) })
                : name.t("methods.describe.ownText", { what }));
            if (!ch.embed) {
                out.push(name.t("methods.describe.textOnly", { what }));
                continue;
            }
            out.push(name.t("methods.describe.embed", {
                what, model: ch.model || ch.vector_model || DASH,
                dim: ch.dim ? name.n(ch.dim) : DASH,
                max: name.n(ch.max_chars ?? 0),
            }));
            if (ch.texts && (ch.texts.clipped || ch.texts.short)) {
                out.push(name.t("methods.describe.losses", {
                    clipped: name.n(ch.texts.clipped), short: name.n(ch.texts.short) }));
            }
        } else if (ch.kind === "embed.evidence") {
            out.push(name.t("methods.describe.evidence", {
                model: ch.model || DASH, n: name.n(ch.vectors),
                files: name.n(ch.total ?? 0) }));
        } else if (ch.kind === "embed.visual") {
            out.push(name.t("methods.describe.visual", {
                what, model: ch.model || DASH, n: name.n(ch.vectors) }));
        }
    }
    for (const router of run.routers) {
        const line = outcomeLine(router, name.n);
        if (line) {
            out.push(name.t("methods.describe.route", { step: name.kind(router.kind), line }));
        }
    }
    if (run.retrieval) {
        const r = run.retrieval;
        out.push(name.t("methods.describe.search", {
            mode: name.t(`methods.mode.${r.mode}`),
            reranker: r.reranker_model
                ? name.t("methods.value.reranker", { model: r.reranker_model,
                                                     n: name.n(r.rerank_candidates) })
                : name.t("methods.value.noReranker"),
        }));
    }
    return out;
}

/** What the catalog evaluation reads for a pipeline, as one state:
 *  `run` — its head is a run's graph (and that run's verdict applies);
 *  `draft` — the head was edited after its last start, its keys stand alone;
 *  `none` — nothing to read. */
export function catalogReads(pipeline: MethodPipeline, runs: MethodRun[]):
    { state: "run"; run: MethodRun } | { state: "draft"; channels: MethodChannel[] }
    | { state: "none" } {
    const id = pipeline.head.current_run_id;
    if (id !== null) {
        const run = runs.find((r) => r.run_id === id);
        if (run) return { state: "run", run };
    }
    if (pipeline.head.channels.length) return { state: "draft", channels: pipeline.head.channels };
    return { state: "none" };
}
