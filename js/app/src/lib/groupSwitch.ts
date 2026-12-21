import type { RouteLocationRaw } from "vue-router";
import { useRunsStatusStore } from "@mpa/corpus-pipeline-editor";
import { router } from "@/router";
import { administersCurrentGroup, canCompare, useAuthStore } from "@/stores/auth";
import { useComparisonStore } from "@/stores/comparison";
import { useAdminStore } from "@/stores/admin";
import { useProjectsStore } from "@/stores/projects";
import { useSearchStore } from "@/stores/search";
import { useSettingsStore } from "@/stores/settings";
import { useViewerStore } from "@/stores/viewer";
import { useWorkbenchStore } from "@/stores/workbench";
import { useAgent } from "@/composables/useAgent";
import { clearComposerFilters, clearComposerQuotes, clearComposerReferences } from "@/composables/useComposer";
import { useConfigs } from "@/composables/useConfigs";
import { useFilters } from "@/composables/useFilters";
import { useProjectGroups } from "@/composables/useProjectGroups";
import { useProjectTree } from "@/composables/useProjectTree";
import { forgetDocs } from "@/lib/reportFile";

/**
 * Read in another group, in place (2026-10-15).
 *
 * It used to load the page anew: what the page holds lives in many stores,
 * and a fresh start was the one certain way to drop all of it. It cost a
 * blank page and the whole bundle for what is a change of context. Now the
 * page moves: the routed region is keyed on the group (`auth.place`), so
 * whatever page is open mounts again and asks its own questions in the new
 * group; what lives outside a component — module caches, stores, the open
 * chat and document — is dropped here, by name, because nothing re-mounts it.
 *
 * `target` is where the page goes; null stays where it is. `keepChat` is for
 * the one caller that switches BECAUSE of a chat (`chatHistory.loadChat`): the
 * chat in the address is the one to open, and the re-mounted page opens it.
 */
export async function enterGroup(
    groupId: number,
    target: RouteLocationRaw | null,
    { keepChat = false }: { keepChat?: boolean } = {},
): Promise<boolean> {
    const auth = useAuthStore();
    if (auth.user?.group === groupId) {
        if (target) await router.push(target);
        return true;
    }
    if (!(await auth.switchGroup(groupId))) return false;
    const before = router.currentRoute.value.matched.at(-1)?.components?.default;
    if (target) await router.push(target);
    forgetGroup({ keepChat });
    // A push to another page mounted it in the new group already; only a page
    // that stayed (the projects page, the research view across its three
    // routes) needs the key to move.
    if (router.currentRoute.value.matched.at(-1)?.components?.default === before) {
        auth.movedGroup();
    }
    return true;
}

/** Drop everything read in the group the page has left. */
export function forgetGroup({ keepChat = false }: { keepChat?: boolean } = {}): void {
    if (!keepChat) useAgent().newChat();
    clearComposerReferences();
    clearComposerQuotes();
    clearComposerFilters();
    useSearchStore().resetFilters();
    // A data state is a run of one group's pipeline; in another it names
    // nothing, and the server would read it anyway for the global admin.
    useSettingsStore().setDataStateRunId(null);
    useViewerStore().clear();
    useWorkbenchStore().closeColumn("document");
    useProjectsStore().forget();
    useProjectTree().forget();
    useProjectGroups().forget();
    forgetDocs();
    void useFilters().load(true);
    void useConfigs().load(true);
    // A comparison sets runs of the group left side by side (2026-12-14):
    // in the new one they name nothing, and it may not compare at all.
    const settings = useSettingsStore();
    useComparisonStore().reset(settings.defaultLlm);
    const routeName = String(router.currentRoute.value.name ?? "");
    if (routeName.startsWith("compare") && !canCompare(useAuthStore().user)) {
        void router.replace({ name: "home" });
    } else if (routeName === "compare-run") {
        void router.replace({ name: "compare" });
    }
    useAdminStore().reconnect();
    if (administersCurrentGroup(useAuthStore().user)) void useRunsStatusStore().load();
}
