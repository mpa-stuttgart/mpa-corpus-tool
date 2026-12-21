import { defineStore } from "pinia";
import { ref } from "vue";
import { cloneFilterState, emptyFilterState, type FilterState } from "@/lib/filters";
import { useWorkbenchStore } from "./workbench";

/** A prompt + filters carried from the sources browser into the agent composer. */
export interface AgentDraft {
    prompt: string;
    filters: FilterState;
}

/**
 * Seam for the agent column (built in step 6). Step 4 only needs the hand-off:
 * the search input's "open agent" button copies the current query text and
 * active filters here and opens the agent column; the composer picks the draft
 * up. Kept deliberately thin — the chat itself lands in step 6.
 */
export const useAgentStore = defineStore("agent", () => {
    /** Pending composer seed from the last hand-off (consumed in step 6). */
    const draft = ref<AgentDraft | null>(null);

    /**
     * Interpret the current sources-browser search as an agent prompt: stash a
     * cloned draft and open the agent column. Works with an empty prompt (it
     * just opens the column, per spec).
     */
    function handoffFromSearch(prompt: string, filters: FilterState) {
        draft.value = { prompt, filters: cloneFilterState(filters) };
        useWorkbenchStore().openColumn("agent");
    }

    function clearDraft() {
        draft.value = null;
    }

    return {
        draft,
        handoffFromSearch,
        clearDraft,
        // Exposed for step 6 seeding before a real hand-off exists.
        emptyDraft: (): AgentDraft => ({ prompt: "", filters: emptyFilterState() }),
    };
});
