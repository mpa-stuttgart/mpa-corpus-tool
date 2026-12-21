import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { runLabel, useConfigs, type RetrievalRun } from "@/composables/useConfigs";
import { useSettingsStore } from "@/stores/settings";

/** The option that follows the adopted run instead of naming one. */
export const ADOPTED = "adopted";

/**
 * Which data state a research reads from, as one choice for every picker that
 * offers it — the settings dialog and the composer (2026-12-14).
 *
 * `ADOPTED` is the normal answer and the default: follow whatever run the
 * operator has adopted, so adopting another one elsewhere is picked up here
 * without anybody touching this. A stored run id would freeze this browser
 * onto a run that may since have been retired.
 */
export function useDataStateChoice() {
    const { t } = useI18n();
    const settings = useSettingsStore();
    const { runs, usedRunId, load } = useConfigs();

    const value = computed(() =>
        settings.dataStateRunId == null ? ADOPTED : String(settings.dataStateRunId));

    function pick(raw: string): void {
        const picked = raw === ADOPTED ? null : Number(raw);
        // Choosing the adopted one by name is the same answer as following
        // it: stored as `null`, it keeps following when the adopted state
        // moves.
        settings.setDataStateRunId(picked === usedRunId.value ? null : picked);
    }

    /** The adopted run, named — so the default option says what it will use
     *  and not just that it will use "the adopted one". */
    const adoptedName = computed(() => {
        const run = runs.value.find((r) => r.run_id === usedRunId.value);
        return run ? runLabel(run, t) : "";
    });

    /** The run the choice reads from right now, named. */
    const currentName = computed(() => {
        const id = settings.dataStateRunId ?? usedRunId.value;
        const run = runs.value.find((r) => r.run_id === id);
        return run ? runLabel(run, t) : "";
    });

    /** One line under a state: model, search mode — or, for a run that cannot
     *  be used, what happened to it. */
    function note(state: RetrievalRun): string {
        if (!state.selectable) return t(`runs.status.${state.status}`);
        const mode = state.retrieval
            ? ` · ${t(`documents.settings.configs.mode.${state.retrieval}`)}`
            : "";
        const status = state.status === "done" ? "" : ` · ${t(`runs.status.${state.status}`)}`;
        return `${state.embed_model}${mode}${status}`;
    }

    return { runs, value, pick, adoptedName, currentName, note, load };
}
