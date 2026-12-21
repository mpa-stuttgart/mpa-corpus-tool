import { computed, type Ref } from "vue";
import type { PluginHost } from "@mpa/plugin-sdk";
import { useAuthStore } from "@/stores/auth";
import { useSettingsStore } from "@/stores/settings";
import { apiUrl } from "@/lib/apiBase";

/**
 * The host, as one plugin's browser module sees it.
 *
 * Built per plugin rather than shared, so `host.plugin.id` is the plugin's own
 * and a contribution can be namespaced with it instead of with a literal — a
 * plugin registered under a different id in some deployment still works.
 *
 * Everything on it is something a plugin cannot work out for itself. There is
 * no store handle, no plugin address and no way to a byte except the host's one
 * door: a plugin that wants its own data asks its own service, server-side,
 * where the host can see the hop.
 *
 * And nothing about WHERE its viewer is drawn. That is per mount and lives on
 * {@link makeViewerContext}: a plugin is one thing, and the workbench column
 * and the admin preview are two surfaces with different answers about what a
 * viewer may report to and quote into.
 */
export function makePluginHost(
    plugin: { id: string; version: string },
    uiSdk: string,
    pinia?: unknown,
): PluginHost {
    const auth = useAuthStore(pinia as never);
    const settings = useSettingsStore(pinia as never);
    return {
        plugin,
        uiSdk,
        user: computed(() => auth.user) as Readonly<Ref<PluginHost["user"]["value"]>>,
        locale: computed(() => settings.language) as Readonly<Ref<string>>,
        theme: computed(() => settings.theme) as Readonly<Ref<"light" | "dark">>,
        contentUrl(fileId, options) {
            const query = new URLSearchParams();
            // The version PINS a generation: bytes that have since been
            // replaced answer 409 rather than quietly being something else.
            if (options?.version != null) query.set("version", String(options.version));
            // The file said AGAIN, in the form some step made of it. A kind
            // nothing produced answers with the file itself and says so in
            // `X-Content-Rendition` — a scan nobody has read yet shows,
            // unsearchable, rather than 404ing in a viewer.
            if (options?.rendition) query.set("rendition", options.rendition);
            // And made now, by the plugin that claims the file, where nothing
            // has made it yet (ui_sdk 2.4).
            if (options?.rendition && options.make) query.set("make", "1");
            if (options?.download) query.set("download", "1");
            const tail = query.toString();
            return apiUrl(tail ? `/api/content/${fileId}?${tail}` : `/api/content/${fileId}`);
        },
        // ui_sdk 2.5: where an API path of the host is from this page, for the
        // address a module puts in an `<img src>` or `<a href>` itself.
        apiUrl: (path) => apiUrl(path),
    };
}
