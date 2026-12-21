/**
 * Zoom where the reader points (2026-11-06).
 *
 * A pinch or Ctrl+wheel changed the scale and left `scrollTop`/`scrollLeft`
 * where they were. Every page grew at once, so the spot under the pointer slid
 * away, towards the end of the document when zooming in. The reader had to
 * find the place again after each step.
 *
 * Now the point under the pointer is held: before the scale changes, the
 * anchor is written down as a page and a fraction of that page's box; after
 * the new boxes are laid out, the scroller moves by however far that same
 * fraction landed from the pointer. The page and not the column, because the
 * gaps and padding between pages do not scale, and a column fraction would
 * drift by them on every step. Buttons anchor at the middle of the view.
 */

export interface Box {
    left: number;
    top: number;
    width: number;
    height: number;
}

/** A point in client coordinates. */
export interface Point {
    x: number;
    y: number;
}

/** Where the anchor sits on its page, as fractions of the page box. A point
 *  in the gap beside or between pages gives a fraction outside 0..1, which
 *  is still the right answer to within the gap. */
export interface Anchor {
    page: number;
    fx: number;
    fy: number;
    point: Point;
}

/** The page whose box is nearest to `point` vertically (the one it lies on,
 *  when it lies on one). `null` without pages. */
export function pageAt(pages: readonly { page: number; box: Box }[], point: Point): { page: number; box: Box } | null {
    let best: { page: number; box: Box } | null = null;
    let bestDist = Infinity;
    for (const entry of pages) {
        const { top, height } = entry.box;
        const dist = point.y < top ? top - point.y : point.y > top + height ? point.y - top - height : 0;
        if (dist < bestDist) {
            best = entry;
            bestDist = dist;
            if (dist === 0) break;
        }
    }
    return best;
}

export function anchorOn(page: number, box: Box, point: Point): Anchor {
    return {
        page,
        fx: box.width ? (point.x - box.left) / box.width : 0,
        fy: box.height ? (point.y - box.top) / box.height : 0,
        point,
    };
}

/** How far to scroll so the anchor is under its point again, given the
 *  anchor page's box after the zoom. */
export function scrollDelta(anchor: Anchor, after: Box): Point {
    return {
        x: after.left + anchor.fx * after.width - anchor.point.x,
        y: after.top + anchor.fy * after.height - anchor.point.y,
    };
}
