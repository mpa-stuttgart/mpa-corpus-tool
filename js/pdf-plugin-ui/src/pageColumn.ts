/**
 * A long report costs what is near the view, not what is in the file.
 *
 * A 2000-page report lagged: each scroll frame looked the current page up by
 * walking the column from page 1, each lookup a `querySelector` over every
 * page; every page asked pdf.js for its proxy and kept an observer of its own
 * the moment the report opened; and a page that had been looked at once kept
 * its full-resolution canvas and its text layer until the report closed. Each
 * of those grows with the length of the file. What is left grows with the
 * height of the view: the column is searched by bisection, one pair of
 * observers watches every page, and a page far enough away gives its raster
 * back.
 */

/** Index of the last page whose top edge is at or above `y`, 0 when none is.
 *  The pages stand in document order, so their tops rise and bisection finds
 *  it in a dozen measurements where walking the column took one per page. */
export function lastAtOrAbove(count: number, topOf: (index: number) => number, y: number): number {
    let lo = 0;
    let hi = count - 1;
    let best = 0;
    while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (topOf(mid) <= y) {
            best = mid;
            lo = mid + 1;
        } else {
            hi = mid - 1;
        }
    }
    return best;
}

/** Where a page stands to the view: `near` is drawn, outside `kept` it gives
 *  its raster back. Two margins rather than one, so a page scrolled just past
 *  the edge and back is not drawn twice. */
export type Zone = "near" | "kept";

/** Rendered within one and a half views above and below. */
export const NEAR_MARGIN = "150% 0px";
/** Released beyond four. A page at the fitted width is roughly a view high,
 *  so about a dozen rasters stay alive whatever the length of the report. */
export const KEEP_MARGIN = "400% 0px";

export interface PageWatcher {
    /** Report `el`'s zones to `onChange` until the returned stop is called. */
    observe(el: Element, onChange: (zone: Zone, inside: boolean) => void): () => void;
    disconnect(): void;
}

/** One observer per zone for the whole column, instead of one per page. */
export function pageWatcher(root: Element): PageWatcher {
    const handlers = new Map<Element, (zone: Zone, inside: boolean) => void>();
    const make = (zone: Zone, rootMargin: string) => new IntersectionObserver(
        (entries) => {
            for (const entry of entries) handlers.get(entry.target)?.(zone, entry.isIntersecting);
        },
        { root, rootMargin },
    );
    const near = make("near", NEAR_MARGIN);
    const kept = make("kept", KEEP_MARGIN);
    return {
        observe(el, onChange) {
            handlers.set(el, onChange);
            near.observe(el);
            kept.observe(el);
            return () => {
                handlers.delete(el);
                near.unobserve(el);
                kept.unobserve(el);
            };
        },
        disconnect() {
            near.disconnect();
            kept.disconnect();
            handlers.clear();
        },
    };
}
