import { defineStore } from "pinia";
import { markRaw, ref, type Raw } from "vue";
import { createAgentPanel, type AgentPanel } from "@/composables/agentPanel";
import { agentPayload, rebuildSteps, newId,
         type AgentMessage, type ChatMessage } from "@/composables/useAgent";
import { emptyFilterState, toSearchParams, type FilterState } from "@/lib/filters";
import type { DocRef } from "@/lib/references";
import { useAuthStore } from "./auth";
import { useSettingsStore } from "./settings";
import {
    useComparisonHistoryStore,
    type ComparisonColumnIn,
    type ComparisonNode,
    type StoredComparison,
} from "./comparisonHistory";

/**
 * The comparison run, held OUTSIDE the `/compare` view.
 *
 * The panels used to be component state: leaving the page unmounted them, and
 * a comparison that had been running for minutes came back as a blank page —
 * to the person watching, the run was simply gone. The runs themselves are
 * plain fetch streams that nothing needs to abort on navigation, so the fix is
 * to give their state a place that outlives the view: this store. Switching
 * tabs (or closing the compare page entirely) no longer touches a running
 * comparison; coming back shows it as it stands, finished panels included.
 *
 * Beyond the tab it also outlives the browser: a signed-in comparison is
 * written to the history (`/api/comparisons`, see
 * {@link useComparisonHistoryStore}) as it runs — the shared start opens the
 * record, every settled turn appends its column's nodes, and the column set is
 * kept in step with the view. That is what the catalog side of the tool has
 * always had, and what the live side was missing: a comparison that could not
 * be looked at again was an argument nobody could check.
 *
 * The panel instances are `markRaw`: an {@link AgentPanel} is a bundle of refs
 * and functions with its own reactivity, and wrapping it in the store's proxy
 * would unwrap those refs underneath the components reading them.
 */

export interface ComparisonPanelState {
    id: number;
    /** Stable id of this column in the history (uuid, ours to hand out). */
    key: string;
    model: string;
    /** The data state this column retrieves against (pipeline_runs.id).
     *  null = the adopted one (resolved on the server). */
    runId: number | null;
    /** That state's display name when the column was set up — frozen, so a
     *  reopened comparison still says what it compared. */
    runLabel: string | null;
    /** The analysis levels this column reads that state as if it had been
     *  analysed for (the backend's `as_if`) — the third axis. null = as
     *  computed. */
    aspects: string[] | null;
    /** Raw on purpose — see the store docstring. */
    panel: Raw<AgentPanel>;
}

function history() {
    return useComparisonHistoryStore();
}

/** Persistence is a signed-in feature, like the chat history. */
function persists(): boolean {
    return useAuthStore().isAuthenticated;
}

function columnPayload(cfg: ComparisonPanelState, position: number): ComparisonColumnIn {
    return { id: cfg.key, position, model: cfg.model, run_id: cfg.runId,
             run_label: cfg.runLabel, aspects: cfg.aspects };
}

