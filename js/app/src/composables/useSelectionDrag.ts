import type { Ref } from "vue";
import { useEventListener } from "@vueuse/core";
import { setQuoteDragData } from "@/lib/dragQuote";
import { DOLLARS, mathAwareText } from "@/lib/mathText";
import { cleanChatSelection, type Quote, type QuoteSource } from "@/lib/quotes";

/**
 * A text selection inside a region, dragged into a composer as a quote.
 *
 * A selection drags without anyone asking for it, so this gesture happens
 * whether we serve it or not — and unserved the browser carries `text/plain`
 * and nothing else, so the wording lands in the chat and the place it came from
 * does not (see lib/dragQuote). Served, the drop gets a located quote: the
 * passage, cleaned for a model, plus where it was picked up.
 *
 * This is the whole of quoting out of a selection. Until 2026-09-26 a floating
 * pill ("Zum Chat hinzufügen") stood beside every settled selection and put the
 * same quote into the composer on a click. It went: a button that pops up over
 * every selection made to copy something is noise, and the drag was the gesture
 * people reached for anyway. Nothing is drawn here.
 *
 * `resolve` is what makes the passage citable: the host answers where the
 * selection sits — which turn of the conversation, say — and returns null for a
 * place that must not travel as a quote.
 */
export function useSelectionDrag(
    container: Ref<HTMLElement | null>,
    resolve: (range: Range, text: string) => QuoteSource | null,
): void {
    useEventListener(document, "dragstart", (event: DragEvent) => {
        if (startsInsideDraggable(event.target)) return;
        const quote = quoteOfSelection(container.value, window.getSelection(), resolve);
        if (quote) setQuoteDragData(event, quote);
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
 * alone — a report row, a file card. Those carry their own payload, and a stale
 * selection somewhere else on the page must not ride along with them.
 */
export function startsInsideDraggable(target: EventTarget | null): boolean {
    const from = target as Element | null;
    return Boolean(from?.closest?.("[draggable='true']"));
}

/**
 * The quotable passage under the live selection, or null.
 *
 * A real, non-empty range inside the region, that the host can place. Read
 * fresh from the selection at the moment of the drag, because that is the one
 * moment the answer matters.
 */
export function quoteOfSelection(
    host: Pick<Node, "contains"> | null,
    selection: LiveSelection | null,
    resolve: (range: Range, text: string) => QuoteSource | null,
): Quote | null {
    if (!host || !selection) return null;
    if (selection.isCollapsed || selection.rangeCount === 0) return null;
    const range = selection.getRangeAt(0);
    if (!host.contains(range.commonAncestorContainer)) return null;
    // A formula travels as its TeX in dollars — Markdown again in the composer
    // — not as the three copies KaTeX draws of it.
    const text = mathAwareText(range, DOLLARS) ?? selection.toString();
    if (!text.trim()) return null;
    const source = resolve(range, text);
    return source ? { ...source, text: cleanChatSelection(text) } : null;
}
