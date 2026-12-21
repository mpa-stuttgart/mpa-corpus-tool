import type { Ref } from "vue";
import { useEventListener } from "@vueuse/core";
import { cleanPdfSelection } from "./selection";

/** A passage out of the text layer, located: the page it starts on and the
 *  label the host shows for it. */
export interface SelectedPassage {
    label: string;
    page: number;
    text: string;
}

/** Where a selection sits, as the reader answers it — or null for a place that
 *  must not travel as a quote. */
export type ResolvePassage = (range: Range) => { label: string; page: number } | null;

/**
 * A selection in the page column, dragged out as a quote.
 *
 * A selection drags without anyone asking for it, so this gesture happens
 * whether the reader serves it or not — and unserved the browser carries
 * `text/plain` and nothing else, so the wording lands in the chat and the
 * report and page it came from do not. Served, the drop arrives as the quote
 * `view.cite` would make.
 *
 * This is the whole of quoting out of the reader. Until 2026-09-26 a floating
 * pill stood beside every settled selection and cited it on a click; it went
 * because a button popping up over every selection made to copy something was
 * noise. Nothing is drawn here — a reader that wants a button again brings its
 * own and calls `view.cite`.
 *
 * Handed UP through `onDrag` rather than put on the drag here: where a passage
 * goes is the surface's answer (`view.dragQuote`, and `view.quotable` for
 * whether there is anywhere at all), and this module does not know which
 * surface it is on.
 *
 * A copy of the host's own composable (`composables/useSelectionDrag.ts`),
 * which a plugin cannot import: `@mpa/app` is private, and a third party has
 * no more access to it than to the host's database.
 */
export function useSelectionDrag(
    container: Ref<HTMLElement | null>,
    resolve: ResolvePassage,
    onDrag: (event: DragEvent, passage: SelectedPassage) => void,
): void {
    useEventListener(document, "dragstart", (event: DragEvent) => {
        if (startsInsideDraggable(event.target)) return;
        const passage = passageOfSelection(container.value, window.getSelection(), resolve);
        if (passage) onDrag(event, passage);
    });
}

/** The four answers a drag needs from the DOM `Selection` — as an interface, so
 *  the decision below can be read without a browser. */
export interface LiveSelection {
    isCollapsed: boolean;
    rangeCount: number;
    getRangeAt(index: number): Range;
    toString(): string;
}

/**
 * A drag that starts inside an element that declares itself draggable is left
 * alone — it carries its own payload, and a selection left somewhere else on
 * the page must not ride along with it.
 */
export function startsInsideDraggable(target: EventTarget | null): boolean {
    const from = target as Element | null;
    return Boolean(from?.closest?.("[draggable='true']"));
}

/**
 * The quotable passage under the live selection, or null.
 *
 * A real, non-empty range inside the page column, that the reader can place.
 * Read fresh from the selection at the moment of the drag, because that is the
 * one moment the answer matters.
 */
export function passageOfSelection(
    host: Pick<Node, "contains"> | null,
    selection: LiveSelection | null,
    resolve: ResolvePassage,
): SelectedPassage | null {
    if (!host || !selection) return null;
    if (selection.isCollapsed || selection.rangeCount === 0) return null;
    const range = selection.getRangeAt(0);
    if (!host.contains(range.commonAncestorContainer)) return null;
    const text = selection.toString();
    if (!text.trim()) return null;
    const source = resolve(range);
    return source ? { ...source, text: cleanPdfSelection(text) } : null;
}
