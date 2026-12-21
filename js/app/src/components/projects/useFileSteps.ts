import { computed, onUnmounted, ref, watch, type Ref } from "vue";
import { useAdminStore, type FileStep } from "@/stores/admin";
import type { FileNode } from "@/stores/projects";

/** The analysis of the file selected on the projects page: what the primary
 *  pipeline has done to it, step by step, re-read while the worker moves. */
export function useFileSteps(selected: Ref<FileNode | null>, machine: Readonly<Ref<boolean>>) {
    const admin = useAdminStore();
    /** What the primary pipeline has done to the SELECTED file, step by step.
     *
     * This used to be three chips — text, OCR, metadata — each read out of a named
     * table by a route that knew which. A pipeline whose work happens anywhere else
     * showed nothing about it, and a step contributed by a plugin could not appear
     * at all. The steps are the pipeline's own now, and each is counted where its
     * completion says its rows are.
     */
    const steps = ref<FileStep[]>([]);
    const stepsFor = ref<number | null>(null);

    /** The steps that actually DID something to this file.
     *
     *  A chip per node of the pipeline meant a chip for every step the file never
     *  reaches — the other branch of a router, a picture step under a report, an
     *  OCR step for a file whose text layer is fine. Those were the majority of
     *  the row on the seeded graph, they say nothing about the file, and their
     *  count is `0/0`, which is exactly the shape the counting was fixed to stop
     *  showing. What belongs here is what was done; what is outstanding is the run
     *  view's question and it answers it per step, for the whole corpus. */
    const stepsDone = computed(() => steps.value.filter((s) => s.done > 0));

    async function loadSteps() {
        const file = selected.value;
        const pipelineId = admin.status?.pipeline?.id;
        if (!file || file.is_folder || !pipelineId || !machine.value) {
            steps.value = [];
            stepsFor.value = null;
            return;
        }
        stepsFor.value = file.id;
        const got = await admin.fileSteps(pipelineId, file.id);
        // A slower answer for a file that is no longer the selected one must not
        // overwrite the newer one — a file is a click away.
        if (stepsFor.value === file.id) steps.value = got;
    }

    watch(() => selected.value?.id, () => {
        void loadSteps();
    });

    const DOCS_MIN_GAP = 5000;
    /** Has the worker visibly moved? Two general numbers rather than one per
     *  legacy stage — the per-file steps are refreshed when either changes. */
    const workSignature = computed(() => {
        const s = admin.status;
        if (!s) return "";
        return [s.pending.index, s.progress.done, s.progress.total].join(":");
    });
    let lastDocsLoad = Date.now();
    let docsTimer: ReturnType<typeof setTimeout> | undefined;
    watch(workSignature, (sig, prev) => {
        if (!sig || !prev || docsTimer) return;
        const wait = Math.max(0, DOCS_MIN_GAP - (Date.now() - lastDocsLoad));
        docsTimer = setTimeout(() => {
            docsTimer = undefined;
            lastDocsLoad = Date.now();
            if (machine.value) void admin.loadDocuments();
            void loadSteps();
        }, wait);
    });
    onUnmounted(() => clearTimeout(docsTimer));

    /** The documents were just re-read elsewhere: the next refresh waits its gap. */
    function documentsLoaded() {
        lastDocsLoad = Date.now();
    }

    return { steps, stepsDone, documentsLoaded };
}