export const useComparisonStore = defineStore("comparison", () => {
    let idSeq = 0;

    const panels = ref<ComparisonPanelState[]>([]);
    // Shared composer state — survives navigation like the panels do.
    const prompt = ref("");
    const filters = ref<FilterState>(emptyFilterState());
    const references = ref<DocRef[]>([]);
    const running = ref(false);
    const runningIndex = ref(-1);

    // The history record this comparison is being written to, and its title for
    // the view's header. Null while signed out or before the first start.
    const comparisonId = ref<string | null>(null);
    const title = ref<string | null>(null);
    // Per column, the node ids already written — so an append stays incremental
    // instead of re-sending the whole transcript per turn.
    const persistedIds = new Map<string, Set<string>>();

    function positionOf(id: number): number {
        return panels.value.findIndex((p) => p.id === id);
    }

    /**
     * Write a column's not-yet-stored turns. Only content-bearing nodes go out —
     * an errored turn with no answer would otherwise be stored as an empty one,
     * and a comparison must not show a column as having said nothing when it in
     * fact failed. Best-effort: a persistence hiccup never disturbs the run.
     */
    async function persistColumn(cfg: ComparisonPanelState): Promise<void> {
        const cid = comparisonId.value;
        if (!cid || !persists()) return;
        const done = persistedIds.get(cfg.key) ?? new Set<string>();
        const fresh: ComparisonNode[] = [];
        for (const m of cfg.panel.messages.value) {
            if (done.has(m.id)) continue;
            if (m.role === "user") {
                if (!m.text.trim()) continue;
                fresh.push({ id: m.id, role: "user", content: m.text,
                             references: m.references ?? null });
                continue;
            }
            const payload = agentPayload(m as AgentMessage);
            if (!payload) continue;
            const elapsed = (m as AgentMessage).elapsedMs;
            fresh.push({ id: m.id, role: "agent", content: payload.content,
                         sources: payload.sources, tools: payload.tools,
                         steps: payload.steps,
                         elapsed_ms: elapsed === undefined ? null : elapsed });
        }
        if (!fresh.length) return;
        try {
            await history().addNodes(cid, cfg.key, fresh);
            const ids = persistedIds.get(cfg.key) ?? new Set<string>();
            for (const n of fresh) ids.add(n.id);
            persistedIds.set(cfg.key, ids);
        } catch {
            // best-effort: the next turn re-sends what did not make it
        }
    }

    /** A column dropped its conversation (panel reset, or an axis switch): the
     *  stored transcript goes with it, or it would claim answers from a setup
     *  that is no longer this column's. */
    async function clearColumn(cfg: ComparisonPanelState): Promise<void> {
        persistedIds.delete(cfg.key);
        const cid = comparisonId.value;
        if (!cid || !persists()) return;
        await history().clearColumn(cid, cfg.key);
    }

    function makePanel(model: string, runId: number | null = null,
                       runLabel: string | null = null,
                       key: string = newId(),
                       aspects: string[] | null = null): ComparisonPanelState {
        const cfg: ComparisonPanelState = {
            id: idSeq++,
            key,
            model,
            runId,
            runLabel,
            aspects,
            panel: markRaw(createAgentPanel({
                onTurn: () => void persistColumn(cfg),
                onReset: () => void clearColumn(cfg),
            })),
        };
        return cfg;
    }

    function addPanel(model: string): void {
        const cfg = makePanel(model);
        panels.value.push(cfg);
        if (comparisonId.value && persists()) {
            void history().saveColumn(comparisonId.value,
                                      columnPayload(cfg, panels.value.length - 1));
        }
    }

    /** First visit: start with two columns on the default model. */
    function ensurePanels(defaultModel: string): void {
        if (panels.value.length) return;
        addPanel(defaultModel);
        addPanel(defaultModel);
    }

    function removePanel(id: number): void {
        const cfg = panels.value.find((p) => p.id === id);
        panels.value = panels.value.filter((p) => p.id !== id);
        if (!cfg) return;
        persistedIds.delete(cfg.key);
        if (comparisonId.value && persists()) {
            void history().deleteColumn(comparisonId.value, cfg.key);
        }
    }

    function setModel(id: number, model: string): void {
        const cfg = panels.value.find((p) => p.id === id);
        if (!cfg) return;
        cfg.model = model;
        // The panel drops its conversation on this switch (ComparisonPanel
        // watches both axes) — its `onReset` clears the stored side.
        if (comparisonId.value && persists()) {
            void history().saveColumn(comparisonId.value,
                                      columnPayload(cfg, positionOf(id)));
        }
    }

    function setRun(id: number, runId: number, runLabel: string | null = null): void {
        const cfg = panels.value.find((p) => p.id === id);
        if (!cfg) return;
        cfg.runId = runId;
        cfg.runLabel = runLabel;
        if (comparisonId.value && persists()) {
            void history().saveColumn(comparisonId.value,
                                      columnPayload(cfg, positionOf(id)));
        }
    }

    /** Limit a column to some analysis levels, or (null) read its state as
     *  computed. Like the other two axes, the panel drops its conversation on
     *  this switch. */
    function setAspects(id: number, aspects: string[] | null): void {
        const cfg = panels.value.find((p) => p.id === id);
        if (!cfg) return;
        cfg.aspects = aspects ? [...aspects] : null;
        if (comparisonId.value && persists()) {
            void history().saveColumn(comparisonId.value,
                                      columnPayload(cfg, positionOf(id)));
        }
    }

    function registerReference(ref: DocRef): void {
        if (!references.value.some((r) => r.file === ref.file && r.label === ref.label)) {
            references.value = [...references.value, ref];
        }
    }

    /** Rebuild one settled turn of a stored column as an inert panel message. */
    function messageFromNode(node: ComparisonNode): ChatMessage {
        if (node.role === "user") {
            return { role: "user", id: node.id, text: node.content,
                     references: node.references ?? undefined };
        }
        return {
            role: "agent",
            id: node.id,
            steps: rebuildSteps(node.steps ?? null),
            status: "answer",
            answer: node.content,
            sources: node.sources ?? [],
            ...(node.elapsed_ms != null ? { elapsedMs: node.elapsed_ms } : {}),
        };
    }

    /**
     * Put a stored comparison back on screen: its columns with their axes, each
     * with its transcript, and the shared frame it ran under. The panels come
     * back settled and continuable — a follow-up resumes from the stored turns.
     */
    async function open(id: string): Promise<boolean> {
        const stored = await history().loadComparison(id);
        if (!stored) return false;
        adopt(stored);
        return true;
    }

    function adopt(stored: StoredComparison): void {
        for (const cfg of panels.value) cfg.panel.reset({ silent: true });
        persistedIds.clear();
        comparisonId.value = stored.id;
        title.value = stored.title;
        filters.value = emptyFilterState();
        prompt.value = "";
        references.value = [];
        const defaultModel = useSettingsStore().defaultLlm;
        panels.value = stored.columns.map((col) => {
            const cfg = makePanel(col.model || defaultModel, col.run_id,
                                  col.run_label ?? null, col.id,
                                  col.aspects ?? null);
            cfg.panel.restore(col.messages.map(messageFromNode),
                              { comparisonId: stored.id, columnId: col.id });
            persistedIds.set(col.id, new Set(col.messages.map((m) => m.id)));
            return cfg;
        });
        // A stored comparison without columns would leave an empty page.
        if (!panels.value.length) ensurePanels(defaultModel);
    }

    /** Drop the loaded comparison and start over with empty panels on the
     *  default model (the view's "new comparison"). */
    function reset(defaultModel: string): void {
        for (const cfg of panels.value) cfg.panel.reset({ silent: true });
        persistedIds.clear();
        comparisonId.value = null;
        title.value = null;
        prompt.value = "";
        references.value = [];
        filters.value = emptyFilterState();
        panels.value = [];
        ensurePanels(defaultModel);
    }

    /**
     * Send the shared prompt to each panel in turn, awaiting one before the
     * next. Sequential on purpose: locally the agent is backed by SQLite (the
     * LangGraph checkpointer serialises on a single connection) and a single
     * Ollama instance, so two live turns at once block each other.
     *
     * A shared start is always a NEW comparison — it clears every column, so
     * continuing to write into the old record would leave it claiming a question
     * it never ran. The record is opened up front (like a chat), so the run is
     * findable in the history while it is still going.
     */
    async function start(question: string, refs?: string[]): Promise<void> {
        if (!question.trim() || running.value) return;
        running.value = true;
        // Clear stale content up front so the still-waiting panels look
        // intentional. Silent: the columns of the record being replaced are not
        // ours to clear — the new record has its own.
        for (const cfg of panels.value) cfg.panel.reset({ silent: true });
        persistedIds.clear();
        comparisonId.value = null;
        title.value = null;
        try {
            if (persists()) {
                const summary = await history().createComparison(
                    question,
                    useSettingsStore().language,
                    toSearchParams(filters.value),
                    panels.value.map(columnPayload),
                );
                comparisonId.value = summary?.id ?? null;
                title.value = summary?.title ?? null;
            }
            for (let i = 0; i < panels.value.length; i++) {
                runningIndex.value = i;
                const cfg = panels.value[i];
                await cfg.panel.send(question, {
                    model: cfg.model || null,
                    runId: cfg.runId ?? null,
                    aspects: cfg.aspects,
                    filters: filters.value,
                    references: refs?.length ? refs : undefined,
                });
            }
        } finally {
            runningIndex.value = -1;
            running.value = false;
        }
    }

    return {
        panels,
        prompt,
        filters,
        references,
        running,
        runningIndex,
        comparisonId,
        title,
        ensurePanels,
        addPanel,
        removePanel,
        setModel,
        setRun,
        setAspects,
        registerReference,
        open,
        reset,
        start,
    };
});
