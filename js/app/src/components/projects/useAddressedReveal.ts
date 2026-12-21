import { nextTick, ref, watch, type Ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useProjectsStore, type FileNode } from "@/stores/projects";

/** The projects page opened at an address from elsewhere: a project, a file
 *  in it, or a piece of that file. Returns the piece to reveal. */
export function useAddressedReveal(
    selected: Ref<FileNode | null>,
    marked: Ref<number[]>,
    showItems: () => void,
    openProject: (id: number) => Promise<void>,
) {
    const route = useRoute();
    const router = useRouter();
    const store = useProjectsStore();
    const revealed = ref<{ type: string; id: number } | null>(null);

    /**
     * "Show me this piece" from somewhere else in the application — a neighbour of
     * a vector, which may be any file of the corpus (`EditorHost.revealItem`).
     *
     * A one-shot query, dropped once it has been carried out: this page keeps its
     * project, its file and its tab in its own state and puts none of them in the
     * address, so a `file=` left standing would describe a page that has moved on.
     * The runs view treats `?review=1` the same way and for the same reason.
     *
     * The tab is set AFTER the selection has flushed, so the rule that moves a
     * folder's tab back to the viewer has seen the file first.
     *
     * The file may sit in folders nobody has opened, and the tree is read a level
     * at a time: the way down to it is read first (`store.reveal`), or it is not
     * in the tree to be selected.
     */
    watch(() => [route.query.project, route.query.file, route.query.item],
          async () => {
        // Read out first, drop after: the address is cleared inside this handler
        // and `route.query` is reactive, so anything still read from it below
        // would be read off a query that has just gone.
        const fileId = Number(route.query.file);
        const projectId = Number(route.query.project);
        const wanted = String(route.query.item ?? "");
        const cut = wanted.lastIndexOf(":");
        const itemId = Number(wanted.slice(cut + 1));
        if (!Number.isFinite(fileId) || fileId <= 0) return;
        // A file alone is "open this file in its project" — from the reader of
        // the holdings, from a run's error list (2026-11-03); with an item, the
        // piece inside it is shown as well.
        const piece = cut > 0 && Number.isFinite(itemId) && itemId > 0
            ? { type: wanted.slice(0, cut), id: itemId } : null;
        if (route.query.item !== undefined && !piece) return;
        void router.replace({ name: "projects" });

        if (Number.isFinite(projectId) && projectId > 0
            && store.current?.id !== projectId) {
            selected.value = null;
            marked.value = [];
            await store.open(projectId);
        }
        await store.reveal(fileId);
        const node = store.flat.find((n) => n.id === fileId);
        if (!node) return;
        selected.value = node;
        if (!piece) return;
        await nextTick();
        showItems();
        revealed.value = piece;
    }, { immediate: true });

    /** "Open this project" from elsewhere — the groups page lists a group's
     *  projects. The same one-shot query as above, with only the project in it. */
    watch(() => [route.query.project, route.query.file], async () => {
        const projectId = Number(route.query.project);
        if (route.query.file !== undefined || !Number.isFinite(projectId) || projectId <= 0) return;
        void router.replace({ name: "projects" });
        if (store.current?.id !== projectId) await openProject(projectId);
    }, { immediate: true });

    // A different file is a different division: whatever was revealed in the last
    // one is not in this one.
    watch(() => selected.value?.id, () => (revealed.value = null));

    return revealed;
}
