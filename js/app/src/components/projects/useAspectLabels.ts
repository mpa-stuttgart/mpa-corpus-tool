import { useI18n } from "vue-i18n";
import { levelHint as hintOf, levelName as nameOf } from "@mpa/corpus-pipeline-editor";
import { ALL, rowsOf, type AspectLevel } from "./aspectLevels";
import { shortName } from "./aspectStates";

/** Names for aspects and for a stored set, shared by the scope button and the
 *  picker. A level's words come with it from the server — an operator edits
 *  them (`AspectLevelsDialog`) — so the catalogue here only has the words for
 *  "everything" and "nothing". An aspect without a level shows its short
 *  name rather than nothing. */
export function useAspectLabels() {
    const { t, locale } = useI18n();

    /** One aspect as a person knows it: its level's name (`full` is
     *  "Vollständig"), else its short name. */
    function aspectName(name: string, levels: readonly AspectLevel[]): string {
        if (name === ALL) return t("projects.scope.everything");
        const level = levels.find((lv) => lv.id === name);
        return level ? nameOf(level, String(locale.value)) : shortName(name);
    }

    function aspectHint(name: string, levels: readonly AspectLevel[]): string {
        if (name === ALL) return t("projects.scope.everythingHint");
        const level = levels.find((lv) => lv.id === name);
        return level ? hintOf(level, String(locale.value)) : "";
    }

    /** A set as a person reads it: its aspects by name, in the picker's
     *  order; "nothing" for none. */
    function describe(names: readonly string[] | null,
                      levels: readonly AspectLevel[]): string {
        if (!names?.length) return t("projects.scope.none");
        if (names.includes(ALL)) return aspectName(ALL, levels);
        return rowsOf(levels, [], names).filter((n) => names.includes(n))
            .map((n) => aspectName(n, levels)).join(", ");
    }

    return { aspectName, aspectHint, describe };
}
