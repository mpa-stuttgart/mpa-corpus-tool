/**
 * What a plugin's module gives back, and the shape the host reads it in.
 */
import type { Component } from "vue";

/**
 * A component that opens something.
 *
 * `contentTypes` are matched in two ways, and both matter: a MEDIA type
 * (`application/vnd.ms-excel`) claims whole files of that kind, and a corpus
 * CONTENT type (`sheets/sheet`) claims the parts a plugin's own analysis
 * produced. The first is what makes a file openable at all; the second is what
 * makes a citation into one of its parts land somewhere.
 */
/**
 * One addressable part of a file, as the host hands it to a viewer.
 *
 * `locator` is the shape the content type declared, and the host never reads
 * it — it belongs to whoever owns the type. `fileVersion` says which generation
 * of the file this item belongs to; an item of an earlier one is not part of
 * the file any more, and a viewer asked to show one should say so rather than
 * draw the current bytes under an old address.
 */
export interface ItemRef {
    fileId: number;
    fileVersion?: number;
    type: string;
    id: number;
    locator?: Record<string, unknown>;
}

export interface FileViewer {
    contentTypes: readonly string[];
    component: Component;
    /** Shown when more than one viewer offers itself, and in the empty state.
     *  Keyed by locale, falling back to whatever is there. */
    name?: Record<string, string>;
    /** Higher wins when two plugins claim the same type. Ties fall to the
     *  plugin id, so the choice is deterministic and explainable rather than
     *  whichever module happened to load first. */
    priority?: number;
    /**
     * How ONE item of a claimed type reads to a person — "S. 12", "Blatt
     * Zugversuch", "Folie 4". Shown wherever the host lists a citation.
     *
     * The host cannot write this: it would have to parse a locator whose shape
     * it deliberately does not know. A viewer that does not implement it gets
     * the host's fallback, which is the page number where there is one and the
     * file's name where there is not.
     *
     * Called while rendering a list, so it must be cheap and must not throw; a
     * throw is caught and treated as no label.
     */
    label?(item: ItemRef): string | undefined;
}

/** Everything a plugin contributes to the interface. Every field optional: a
 *  plugin that only draws icons contributes no viewer, and a storage plugin
 *  contributes no module at all. */
export interface PluginContribution {
    viewers?: readonly FileViewer[];
    /** How ONE of your items looks enlarged and on its own — in an answer in
     *  the chat. Contribute none and the host draws a picture of it, which is
     *  the right answer for anything that IS a picture. See `./embed`. */
    embeds?: readonly import("./embed").ItemEmbed[];
}

/**
 * The module's contract. One named export, called once, with the host.
 *
 * Named rather than default: a default export is what a bundler emits for
 * anything at all, so a mis-built module would load, hand back whatever its
 * last statement produced, and fail somewhere else entirely. A missing
 * `register` is a plain, immediate refusal with the plugin's name on it.
 */
export interface PluginModule {
    register(host: import("./host").PluginHost):
        PluginContribution | Promise<PluginContribution>;
}
