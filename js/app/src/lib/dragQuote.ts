/**
 * Dragging a SELECTED PASSAGE into a composer.
 *
 * The other half of {@link ./dragDoc}, and the difference is the whole point: a
 * report drag carries a document's identity and the agent opens it with its own
 * tools; a quote drag carries the passage itself, plus where it was picked up.
 * Those are the same two things {@link ./quotes} already distinguishes — this is
 * only how they cross a drag.
 *
 * Why it exists at all: quoting a passage was a CLICK (the floating pill over a
 * selection — gone since 2026-09-26, the drag is the one way now), and a
 * selection is the one thing in a browser that is draggable without anyone
 * asking for it. So the gesture people reach for first — mark it,
 * pull it into the chat — went through the browser's own text drag, which
 * carries `text/plain` and nothing else: the wording arrived, the report and the
 * page it came from did not. An answer built on a passage whose origin was
 * dropped on the way in cannot cite it, which is the one thing this tool
 * promises.
 *
 * A private MIME type, like the report drag, so a composer stays inert to
 * unrelated drops. `text/plain` is written ALONGSIDE it (the rendered quote
 * block, source line included) — that is what a drop into anything else in the
 * world gets, and it is still the passage with its origin rather than a bare
 * paragraph.
 */

import { quoteBlock, type Quote } from "./quotes";

/** Private drag MIME type for a dragged passage. */
export const QUOTE_DRAG_MIME = "application/x-mpa-quote";

/** Attach a passage to a `dragstart` (drag source: a selection over a viewer,
 *  or over the conversation). */
export function setQuoteDragData(event: DragEvent, quote: Quote): void {
    if (!event.dataTransfer) return;
    event.dataTransfer.setData(QUOTE_DRAG_MIME, JSON.stringify(quote));
    // What a drop OUTSIDE the app gets: the same block the prompt would carry,
    // source line included, so the origin survives into a mail or an editor
    // too. Set on purpose rather than left alone — the browser fills
    // `text/plain` with the raw selection, and that is the version without an
    // origin this whole module exists to stop handing out.
    event.dataTransfer.setData("text/plain", quoteBlock(quote));
    event.dataTransfer.effectAllowed = "copy";
}

/** Whether a drag carries a passage (drop target: `dragenter`/`dragover`). */
export function hasQuoteDragData(event: DragEvent): boolean {
    return event.dataTransfer?.types.includes(QUOTE_DRAG_MIME) ?? false;
}

/** The dragged passage read from a `drop`, or null if it carries none. */
export function readQuoteDragData(event: DragEvent): Quote | null {
    const raw = event.dataTransfer?.getData(QUOTE_DRAG_MIME);
    if (!raw) return null;
    try {
        const data = JSON.parse(raw) as Quote;
        return data && typeof data.text === "string" && data.text.trim()
            ? data
            : null;
    } catch {
        return null;
    }
}
