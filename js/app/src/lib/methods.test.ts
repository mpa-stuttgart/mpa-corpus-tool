import { describe, expect, it } from "vitest";
import {
    catalogReads, defaultColumns, describeRun, featureRows, largestDifferences,
    missingVectors, NOTABLE_SPREAD,
    type MethodChannel, type MethodPipeline, type MethodRun, type MethodsOverview, type Namer,
} from "./methods";

/**
 * The methods tab reads the same payload three ways — which run stands for a
 * method, where two methods differ, and one method in words — and each way is
 * a place a comparison could quietly mislead. A count that differs by a
 * rounding error is not a finding; a different embedding model is, however
 * many vectors both hold.
 */

const namer: Namer = {
    t: (key, params) => (params ? `${key} ${JSON.stringify(params)}` : key),
    kind: (kind) => kind,
    type: (id) => id,
    n: (value) => String(value),
};

function channel(over: Partial<MethodChannel> = {}): MethodChannel {
    return {
        node_id: "project", kind: "store.item", label: "project", step_key: "k1",
        embed: true, model: "qwen3-embedding:4b", item_type: "mpa/page", unit: "mpa/page",
        total: 100, done: 100, pending: 0, errors: 0, max_chars: 6000, min_chars: 1,
        sources: [{ node_id: "transcribe", kind: "pdf:transcribe", label: "transcribe",
                    model: "qwen3.6:35b-a3b", readings: 100 }],
        texts: { texts: 100, short: 0, clipped: 3, mean_chars: 2100 },
        vectors: 100, vector_model: "qwen3-embedding:4b", dim: 2560, shared_with: [],
        ...over,
    };
}

function run(over: Partial<MethodRun> = {}): MethodRun {
    return {
        run_id: 1, number: 1, pipeline_id: 1, pipeline: "Standard", status: "done",
        started_at: null, finished_at: null, used: false, current: false,
        selectable: true, graph: true, node_count: 12,
        channels: [channel()], routers: [], models: [],
        steps: { counted: 10, open: 0, failed: 0, pending: 0, errors: 0 },
        retrieval: { mode: "hybrid", reranker_model: "", rerank_candidates: 24,
                     vl_reranker_model: "" },
        verdict: "complete",
        ...over,
    };
}

function pipeline(id: number, current: number | null, channels: MethodChannel[] = []): MethodPipeline {
    return { id, name: `P${id}`, description: "", paused: false,
             head: { current_run_id: current, current_number: current, channels } };
}

function overview(runs: MethodRun[], pipelines: MethodPipeline[]): MethodsOverview {
    return { generated_at: "2026-09-27T20:00:00Z", used_run_id: null,
             active_pipeline_id: 1, pipelines, runs, content_types: [] };
}

describe("defaultColumns", () => {
    it("takes the run of each pipeline's draft, else its newest run with a graph", () => {
        const runs = [
            run({ run_id: 9, pipeline_id: 2, graph: false }),   // newest, no graph
            run({ run_id: 8, pipeline_id: 2 }),
            run({ run_id: 5, pipeline_id: 1, current: true }),
            run({ run_id: 6, pipeline_id: 1 }),                 // newer, not the draft's
        ].sort((a, b) => b.run_id - a.run_id);
        const cols = defaultColumns(overview(runs, [pipeline(1, 5), pipeline(2, null)]));
        expect(cols).toEqual([5, 8]);
    });
});

describe("missingVectors", () => {
    it("is the scope minus the vectors where the items are what is embedded", () => {
        expect(missingVectors(channel({ total: 100, vectors: 97 }))).toBe(3);
    });

    it("has no meaning for evidence, which works per file and embeds per unit", () => {
        expect(missingVectors(channel({ kind: "embed.evidence", unit: "mpa/file",
                                        item_type: "mpa/evidence" }))).toBeNull();
    });

    it("has no meaning for a projection that makes no vector", () => {
        expect(missingVectors(channel({ embed: false }))).toBeNull();
    });
});

describe("featureRows and largestDifferences", () => {
    it("marks a different embedding model as a structural difference", () => {
        const rows = featureRows(
            [run(), run({ run_id: 2, channels: [channel({ model: "nemotron-3-embed:8b",
                                                            dim: 4096 })] })],
            namer);
        const model = rows.find((r) => r.key === "model:store.item|mpa/page")!;
        expect(model.differs).toBe(true);
        expect(model.structural).toBe(true);
        expect(model.values).toEqual(["qwen3-embedding:4b", "nemotron-3-embed:8b"]);
        expect(largestDifferences(rows).map((r) => r.key))
            .toContain("dim:store.item|mpa/page");
    });

    it("does not report a count that differs by a rounding error", () => {
        const rows = featureRows(
            [run(), run({ run_id: 2, channels: [channel({ vectors: 99 })] })], namer);
        const vectors = rows.find((r) => r.key === "vectors:store.item|mpa/page")!;
        expect(vectors.differs).toBe(true);           // the table still marks it
        expect(vectors.spread).toBeLessThan(NOTABLE_SPREAD);
        expect(largestDifferences(rows)).toEqual([]);  // the summary does not
    });

    it("reports a large gap in what two methods hold, after how they work", () => {
        const rows = featureRows(
            [run(), run({ run_id: 2, channels: [channel({ vectors: 60 })],
                          retrieval: { mode: "dense", reranker_model: "", rerank_candidates: 24,
                                       vl_reranker_model: "" } })],
            namer);
        const keys = largestDifferences(rows).map((r) => r.key);
        expect(keys).toEqual(["search:mode", "vectors:store.item|mpa/page"]);
    });

    it("shows a channel only one run has as a dash in the other", () => {
        const evidence = channel({ node_id: "ev", kind: "embed.evidence", step_key: "k2",
                                   item_type: "mpa/evidence", unit: "mpa/file",
                                   model: "nemotron-3-embed:8b", sources: [], texts: null });
        const rows = featureRows([run(), run({ run_id: 2,
                                               channels: [channel(), evidence] })], namer);
        const row = rows.find((r) => r.key === "model:embed.evidence|mpa/evidence")!;
        expect(row.values).toEqual(["—", "nemotron-3-embed:8b"]);
        expect(row.differs).toBe(true);
    });

    it("finds nothing to compare in a single column", () => {
        expect(featureRows([run()], namer).some((r) => r.differs)).toBe(false);
    });
});

describe("describeRun", () => {
    it("says where the text comes from and what embeds it", () => {
        const text = describeRun(run(), namer).join(" ");
        expect(text).toContain("methods.describe.source");
        expect(text).toContain("qwen3.6:35b-a3b");
        expect(text).toContain("qwen3-embedding:4b");
        expect(text).toContain("methods.describe.losses");
    });

    it("says so when a run has no graph to describe", () => {
        expect(describeRun(run({ graph: false }), namer)).toEqual(["methods.describe.noGraph"]);
    });
});

describe("catalogReads", () => {
    it("names the run a pipeline's head is", () => {
        const r = run({ run_id: 5 });
        const read = catalogReads(pipeline(1, 5), [r]);
        expect(read).toEqual({ state: "run", run: r });
    });

    it("names the draft when the head is no run's graph", () => {
        const head = [channel({ vectors: 0 })];
        expect(catalogReads(pipeline(1, null, head), [])).toEqual({ state: "draft", channels: head });
    });
});
