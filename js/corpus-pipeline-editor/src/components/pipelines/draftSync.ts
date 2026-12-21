/* --- autosave and undo ------------------------------------------------------
 *
 * One watcher drives both, and it is deliberately not a call at every edit
 * site: an edit reaches the draft through a dozen paths (a drag, a port, a
 * parameter typed letter by letter, the auto-layout) and every one of them
 * that forgot to say so would be an edit that is never written. Watching the
 * draft cannot forget.
 *
 * Debounced, and both sides want the same delay: a burst of keystrokes is one
 * change to write and one step to undo.
 */
import { nextTick, ref, watch, type Ref } from "vue";
import { createHistory } from "../../lib/history";
import type { PipelineEdge, PipelineNode } from "../../stores/pipelines";

interface GraphState { nodes: PipelineNode[]; edges: PipelineEdge[] }

export type SaveState = "saved" | "saving" | "error";

export interface DraftSyncOptions {
    nodes: Ref<PipelineNode[]>;
    edges: Ref<PipelineEdge[]>;
    /** The pipeline the draft belongs to, read at write time. */
    pipelineId: () => number | undefined;
    save: (id: number, nodes: PipelineNode[], edges: PipelineEdge[]) => Promise<boolean>;
    /** Ask the server what is wrong with the draft, after a write landed. */
    check: () => Promise<void>;
    saveState: Ref<SaveState>;
    /** Called right after an undo or redo replaced the draft. */
    onApplied?: () => void;
}

export function useDraftSync(o: DraftSyncOptions) {
    const history = createHistory<GraphState>();
    const canUndo = ref(false);
    const canRedo = ref(false);
    /** Set while the draft is being replaced by us (a load, an undo) so the
     *  watcher does not record our own write as somebody's edit. */
    let applying = false;
    let syncTimer: ReturnType<typeof setTimeout> | undefined;

    function graphState(): GraphState {
        return { nodes: o.nodes.value, edges: o.edges.value };
    }

    function refreshFlags(): void {
        canUndo.value = history.canUndo();
        canRedo.value = history.canRedo();
    }

    function applyState(state: GraphState): void {
        applying = true;
        o.nodes.value = state.nodes.map((n) => ({ ...n, params: { ...n.params } }));
        o.edges.value = state.edges.map((e) => ({ ...e }));
        o.onApplied?.();
        void nextTick(() => {
            applying = false;
            refreshFlags();
            void write();
        });
    }

    watch([o.nodes, o.edges], () => {
        if (applying) return;
        clearTimeout(syncTimer);
        syncTimer = setTimeout(() => {
            if (history.record(graphState())) refreshFlags();
            void write();
        }, 600);
    }, { deep: true });

    /** The write itself. Never two at once: the second would race the first and
     *  the loser's graph would be the one on the server. A change that arrives
     *  while one is in flight is written straight after it. */
    let writing = false;
    let writeAgain = false;

    async function write(): Promise<void> {
        const id = o.pipelineId();
        if (id == null) return;
        if (writing) {
            writeAgain = true;
            return;
        }
        writing = true;
        o.saveState.value = "saving";
        try {
            const ok = await o.save(id, o.nodes.value, o.edges.value);
            o.saveState.value = ok ? "saved" : "error";
            if (ok) {
                // What is wrong with the graph, and what it computes for nobody.
                // Advisory: a half-drawn draft stays writable, and only SAVING it
                // into a run or starting one demands a clean graph.
                await o.check();
            }
        } finally {
            writing = false;
            if (writeAgain) {
                writeAgain = false;
                void write();
            }
        }
    }

    function undo(): void {
        const state = history.undo();
        if (state) applyState(state);
    }

    function redo(): void {
        const state = history.redo();
        if (state) applyState(state);
    }

    /** Replace the draft wholesale (`load` sets it) and start a fresh history
     *  from it — opening a graph is not an edit. */
    function reset(load: () => void): void {
        applying = true;
        load();
        history.reset(graphState());
        void nextTick(() => { applying = false; });
    }

    /** Write what is on screen now, without waiting for the debounce. */
    function flush(): Promise<void> {
        clearTimeout(syncTimer);
        return write();
    }

    function stop(): void {
        clearTimeout(syncTimer);
    }

    return { canUndo, canRedo, undo, redo, reset, flush, stop };
}
