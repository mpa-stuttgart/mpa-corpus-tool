/**
 * How a file tree is laid out, in one place, because there are two of them.
 *
 * The rail's {@link ProjectTree} is a reading surface and the admin page's
 * {@link ProjectTreeNode} is an editing one — drop targets, selection, the
 * primary marker — so they are separate components on purpose. Their GEOMETRY
 * is not a matter of opinion though: a triangle that is four pixels off its
 * neighbour reads as a bug in both, and fixing it twice by eye is how the two
 * surfaces drift apart.
 *
 * Where the first level begins is the one thing each surface decides for
 * itself: in the rail it has to meet the chevron of the project row above it,
 * on the admin page it is simply the container's own inset.
 */

/** One level of nesting: the width of an icon. */
export const STEP = 16;

/** From a row's icon column to the guide of the level it hangs under: half an
 *  icon, which is where the parent's chevron has its middle. */
export const GUIDE = 8;

/** Where a row's icon column starts. */
export function indent(root: number, depth: number): number {
    return root + depth * STEP;
}
