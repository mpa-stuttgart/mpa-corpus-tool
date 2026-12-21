import { defineStore } from "pinia";
import { ref } from "vue";
import type { Source } from "@/stores/sources";
import { useSettingsStore } from "@/stores/settings";

/**
 * The catalog side of the comparison tool: question catalogs, overnight runs
 * (question x configuration, answered by full agent runs), the review and the
 * leaderboard. This store is the fetch layer over /api/eval/*; polling
 * cadence lives in the components (they know when they are visible).
 */

export interface EvalCatalog {
    id: number;
    name: string;
    filename: string | null;
    creator: string | null;
    created_at: string;
    question_count: number;
    gt_count: number;
    run_count?: number;
    questions?: { id: number; position: number; question: string; ground_truth: string | null }[];
    warnings?: string[];
}

export interface EvalRunCounts {
    pending: number;
    running: number;
    done: number;
    error: number;
    total: number;
}

export interface EvalRunConfig {
    id: number;
    position: number;
    label: string;
    model: string;
    config_id: number | null;
    config_name: string | null;
    think: number;
    counts: { pending: number; running: number; done: number; error: number };
    avg_duration_s?: number | null;
}

export interface EvalRunOptions {
    lang?: string;
    filters?: Record<string, unknown>;
    item_budget_s?: number;
    judge?: { guidance?: string | null };
}

export type EvalRunStatus = "running" | "paused" | "done" | "cancelled" | "error";
export type EvalJudgeState = "off" | "pending" | "running" | "done" | "error";

export interface EvalRun {
    id: number;
    catalog_id: number;
    catalog_name: string;
    name: string;
    status: EvalRunStatus;
    judge_model: string | null;
    judge_state: EvalJudgeState;
    judge_error: string | null;
    options: EvalRunOptions;
    creator: string | null;
    created_at: string;
    started_at: string | null;
    finished_at: string | null;
    error: string | null;
    items: EvalRunCounts;
    configs: EvalRunConfig[];
    avg_item_s: number | null;
    remaining_s: number | null;
}

export interface EvalQuestionRow {
    id: number;
    position: number;
    question: string;
    has_ground_truth: boolean;
    items: { done: number; error: number; open: number };
    my_review: { verdict: string; best_item_id: number | null; revealed: number } | null;
    votes: number;
}

export interface EvalStep {
    tool: string;
    args?: string;
    raw_args?: Record<string, unknown> | null;
    round?: number;
    count?: number | null;
    duration_s?: number | null;
    results?: { no?: number; file?: string; page?: number; snippet?: string; matches?: string[] }[];
    subagents?: { index: number; task: string; status: string; steps?: number; sources?: number; error?: string }[];
}

export interface EvalBlindItem {
    item_id: number;
    letter: string;
    status: "pending" | "running" | "done" | "error";
    answer: string | null;
    sources: Source[];
    steps: EvalStep[];
    stats: Record<string, unknown>;
    error: string | null;
}

export interface EvalJudgment {
    item_id: number | null;
    kind: "gt" | "rank" | "rank_note";
    verdict: string | null;
    score: number | null;
    rationale: string | null;
    detail: unknown;
    judge_model: string;
}

export interface EvalReveal {
    label: string;
    model: string;
    config_id: number | null;
    config_name: string | null;
    duration_s: number | null;
    thread_id: string | null;
    judgments: EvalJudgment[];
}

export interface EvalReview {
    verdict: "pick" | "tie" | "none";
    best_item_id: number | null;
    notes?: string | null;
    revealed: number;
    created_at?: string;
    username?: string;
}

export interface EvalQuestionDetail {
    question_id: number;
    position: number;
    question: string;
    ground_truth: string | null;
    items: EvalBlindItem[];
    reveal: Record<string, EvalReveal>;
    rank_note: EvalJudgment | null;
    my_review: EvalReview | null;
    reviews: EvalReview[];
}

export interface EvalResultRow {
    run_config_id: number;
    label: string;
    model: string;
    config_name: string | null;
    config_id: number | null;
    done: number;
    errors: number;
    avg_duration_s: number | null;
    human_picks: number;
    gt: { n: number; avg_score: number | null; richtig: number; teilweise: number; falsch: number };
    rank: { n: number; avg_rank: number | null; firsts: number };
}

export interface EvalResults {
    run: Pick<EvalRun, "id" | "name" | "status" | "judge_model" | "judge_state" | "catalog_name" | "created_at" | "finished_at">;
    configs: EvalResultRow[];
    questions: number;
    reviewed_questions: number;
    tie_votes: number;
    none_votes: number;
    agreement: { n: number; matched: number };
}

/** Creation is strictly local (decision 2026-08-17). */
export interface EvalRunConfigIn {
    model: string;
    config_id: number | null;
    label?: string;
    think?: boolean;
}

