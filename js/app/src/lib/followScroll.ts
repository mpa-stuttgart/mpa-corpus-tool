/**
 * How the conversation follows a streaming turn (2026-09-26).
 *
 * It used to jump to the very end on every token: fine for a row of research
 * steps, useless for an answer, whose first line had slid out of the top of the
 * view before anyone had read it. Two rules instead:
 *
 * - **Glide.** Each frame covers a share of the way (`FOLLOW_SHARE`), so a new
 *   line eases into view instead of snapping.
 * - **Stop where reading starts.** Once the top of the streaming answer has
 *   reached the top of the view (`ANCHOR_GAP` below it), following ends; the
 *   answer grows underneath and is read from its first line. A reader who goes
 *   down past that point themselves — "Zum Ende", or scrolling there — is
 *   followed to the end again.
 *
 * Following never scrolls up.
 */

/** Room left above the answer's first line when the view holds on it, px. */
export const ANCHOR_GAP = 12;
/** Share of the remaining way covered per frame. */
export const FOLLOW_SHARE = 0.2;

export interface FollowView {
    /** The largest scrollTop — the end of the conversation. */
    bottom: number;
    /** The streaming answer's top in scroll coordinates; null: none streaming,
     *  or the reader asked for the end. */
    anchor: number | null;
    scrollTop: number;
}

/** Where following is heading. */
export function followTarget({ bottom, anchor, scrollTop }: FollowView): number {
    if (anchor === null) return bottom;
    const hold = Math.max(0, anchor - ANCHOR_GAP);
    // Already below the hold: only the reader goes there, so follow them on.
    if (scrollTop > hold + 1) return bottom;
    return Math.min(bottom, hold);
}

/** The next scrollTop on the way from `current` to `target`. */
export function followStep(current: number, target: number, instant = false): number {
    const way = target - current;
    if (way < 1) return current;
    if (instant) return Math.round(target);
    return Math.round(current + Math.min(way, Math.max(1, Math.ceil(way * FOLLOW_SHARE))));
}
