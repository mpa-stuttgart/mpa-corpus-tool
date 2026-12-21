import { computed } from "vue";
import type { PluginFocus, PluginPosition } from "@mpa/plugin-sdk";
import type { ViewerSurface } from "./viewerContext";
import { useViewerStore } from "@/stores/viewer";
import { useWorkbenchStore } from "@/stores/workbench";

/**
 * What the research workbench can do for a viewer drawn in its column.
 *
 * The four answers a {@link ViewerSurface} owes, given by the surface that has
 * all four: a header that names the open passage, a chat one column over to
 * quote into, and a notion of which column the keyboard belongs to.
 *
 * Here rather than inline in the column, because it is the definition of what
 * this surface IS and there is a second surface (the admin preview,
 * {@link quietSurface}) that answers differently. Two surfaces with different
 * answers is the whole reason these came off `PluginHost`, where they were
 * wired to the workbench whoever was asking — so a viewer in the admin preview
 * reported its scroll position into a header that was not on screen.
 */
export function useWorkbenchSurface(): ViewerSurface {
    const viewer = useViewerStore();
    const workbench = useWorkbenchStore();
    return {
        // Reactive: a second citation into an already-open file changes this
        // without the component being remounted, and a viewer that read it
        // once would look stuck.
        focus: computed<PluginFocus | undefined>(() => {
            const open = viewer.target;
            if (!open) return undefined;
            return { item: open.item as PluginFocus["item"], terms: open.hl ?? [],
                     ...(open.passages?.length ? { passages: open.passages } : {}) };
        }),
        // Ctrl+F belongs to the column a person is actually in.
        active: computed(() => workbench.activeColumn === "document"),
        showing: (at: PluginPosition | undefined) =>
            viewer.reportShowing(at?.item, at?.label),
        quotable: true,
    };
}
