import { defineStore } from "pinia";
import { computed, ref, shallowRef } from "vue";
import type { Component } from "vue";
import type { FileViewer, ItemEmbed } from "@mpa/plugin-sdk";
import { type ItemAddress, renderLocator } from "@/lib/citations";
import { makePluginHost } from "@/plugins/host";
import { loadPlugin, type LoadedPlugin, type PluginFileType } from "@/plugins/loader";

/**
 * What the deployment's plugins contribute to this page.
 *
 * Loaded once, at application start, and never reloaded: the plugin inventory
 * is deployment configuration and does not change while the tool runs (see
 * `backend/services/corpus/plugins.py`). A store rather than a module-level
 * singleton so the state is inspectable in devtools like everything else.
 *
 * `shallowRef` for the viewers, deliberately: they hold Vue COMPONENTS, and a
 * deep reactive proxy over a component definition is both pointless and slow —
 * Vue warns about it, and the proxy can break a component's own identity
 * checks.
 */
export const usePluginsStore = defineStore("plugins", () => {
    const plugins = shallowRef<LoadedPlugin[]>([]);
    const loaded = ref(false);
    const failed = ref<string>();

    /**
     * Fetch the inventory and load every module. One plugin's failure is that
     * plugin's — a bundle that throws must not stop the others, and none of
     * them may stop the application.
     */
    async function load(pinia?: unknown): Promise<void> {
        if (loaded.value) return;
        loaded.value = true;
        let body: { ui_sdk: string; plugins: LoadedPlugin[] };
        try {
            const res = await fetch("/api/plugins");
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            body = await res.json();
        } catch (err) {
            // Not fatal and not silent: without the inventory there are no
            // plugin icons and no plugin viewers, and the fallbacks are what
            // the tool looked like before plugins existed.
            failed.value = err instanceof Error ? err.message : String(err);
            return;
        }
        plugins.value = await Promise.all(
            (body.plugins ?? []).map((entry) => loadPlugin(
                entry, body.ui_sdk,
                (plugin, sdk) => makePluginHost(plugin, sdk, pinia))));
    }

    /** Plugins whose module did not come up, with the reason. Shown to an
     *  admin; a plugin that is quietly not there looks exactly like a plugin
     *  that is there and does nothing. */
    const broken = computed(() =>
        plugins.value.filter((p) => p.error).map((p) => ({ id: p.id, error: p.error! })));

    /** Every claimed file type, later plugins not overriding earlier ones by
     *  accident: first registration wins, and the order is the server's
     *  (sorted by plugin id), so it is the same in every browser. */
    const fileTypes = computed(() => {
        const byType = new Map<string, PluginFileType & { plugin: string }>();
        const byExtension = new Map<string, PluginFileType & { plugin: string }>();
        for (const plugin of plugins.value) {
            for (const entry of plugin.file_types ?? []) {
                const value = { ...entry, plugin: plugin.id };
                if (!byType.has(entry.content_type)) byType.set(entry.content_type, value);
                for (const ext of entry.extensions ?? []) {
                    if (!byExtension.has(ext)) byExtension.set(ext, value);
                }
            }
        }
        return { byType, byExtension };
    });

    /**
     * The icon for a file, as sanitised SVG markup — or undefined, which means
     * the host's own generic icon. Content type first, extension second: the
     * type is what the corpus recorded, the extension is what a person sees,
     * and the two disagree often enough (`.xlsx` and `.docx` are both zip
     * archives to anything that only looks at bytes) that both are asked.
     */
    function iconFor(contentType?: string | null, name?: string | null): string | undefined {
        const { byType, byExtension } = fileTypes.value;
        const exact = contentType ? byType.get(contentType) : undefined;
        if (exact?.icon) return exact.icon;
        const dot = (name ?? "").lastIndexOf(".");
        if (dot < 0) return undefined;
        return byExtension.get((name ?? "").slice(dot).toLowerCase())?.icon;
    }

    /** The label template of every content type a plugin contributes, by id. */
    const contentTypes = computed(() => {
        const byId = new Map<string, Record<string, string> | undefined>();
        for (const plugin of plugins.value) {
            for (const entry of plugin.content_types ?? []) {
                if (!byId.has(entry.id)) byId.set(entry.id, entry.label);
            }
        }
        return byId;
    });

    /**
     * Whether a contribution's list names this type. Without regard to case: a
     * media type is case-insensitive, and the same file arrives as
     * `…macroEnabled.12` from one door and `…macroenabled.12` from another
     * (the host lowercases what it derives from a name).
     */
    function names(types: readonly string[], contentType: string): boolean {
        const wanted = contentType.toLowerCase();
        return types.some((type) => type.toLowerCase() === wanted);
    }

    /**
     * The viewer for a content type. Highest declared priority wins and a tie
     * falls to the plugin id, so two plugins claiming the same type resolve the
     * same way in every browser — rather than by whichever module finished
     * loading first, which is a race that would reorder itself under load.
     */
    function viewerFor(contentType?: string | null):
        { component: Component; plugin: string; name?: Record<string, string>;
          label?: FileViewer["label"] } | undefined {
        if (!contentType) return undefined;
        const claims: { viewer: FileViewer; plugin: string }[] = [];
        for (const plugin of plugins.value) {
            for (const viewer of plugin.viewers) {
                if (names(viewer.contentTypes, contentType)) {
                    claims.push({ viewer, plugin: plugin.id });
                }
            }
        }
        if (!claims.length) return undefined;
        claims.sort((a, b) =>
            (b.viewer.priority ?? 0) - (a.viewer.priority ?? 0)
            || a.plugin.localeCompare(b.plugin));
        const winner = claims[0];
        return { component: winner.viewer.component, plugin: winner.plugin,
                 name: winner.viewer.name, label: winner.viewer.label?.bind(winner.viewer) };
    }

    /**
     * The embed for a content type — how ONE of its items is drawn when it is
     * shown enlarged and on its own, in an answer in the chat.
     *
     * Resolved the same way a viewer is, and separately from one: a plugin may
     * reasonably contribute a reader for whole files and nothing for a single
     * item, or the other way round. Undefined means nobody claims it, and the
     * caller then draws a PICTURE of the item — which is what the host did for
     * every embed until 2026-08-24, and is still right for anything that is
     * one.
     */
    function embedFor(contentType?: string | null):
        { component: Component; plugin: string } | undefined {
        if (!contentType) return undefined;
        const claims: { embed: ItemEmbed; plugin: string }[] = [];
        for (const plugin of plugins.value) {
            for (const embed of plugin.embeds) {
                if (names(embed.contentTypes, contentType)) {
                    claims.push({ embed, plugin: plugin.id });
                }
            }
        }
        if (!claims.length) return undefined;
        claims.sort((a, b) =>
            (b.embed.priority ?? 0) - (a.embed.priority ?? 0)
            || a.plugin.localeCompare(b.plugin));
        return { component: claims[0].embed.component,
                 plugin: claims[0].plugin };
    }

    /**
     * How ONE cited item reads to a person, according to whoever owns its type.
     *
     * The host has no business rendering this itself: it would have to read a
     * locator whose shape belongs to the type. Undefined means "nobody claims
     * this" — the caller then falls back to what the citation has always shown.
     *
     * A plugin that throws here is a plugin with a bug, and a sources list that
     * disappears because of one is a worse answer than a list with one plain
     * entry in it.
     */
    function labelFor(address: ItemAddress, locale = "de"): string | undefined {
        if (!address.item_type || address.item_id == null || address.file_id == null) {
            return undefined;
        }
        const claim = viewerFor(address.item_type);
        if (claim?.label) {
            try {
                const own = claim.label({
                    fileId: address.file_id, fileVersion: address.file_version,
                    type: address.item_type, id: address.item_id,
                    locator: address.locator,
                });
                if (own) return own;
            } catch {
                /* a plugin with a bug loses its label, nothing else */
            }
        }
        // The manifest's template, which a plugin that ships no browser module
        // still has — and which is the same string the model reads in the
        // prompt, so both say the same thing about the same place.
        return renderLocator(contentTypes.value.get(address.item_type),
                             address.locator, locale);
    }

    return { plugins, loaded, failed, broken, iconFor, viewerFor,
             embedFor, labelFor, load };
});
