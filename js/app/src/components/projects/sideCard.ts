/** Where a card goes beside a panel: right if it fits, else left, else below.
 *
 *  "What runs" used to sit under the scope picker, which on a laptop screen is
 *  below the fold of a popover that scrolls — the answer to "what would this
 *  level do" was out of sight exactly while a person hovered a level. Beside
 *  the panel it is on screen the whole time; below is only for a screen too
 *  narrow for two columns. */
export type Side = "right" | "left" | "below";

export function sideFor(
    panel: { left: number; right: number },
    viewportWidth: number,
    cardWidth: number,
    gap = 8,
    margin = 8,
): Side {
    if (panel.right + gap + cardWidth + margin <= viewportWidth) return "right";
    if (panel.left - gap - cardWidth - margin >= 0) return "left";
    return "below";
}
