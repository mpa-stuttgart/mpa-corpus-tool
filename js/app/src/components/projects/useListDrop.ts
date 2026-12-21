import { ref, type Ref } from "vue";
import { mayWrite, type ProjectSummary } from "@/stores/projects";
import { carriesFiles } from "./dropImport";

/** Files dragged onto the project list: onto a row (into that project) or
 *  onto the list itself (into a new project, through `dropped`). */
export function useListDrop(
    dropped: Ref<File[]>,
    listEl: Ref<HTMLElement | null>,
    canCreate: Readonly<Ref<boolean>>,
    sendTo: (project: ProjectSummary, files: File[]) => Promise<void>,
) {
    /** What a file drag over the list is being offered to: the project under the
     *  pointer, or a new one ("new") for the list itself. Null while nothing is
     *  over it.
     *
     *  One ref rather than a flag per row: two rows lit at once is not a state a
     *  drop can be in, and two refs that have to agree eventually disagree. */
    const dropTarget = ref<number | "new" | null>(null);

    function onListDragOver(event: DragEvent) {
        if (!carriesFiles(event) || !canCreate.value) return;
        event.preventDefault();
        if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
        dropTarget.value = "new";
    }

    /** Leaving a CHILD fires this on the list as well, so the pointer is asked
     *  where it went: without that the highlight flickers off every time the drag
     *  crosses a row. */
    function onListDragLeave(event: DragEvent) {
        const to = event.relatedTarget as Node | null;
        if (to && listEl.value?.contains(to)) return;
        dropTarget.value = null;
    }

    function onListDrop(event: DragEvent) {
        dropTarget.value = null;
        if (!canCreate.value) return;
        const files = Array.from(event.dataTransfer?.files ?? []);
        if (files.length) dropped.value = files;
    }

    /** A row answers for itself, and stops there: the list behind it would
     *  otherwise claim the same drag a moment later and offer a new project over
     *  a project the pointer is sitting on. */
    function onRowDragOver(event: DragEvent, project: ProjectSummary) {
        if (!carriesFiles(event) || !mayWrite(project)) return;
        event.preventDefault();
        event.stopPropagation();
        if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
        dropTarget.value = project.id;
    }

    function onRowDrop(event: DragEvent, project: ProjectSummary) {
        event.preventDefault();
        event.stopPropagation();
        dropTarget.value = null;
        void sendTo(project, Array.from(event.dataTransfer?.files ?? []));
    }

    return {
        dropTarget, onListDragOver, onListDragLeave, onListDrop, onRowDragOver, onRowDrop,
    };
}
