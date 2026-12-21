/* --- the draft and its run ----------------------------------------------
 *
 * The draft writes itself (autosave), and nothing computes it until somebody
 * says where it goes. Two answers, offered once the draft differs from every
 * run (2026-10-25):
 *
 *   * SAVE writes it into the pipeline's run — the data state in use, else the
 *     newest one. That run recomputes what changed and drops what only its old
 *     graph held; it keeps its number and, if it is the dataset, stays it.
 *   * NEW RUN starts the draft beside it, and the old run keeps its state —
 *     for a change somebody wants to compare before it replaces anything.
 *
 * Both are refused for a draft with real problems: the validation is advisory
 * while a graph is being drawn and stops being advisory when a GPU is about to
 * be spent on it.
 */
import { computed, type Ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { scopeQuery } from "../../lib/scope";
import { usePipelineStore, type Pipeline } from "../../stores/pipelines";
import { useRunsStore } from "../../stores/runs";

export interface DraftRunOptions {
    pipeline: Ref<Pipeline | null | undefined>;
    /** The draft's problems: they are the hint while there are any. */
    problems: Ref<string[]>;
    /** The header's own flag, held while the draft is being sent. */
    busy: Ref<boolean>;
    /** Write what is on screen before it goes (`useDraftSync().flush`). */
    flush: () => Promise<void>;
}

export function useDraftRun({ pipeline, problems, busy, flush }: DraftRunOptions) {
    const { t } = useI18n();
    const router = useRouter();
    const store = usePipelineStore();
    const runsStore = useRunsStore();

    const draftRun = computed(() => pipeline.value?.draft_run ?? null);
    /** The draft is no run's graph: there is something to save or start. */
    const hasChanges = computed(() => draftRun.value != null && draftRun.value.current == null);
    const saveTarget = computed(() => draftRun.value?.target ?? null);

    const saveHint = computed(() => {
        if (problems.value.length) return problems.value.join(" · ");
        const target = saveTarget.value;
        if (!target) return t("pipeline.save.none");
        return t(target.adopted ? "pipeline.save.hintDataset" : "pipeline.save.hint",
                 { n: target.number });
    });

    async function sendDraft(how: "save" | "new"): Promise<void> {
        const p = pipeline.value;
        if (!p) return;
        busy.value = true;
        try {
            await flush();                  // what goes is what is on screen
            const run = how === "save"
                ? await runsStore.saveRun(p.id)
                : await runsStore.startRun(p.id);
            if (run) {
                await store.load();         // the draft's state against its runs
                if (how === "new") {
                    void router.push({ name: "runs", params: { pipeline: String(p.id) },
                                       query: scopeQuery() });
                }
            }
        } finally {
            busy.value = false;
        }
    }

    return { draftRun, hasChanges, saveTarget, saveHint, sendDraft };
}