export interface EvalRunCreate {
    catalog_id: number;
    name?: string;
    configs: EvalRunConfigIn[];
    judge_model?: string | null;
    judge?: { model?: string | null; guidance?: string | null } | null;
    filters?: Record<string, unknown> | null;
    item_budget_s?: number | null;
}

async function detail(res: Response): Promise<string> {
    try {
        const data = await res.json();
        if (typeof data?.detail === "string") return data.detail;
    } catch {
        /* body was not JSON */
    }
    return `HTTP ${res.status}`;
}

export const useEvalLabStore = defineStore("evalLab", () => {
    const catalogs = ref<EvalCatalog[]>([]);
    const runs = ref<EvalRun[]>([]);
    const loading = ref(false);
    const error = ref<string | null>(null);

    function lang(): string {
        return useSettingsStore().language;
    }

    async function request<T>(input: string, init?: RequestInit): Promise<T> {
        const res = await fetch(input, { credentials: "include", ...init });
        if (!res.ok) throw new Error(await detail(res));
        return (await res.json()) as T;
    }

    async function loadCatalogs(): Promise<void> {
        try {
            const data = await request<{ catalogs: EvalCatalog[] }>("/api/eval/catalogs");
            catalogs.value = data.catalogs;
            error.value = null;
        } catch (e) {
            error.value = (e as Error).message;
        }
    }

    async function loadCatalog(id: number): Promise<EvalCatalog> {
        return request<EvalCatalog>(`/api/eval/catalogs/${id}`);
    }

    /** Upload a catalog file as the raw body (the import-endpoint pattern). */
    async function uploadCatalog(file: File, name?: string): Promise<EvalCatalog> {
        const params = new URLSearchParams({ filename: file.name, lang: lang() });
        if (name?.trim()) params.set("name", name.trim());
        const catalog = await request<EvalCatalog>(
            `/api/eval/catalogs?${params}`, { method: "POST", body: file });
        await loadCatalogs();
        return catalog;
    }

    async function deleteCatalog(id: number): Promise<void> {
        await request(`/api/eval/catalogs/${id}?lang=${lang()}`, { method: "DELETE" });
        await loadCatalogs();
    }

    async function loadRuns(): Promise<void> {
        try {
            const data = await request<{ runs: EvalRun[] }>("/api/eval/runs");
            runs.value = data.runs;
            error.value = null;
        } catch (e) {
            error.value = (e as Error).message;
        }
    }

    async function createRun(body: EvalRunCreate): Promise<EvalRun> {
        const run = await request<EvalRun>("/api/eval/runs", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ...body, lang: lang() }),
        });
        await loadRuns();
        return run;
    }

    async function loadRun(id: number): Promise<EvalRun> {
        return request<EvalRun>(`/api/eval/runs/${id}`);
    }

    async function controlRun(id: number, action: "pause" | "resume" | "cancel"): Promise<EvalRun> {
        return request<EvalRun>(`/api/eval/runs/${id}/${action}?lang=${lang()}`, { method: "POST" });
    }

    async function deleteRun(id: number): Promise<void> {
        await request(`/api/eval/runs/${id}?lang=${lang()}`, { method: "DELETE" });
        await loadRuns();
    }

    async function judgeRun(id: number, model?: string | null): Promise<EvalRun> {
        return request<EvalRun>(`/api/eval/runs/${id}/judge?lang=${lang()}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ model: model ?? null }),
        });
    }

    async function loadQuestions(runId: number): Promise<EvalQuestionRow[]> {
        const data = await request<{ questions: EvalQuestionRow[] }>(
            `/api/eval/runs/${runId}/questions`);
        return data.questions;
    }

    async function loadQuestion(runId: number, questionId: number): Promise<EvalQuestionDetail> {
        return request<EvalQuestionDetail>(
            `/api/eval/runs/${runId}/questions/${questionId}`);
    }

    async function saveReview(
        runId: number, questionId: number,
        body: { best_item_id?: number | null; verdict: string; notes?: string | null; revealed?: boolean },
    ): Promise<EvalQuestionDetail> {
        return request<EvalQuestionDetail>(
            `/api/eval/runs/${runId}/questions/${questionId}/review?lang=${lang()}`,
            {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
            });
    }

    async function loadResults(runId: number): Promise<EvalResults> {
        return request<EvalResults>(`/api/eval/runs/${runId}/results`);
    }

    return {
        catalogs, runs, loading, error,
        loadCatalogs, loadCatalog, uploadCatalog, deleteCatalog,
        loadRuns, createRun, loadRun, controlRun, deleteRun, judgeRun,
        loadQuestions, loadQuestion, saveReview, loadResults,
    };
});
