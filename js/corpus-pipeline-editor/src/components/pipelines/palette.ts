/**
 * The palette, cut into blocks — and a plugin's steps are a block of their OWN.
 *
 * Grouping everything by `group` alone put `pdf:extract` under "Erschliessung"
 * between two steps of the engine, `pdf:figures` under "Erkennung" and
 * `pdf:transcribe` under "Modelle": what one plugin brings was scattered over
 * five cards, and which of the steps on offer would still be there with that
 * plugin switched off was readable nowhere. The engine's own kinds keep their
 * groups — those say what a step DOES, which is the useful question among
 * steps that are all always available.
 *
 * Here rather than in the view because it is the one rule with an answer worth
 * checking (see palette.test.ts); the view renders what comes back.
 */
import type { NodeTypeSpec } from "../../stores/pipelines";

export interface PaletteSection {
    key: string;
    /** The group id of an engine block, for the caller to translate. Null for
     *  a plugin's block, which brings its own name. */
    group: string | null;
    /** A plugin's block: what it is called, and which build it came from. */
    plugin: { id: string; version: string; name: string } | null;
    specs: NodeTypeSpec[];
}

/** What a plugin calls itself, in the reader's language — the same fallback
 *  chain a contributed kind's name gets (`useNodeLabel`). The id is no
 *  translation of it: `image` is the namespace of its kinds, "Bilder" is the
 *  thing somebody installed. A plugin that names itself nothing keeps the id;
 *  an id is a poor label and still the truth. */
function pluginName(spec: NodeTypeSpec, locale: string): string {
    const said = spec.plugin_name ?? {};
    const language = locale.split("-")[0];
    return said[locale] ?? said[language] ?? said.de ?? Object.values(said)[0] ?? "";
}

export function paletteSections(
    specs: readonly NodeTypeSpec[],
    locale: string,
): PaletteSection[] {
    const engine: Record<string, NodeTypeSpec[]> = {};
    const plugins: Record<string, NodeTypeSpec[]> = {};
    for (const spec of specs) {
        if (spec.plugin) (plugins[spec.plugin] ??= []).push(spec);
        else (engine[spec.group] ??= []).push(spec);
    }
    return [
        ...Object.entries(engine).map(([group, group_specs]) => ({
            key: `group:${group}`, group, plugin: null, specs: group_specs,
        })),
        // Keyed by `id@version`: the id names the block, the version belongs
        // in the tooltip — it moves with every deployment and would make the
        // header unreadable, but it is the one fact that says WHICH build of
        // the plugin these steps come from. Two versions of one plugin cannot
        // be enabled at once, so the key is the id in practice.
        ...Object.entries(plugins).sort(([a], [b]) => a.localeCompare(b))
            .map(([origin, plugin_specs]) => ({
                key: `plugin:${origin}`,
                group: null,
                plugin: {
                    id: origin.split("@")[0],
                    version: origin.split("@")[1] ?? "",
                    name: pluginName(plugin_specs[0], locale)
                        || origin.split("@")[0],
                },
                specs: plugin_specs,
            })),
    ];
}
