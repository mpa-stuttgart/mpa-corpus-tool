/* --- the dataset ------------------------------------------------------------
 *
 * ONE selection for the whole instance: which run's results every research
 * reads. It used to be two — "make this pipeline primary" here and "adopt this
 * run" on the runs page — and they were two answers to one question, because a
 * pipeline is primary exactly by holding the dataset in use.
 *
 * The button points at the NEWEST run of the pipeline on screen, which is not
 * always the version being drawn: a draft that has never been started has no
 * run of its own, and then the newest is the version before it. That is the
 * honest target either way — there is nothing else of this pipeline to read.
 */
import { computed, type Ref } from "vue";
import { useI18n } from "vue-i18n";
import { usePipelineStore, type Pipeline } from "../../stores/pipelines";
import { useRunsStore } from "../../stores/runs";

/** The dataset button of the editor's header, for the pipeline on screen;
 *  `busy` is the header's own flag, held while the adoption is out. */
export function useDatasetChoice(pipeline: Ref<Pipeline | null | undefined>, busy: Ref<boolean>) {
    const { t } = useI18n();
    const store = usePipelineStore();
    const runsStore = useRunsStore();

    /** The newest run of the pipeline on screen, as the editor's own payload
     *  names it. Null while the pipeline has never been started at all. */
    const newestRun = computed(() => pipeline.value?.newest_run ?? null);

    /** Whether that run is already the one every research reads. */
    const isDataset = computed(() =>
        newestRun.value != null && newestRun.value.id === store.usedRunId);

    const datasetHint = computed(() => {
        if (!newestRun.value) return t("pipeline.dataset.none");
        if (isDataset.value) return t("pipeline.dataset.isCurrent");
        if (!newestRun.value.selectable) return t("pipeline.dataset.unpinned");
        return t("pipeline.dataset.hint", { n: newestRun.value.number });
    });

    async function useAsDataset(): Promise<void> {
        const run = newestRun.value;
        if (!run || isDataset.value || !run.selectable) return;
        busy.value = true;
        try {
            await runsStore.adopt(run.id, { reload: false });
            await store.load();     // the picker's marker moves with it
        } finally {
            busy.value = false;
        }
    }

    return { newestRun, isDataset, datasetHint, useAsDataset };
}
