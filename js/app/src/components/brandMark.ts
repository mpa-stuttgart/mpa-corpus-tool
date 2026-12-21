import { createLucideIcon } from "@lucide/vue";

/**
 * The brand mark as a line icon: a stack of reports under a magnifier, the
 * badge of js/app/public/favicon.svg drawn in strokes — research across all
 * the MPA holdings, not one collection. Built in the lucide data format so it
 * inherits stroke, size and color like every other icon.
 *
 * The sheets leave a gap where the lens lies over them, as the badge's white
 * ring does: a line icon has no fill to cover what is behind.
 */
export const BrandMark = createLucideIcon("brand-mark", [
    // The back sheet: only the edges the front one does not hide.
    ["path", { d: "M9 5V4a1.5 1.5 0 0 1 1.5-1.5h7A1.5 1.5 0 0 1 19 4v6" }],
    // The front sheet, open at its lower right for the lens.
    ["path", { d: "M11.5 20.5h-5A1.5 1.5 0 0 1 5 19V7a1.5 1.5 0 0 1 1.5-1.5h7A1.5 1.5 0 0 1 15 7v2.5" }],
    ["path", { d: "M8 9.5h4" }],
    ["path", { d: "M8 12.5h3" }],
    ["circle", { cx: "16", cy: "16", r: "3.5" }],
    ["path", { d: "m18.5 18.5 2.5 2.5" }],
]);
