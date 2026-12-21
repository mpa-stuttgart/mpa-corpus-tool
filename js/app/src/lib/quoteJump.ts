/**
 * Jumping back to the place a chat quote was taken from.
 *
 * A quote out of the conversation carries no anchor — only its text and which
 * kind of turn it came from (see lib/quotes). That is enough to find it again:
 * the passage is looked up in the turns above the question that quotes it, and
 * the match itself is selected, so the user sees the sentence and not just the
 * message it lives in. Matching is loose because the rendered markdown wraps and
 * spaces differently than the selection the user once made.
 */
import type { InjectionKey } from "vue";
import { findLoose } from "./looseMatch";

/** How a quoted turn is reached from inside a message: the conversation provides
 *  the jump (it owns the scrolling viewport), a message asks for it. Returns
 *  false when the passage is nowhere to be found, so the caller can fall back to
 *  simply showing it. */
export const CHAT_QUOTE_JUMP = Symbol("chatQuoteJump") as InjectionKey<
    (text: string, beforeIndex: number) => boolean
>;

interface Piece {
    node: Text;
    /** Offset of this node's text inside the joined text of the message. */
    start: number;
}

/** The visible text of a message plus where each part of it lives in the DOM.
 *  Quote chips are skipped: a passage quoted twice must not find the chip that
 *  shows it, only the turn that said it. */
function collect(el: HTMLElement): { text: string; pieces: Piece[] } {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, {
        acceptNode: (node) =>
            node.parentElement?.closest("[data-quote-chip]")
                ? NodeFilter.FILTER_REJECT
                : NodeFilter.FILTER_ACCEPT,
    });
    const pieces: Piece[] = [];
    let text = "";
    while (walker.nextNode()) {
        const node = walker.currentNode as Text;
        pieces.push({ node, start: text.length });
        text += node.data;
    }
    return { text, pieces };
}

/** The DOM position of a character offset in that joined text. */
function pointAt(pieces: Piece[], offset: number): { node: Text; offset: number } | null {
    for (const piece of pieces) {
        if (offset <= piece.start + piece.node.length) {
            return { node: piece.node, offset: offset - piece.start };
        }
    }
    return null;
}

/** The range covering `text` inside one message, or null if it is not there. */
function rangeOf(el: HTMLElement, text: string): Range | null {
    const { text: hay, pieces } = collect(el);
    const [match] = findLoose(hay, text);
    if (!match) return null;
    const from = pointAt(pieces, match.start);
    const to = pointAt(pieces, match.end);
    if (!from || !to) return null;
    const range = document.createRange();
    range.setStart(from.node, from.offset);
    range.setEnd(to.node, to.offset);
    return range;
}

/**
 * Scroll the conversation to the passage `text` came from and select it.
 * Searched are the turns above `beforeIndex` (a quote can only come from
 * something already said), nearest one first. Returns whether the passage was
 * found — a turn that has since been edited away simply has no place to go to.
 */
export function jumpToChatQuote(root: HTMLElement, text: string, beforeIndex: number): boolean {
    const messages = Array.from(root.querySelectorAll<HTMLElement>("[data-quote-index]"))
        .filter((el) => Number(el.dataset.quoteIndex) < beforeIndex)
        .reverse();
    for (const el of messages) {
        const range = rangeOf(el, text);
        if (!range) continue;
        const selection = window.getSelection();
        selection?.removeAllRanges();
        selection?.addRange(range);
        // Centred by hand rather than via scrollIntoView: only the conversation
        // should move, and the passage — not the message around it — is what has
        // to end up in the middle.
        const rect = range.getBoundingClientRect();
        const host = root.getBoundingClientRect();
        root.scrollTo({
            top: root.scrollTop + rect.top - host.top - (root.clientHeight - rect.height) / 2,
            behavior: "smooth",
        });
        return true;
    }
    return false;
}
