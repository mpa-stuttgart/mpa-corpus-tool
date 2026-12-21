import { h, type Component } from "vue";
import { UI_SCOPE } from "@mpa/plugin-sdk";
import { apiUrl } from "@/lib/apiBase";
import type {
    FileViewer, ItemEmbed, PluginContribution, PluginHost, PluginModule,
} from "@mpa/plugin-sdk";

/** One file type a plugin claims, as `GET /api/plugins` serves it. The icon is
 *  already sanitised — it was made safe where the manifest was believed, not
 *  here (see `mpa_corpus.svg`). */
export interface PluginFileType {
    content_type: string;
    extensions: string[];
    icon?: string;
    name?: Record<string, string>;
}

export interface PluginEntry {
    id: string;
    name: Record<string, string>;
    version: string;
    file_types: PluginFileType[];
    /** The corpus content types this plugin contributes, each with the
     *  template its citations read under ("Blatt {sheet}"). A plugin with no
     *  browser module still contributes these — the manifest is the host's. */
    content_types: { id: string; label?: Record<string, string> }[];
    ui?: { module: string; styles?: string; ui_sdk: string };
}

/** A plugin after the host has tried to load its module. */
export interface LoadedPlugin extends PluginEntry {
    viewers: FileViewer[];
    /** How ONE of this plugin's items is drawn when it is shown enlarged and
     *  on its own — in an answer in the chat. Empty for a plugin that
     *  contributes none, and then the host draws a picture of the item. */
    embeds: ItemEmbed[];
    /**
     * Why this plugin's MODULE is not in the page, if it is not. The plugin
     * itself is still listed and its icons still draw: they came from the
     * manifest, which the host holds, and blanking them because a bundle
     * failed to parse would hide the one plugin that most needs explaining.
     */
    error?: string;
}

/**
 * Load one plugin's browser module.
 *
 * Everything here is about failing NARROWLY. A third party's bundle can throw
 * at import, export the wrong thing, or throw inside `register` — and none of
 * those may take the application with it, because the application is what a
 * person would use to find out that a plugin is broken.
 */
export async function loadPlugin(
    entry: PluginEntry,
    uiSdk: string,
    /** How to build the host for this plugin. A parameter rather than an import
     *  because assembling a host is the application's job and loading a module
     *  is this one's — the two only meet here, and keeping them apart is what
     *  lets either be exercised without the other. */
    makeHost: (plugin: { id: string; version: string }, uiSdk: string) => PluginHost,
): Promise<LoadedPlugin> {
    const base: LoadedPlugin = { ...entry, viewers: [], embeds: [] };
    if (!entry.ui) return base;

    if (major(entry.ui.ui_sdk) !== major(uiSdk)) {
        // The server refuses this too, at manifest time. Checked again here
        // because the two ends can be deployed apart, and loading a module
        // written against another host is exactly the failure that arrives
        // late and partially.
        return { ...base, error: `ui_sdk ${entry.ui.ui_sdk} ≠ ${uiSdk}` };
    }

    if (entry.ui.styles) attachStyles(entry.id, apiUrl(entry.ui.styles));

    // The backend names the module in the API's own space (`/api/plugins/…`);
    // an `import()` cannot be intercepted, so it is placed under the page's
    // base here. Its chunks and assets follow, being relative to it.
    let module: Partial<PluginModule>;
    try {
        module = (await import(/* @vite-ignore */ apiUrl(entry.ui.module))) as Partial<PluginModule>;
    } catch (err) {
        return { ...base, error: message(err) };
    }
    if (typeof module.register !== "function") {
        return { ...base, error: "its module exports no register()" };
    }

    let contribution: PluginContribution;
    try {
        contribution = await module.register(
            makeHost({ id: entry.id, version: entry.version }, uiSdk));
    } catch (err) {
        return { ...base, error: message(err) };
    }

    return { ...base,
             viewers: checkViewers(entry.id, contribution),
             embeds: checkEmbeds(entry.id, contribution) };
}

/** The plugin's stylesheet, once per plugin. A plugin cannot join the host's
 *  Tailwind `@source` scan at runtime — that ran at the host's build time, when
 *  its files did not exist — so it ships compiled CSS and draws colour from the
 *  host's CSS variables, which is what makes it follow the theme.
 *
 *  It lands in the host's `<head>`, after the application's own sheet, and
 *  every selector in it sits under `.mpa-plugin-ui` ({@link scoped}). */
function attachStyles(pluginId: string, href: string): void {
    const id = `mpa-plugin-styles-${pluginId}`;
    if (document.getElementById(id)) return;
    const link = document.createElement("link");
    link.id = id;
    link.rel = "stylesheet";
    link.href = href;
    document.head.append(link);
}

/**
 * Everything a plugin draws, inside the element its stylesheet is scoped to.
 *
 * Here and not at the mount points, because there is more than one mount point
 * and there are now more: the workbench column, the admin preview, the item
 * embed in an answer. A scope a surface has to remember to apply is a scope
 * some surface will not have, and the symptom would be one screen where a
 * plugin looks unstyled and every other screen fine.
 *
 * `display: contents` so the wrapper is not a box: the plugin's own root keeps
 * whatever height and layout the surface gives it, and `h-full` inside it still
 * resolves against the surface. The element is still in the tree, which is all
 * a descendant selector needs.
 */
function scoped(component: Component): Component {
    return {
        name: "PluginScope",
        setup(_props, { attrs }) {
            return () => h("div", { class: UI_SCOPE, style: { display: "contents" } },
                           [h(component, attrs)]);
        },
    };
}

function checkEmbeds(pluginId: string,
                     contribution: PluginContribution): ItemEmbed[] {
    const out: ItemEmbed[] = [];
    for (const embed of contribution?.embeds ?? []) {
        // Same refusal as a viewer with no component, and for the same reason:
        // a slot that renders nothing looks like the ITEM being broken, and
        // the person seeing it is reading an answer, not debugging a plugin.
        if (!embed?.component || !embed.contentTypes?.length) {
            console.warn(`plugin ${pluginId}: ignoring an embed with no`
                + " component or no content types");
            continue;
        }
        out.push({ ...embed, component: scoped(embed.component) });
    }
    return out;
}

function checkViewers(pluginId: string, contribution: PluginContribution): FileViewer[] {
    const out: FileViewer[] = [];
    for (const viewer of contribution?.viewers ?? []) {
        // A viewer with no component or no types is not a partial
        // contribution, it is a slot that will render nothing when somebody
        // opens a file — and look like the file being broken.
        if (!viewer?.component || !viewer.contentTypes?.length) {
            console.warn(`plugin ${pluginId}: ignoring a viewer with no`
                + " component or no content types");
            continue;
        }
        out.push({ ...viewer, component: scoped(viewer.component) });
    }
    return out;
}

function major(version: string): string {
    return String(version ?? "").split(".")[0];
}

function message(err: unknown): string {
    return err instanceof Error ? err.message : String(err);
}
