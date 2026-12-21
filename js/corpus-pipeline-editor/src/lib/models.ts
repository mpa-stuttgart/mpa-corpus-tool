import type { EditorModel } from "../host";

/** A picker's list, cut in two: what this machine runs on, and the rest. */
export interface ModelGroup<T = EditorModel> {
    /** i18n key under `settings.llm.group`. */
    key: "inUse" | "more";
    models: T[];
}

/**
 * The catalogue as a picker should show it: the models the tool actually works
 * with first — named by a pipeline step (`in_use`), currently in GPU memory
 * (`loaded`) or the chat default — then the rest of the store.
 *
 * Twenty tags in one flat list is a list to search through; four over "Weitere
 * Modelle" is a list to pick from. A single group stays unlabelled: two
 * headings over one block would be ceremony, not structure.
 *
 * Pure, and the editor's own: the host hands over the catalogue, how a picker
 * cuts it is the picker's business.
 */
export function groupModels<
    T extends { name: string; loaded: boolean; in_use?: boolean },
>(list: readonly T[], defaultName = ""): ModelGroup<T>[] {
    const leads = (m: T) => m.in_use || m.loaded || m.name === defaultName;
    const groups: ModelGroup<T>[] = [
        { key: "inUse", models: list.filter(leads) },
        { key: "more", models: list.filter((m) => !leads(m)) },
    ];
    return groups.filter((g) => g.models.length > 0);
}
