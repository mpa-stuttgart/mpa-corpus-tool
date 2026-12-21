/**
 * What was clicked stays where it was when its column changes width
 * (2026-11-06).
 *
 * A click in one column often opens another: a citation opens the reader, a
 * file in the holdings tree opens it. The column clicked in gets narrower, its
 * text wraps onto more lines, everything above the clicked row grows, and the
 * row slides down, often out of view. The reader then has to find again what
 * they just clicked.
 *
 * So for a moment after a click (HOLD_MS), the clicked element is held at the
 * height it had in its scroll container, but only once that container has
 * changed width. A click that opens nothing changes no width, and this does
 * nothing. Scrolling by hand (wheel, touch, keys) ends the hold.
 */

/** How long after a click a change of width still counts as its doing. Long
 *  enough for a column to open and the reader to lay out its first frame. */
export const HOLD_MS = 1200;

/** What a click can be: the row, button or link around the clicked spot, so
 *  an icon inside a button holds the button. */
const HOLDABLE = "[data-source-nr], [data-tree-file], button, a, [role='button'], [role='treeitem'], li";

function scrollerOf(el: HTMLElement, stop: HTMLElement): HTMLElement | null {
    for (let node = el.parentElement; node && node !== stop.parentElement; node = node.parentElement) {
        const style = getComputedStyle(node);
        if (/(auto|scroll)/.test(style.overflowY) && node.scrollHeight > node.clientHeight) return node;
    }
    return null;
}

/** How far to scroll so the held element's top is back at `wanted` (its
 *  offset from the scroller's top at the click). Below a pixel it is noise. */
export function correction(wanted: number, now: number): number {
    const delta = now - wanted;
    return Math.abs(delta) < 1 ? 0 : delta;
}

/** Hold what is clicked inside `region` (the workbench). Returns the cleanup. */
export function holdClicked(region: HTMLElement): () => void {
    let frame = 0;
    let stopHold: (() => void) | null = null;

    function end() {
        cancelAnimationFrame(frame);
        frame = 0;
        stopHold?.();
        stopHold = null;
    }

    function onClick(e: MouseEvent) {
        end();
        const target = e.target as HTMLElement | null;
        const column = target?.closest<HTMLElement>("[data-column]");
        if (!target || !column) return;
        const el = target.closest<HTMLElement>(HOLDABLE) ?? target;
        const scroller = scrollerOf(el, column);
        if (!scroller) return;
        const top = () => el.getBoundingClientRect().top - scroller.getBoundingClientRect().top;
        const wanted = top();
        const width = scroller.clientWidth;
        const until = performance.now() + HOLD_MS;
        let moved = false;

        const byHand = () => end();
        const events = ["wheel", "touchmove", "keydown"] as const;
        for (const name of events) scroller.addEventListener(name, byHand, { passive: true });
        stopHold = () => {
            for (const name of events) scroller.removeEventListener(name, byHand);
        };

        const tick = () => {
            frame = 0;
            if (performance.now() > until || !el.isConnected || !scroller.isConnected) {
                end();
                return;
            }
            if (scroller.clientWidth !== width) moved = true;
            if (moved) {
                const delta = correction(wanted, top());
                if (delta) scroller.scrollTop += delta;
            }
            frame = requestAnimationFrame(tick);
        };
        frame = requestAnimationFrame(tick);
    }

    region.addEventListener("click", onClick, { capture: true });
    return () => {
        end();
        region.removeEventListener("click", onClick, { capture: true });
    };
}
