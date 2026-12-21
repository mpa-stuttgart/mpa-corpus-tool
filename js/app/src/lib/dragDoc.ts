/**
 * Dragging a report from the sources browser into the agent composer to add it
 * as a `#` reference.
 *
 * The drag carries the document identity on a private MIME type so the composer
 * accepts report drags but stays inert to unrelated drops (OS files, selected
 * text, other apps). The payload is exactly the shape
 * {@link addComposerReference} consumes.
 */

/** Private drag MIME type for a dragged report. */
export const DOC_DRAG_MIME = "application/x-mpa-doc-ref";

/** The document identity a report drag carries. */
export interface DocDragData {
    file: string;
    title?: string | null;
    mpa_no?: string | null;
    doc_type?: string | null;
}

/** Attach a document to a `dragstart` (drag source: a sources-browser row). */
export function setDocDragData(event: DragEvent, doc: DocDragData): void {
    if (!event.dataTransfer) return;
    event.dataTransfer.setData(DOC_DRAG_MIME, JSON.stringify(doc));
    event.dataTransfer.effectAllowed = "copy";
}

/** Whether a drag carries a report (drop target: `dragenter`/`dragover`). */
export function hasDocDragData(event: DragEvent): boolean {
    return event.dataTransfer?.types.includes(DOC_DRAG_MIME) ?? false;
}

/** The dragged document read from a `drop`, or null if it carries none. */
export function readDocDragData(event: DragEvent): DocDragData | null {
    const raw = event.dataTransfer?.getData(DOC_DRAG_MIME);
    if (!raw) return null;
    try {
        const data = JSON.parse(raw) as DocDragData;
        return data && typeof data.file === "string" ? data : null;
    } catch {
        return null;
    }
}
