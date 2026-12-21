import type { Waypoint } from "../../stores/pipelines";

/**
 * Geometry of a connection on the pipeline canvas.
 *
 * Connections are ORTHOGONAL: every segment runs along an axis, corners are
 * right angles. That is not decoration — it is what makes a dense graph
 * followable, because a line that only ever turns by ninety degrees can be
 * traced with the eye across a crowd of other lines.
 *
 * The invariant holds through editing too. A segment is dragged along its own
 * normal — a horizontal one moves up and down, a vertical one left and right —
 * so both its ends stay in line with the neighbouring segments and the route
 * cannot be bent into a diagonal by hand.
 *
 * Waypoints are the bends, in order from source to target. They are layout,
 * like a node position: saved with the graph, never part of a step
 * fingerprint.
 */

/** How far a connection runs straight out of a port before it may turn. */
export const STUB = 20;

/**
 * Below this, two coordinates are meant to be the same one.
 *
 * Bends come from the layout engine, which routes to the port position it was
 * given; the canvas draws from the handle position it measured. The two agree
 * to within a pixel or so, and the difference shows up as a hairline dog-leg
 * beside every port — plus a phantom segment with a grip on it. A bend that
 * close to a line it is trying to meet is snapped onto it.
 */
const SNAP = 4;

/** The shortest segment worth a grip. Anything less is a rounding artefact,
 *  and a grip on it would be unusable anyway. */
const GRIPPABLE = 10;

/** The shortest segment at a PORT worth a grip: the stub it keeps, and room
 *  for the turn behind it to be seen. Shorter than this and the line already
 *  bends beside the node, which is what the drag would have produced. */
const BENDABLE = 2 * STUB;

export interface Segment {
    /** Index of this segment's first point in the rendered polyline. */
    index: number;
    a: Waypoint;
    b: Waypoint;
    horizontal: boolean;
    mid: Waypoint;
}

/**
 * The polyline actually drawn: the two endpoints with every bend between them,
 * axis-aligned throughout.
 *
 * Without waypoints this is the default route — out of the port, one jog
 * halfway across, into the target — which is what a connection looks like
 * until someone moves it.
 */
export function orthogonalPoints(
    source: Waypoint,
    target: Waypoint,
    waypoints: Waypoint[] = [],
): Waypoint[] {
    if (!waypoints.length) return simplify(defaultRoute(source, target));
    const points: Waypoint[] = [source, { x: source.x + STUB, y: source.y }];
    for (const w of snapped(waypoints, source, target)) pushOrthogonal(points, w);
    pushOrthogonal(points, { x: target.x - STUB, y: target.y });
    pushOrthogonal(points, target);
    return simplify(points);
}

/** Pull near-misses onto the line they were aiming at: first the two ports,
 *  then each bend onto the one before it. */
function snapped(waypoints: Waypoint[], source: Waypoint, target: Waypoint): Waypoint[] {
    const to = (value: number, ...candidates: number[]) =>
        candidates.find((c) => Math.abs(value - c) <= SNAP) ?? value;
    const out: Waypoint[] = [];
    for (const w of waypoints) {
        const previous = out[out.length - 1];
        out.push({
            x: to(w.x, ...(previous ? [previous.x] : []), source.x, target.x),
            y: to(w.y, ...(previous ? [previous.y] : []), source.y, target.y),
        });
    }
    return out;
}

/**
 * Source out to the right, target in from the left, one jog between them.
 *
 * When the target lies to the LEFT — a ring in a draft, say, which is the one
 * thing the layout still draws backwards — the line cannot simply jog: it has
 * to leave right, travel back on a channel of its own, and come in from the
 * left again.
 */
function defaultRoute(source: Waypoint, target: Waypoint): Waypoint[] {
    if (target.x - source.x >= 2 * STUB) {
        const jog = Math.round((source.x + target.x) / 2);
        return [source, { x: jog, y: source.y }, { x: jog, y: target.y }, target];
    }
    const out = source.x + STUB;
    const back = target.x - STUB;
    const channel = Math.round((source.y + target.y) / 2);
    return [
        source,
        { x: out, y: source.y },
        { x: out, y: channel },
        { x: back, y: channel },
        { x: back, y: target.y },
        target,
    ];
}

/** Append a point, inserting a corner when the step is not already axis-aligned.
 *  The corner turns away from the direction of travel, so a route alternates
 *  horizontal and vertical instead of stepping twice the same way. */
function pushOrthogonal(points: Waypoint[], next: Waypoint): void {
    const last = points[points.length - 1];
    if (last.x === next.x || last.y === next.y) {
        points.push(next);
        return;
    }
    const previous = points[points.length - 2];
    const wasHorizontal = !previous || previous.y === last.y;
    points.push(wasHorizontal ? { x: last.x, y: next.y } : { x: next.x, y: last.y });
    points.push(next);
}

/** Drop duplicates and points that lie in the middle of a straight run — a
 *  bend that does not bend is a handle the user cannot use for anything. */
export function simplify(points: Waypoint[]): Waypoint[] {
    const out: Waypoint[] = [];
    for (const p of points) {
        const last = out[out.length - 1];
        if (last && last.x === p.x && last.y === p.y) continue;
        out.push(p);
    }
    for (let i = out.length - 2; i > 0; i -= 1) {
        const [a, b, c] = [out[i - 1], out[i], out[i + 1]];
        if ((a.x === b.x && b.x === c.x) || (a.y === b.y && b.y === c.y)) {
            out.splice(i, 1);
        }
    }
    return out;
}

/**
 * The segments that may be dragged: every one of them, the two that touch a
 * port included.
 *
 * Those two are anchored at one end, and that end stays where it is — what a
 * drag does there is BEND the line: the route keeps its stub out of the port,
 * turns, and runs on where the pointer put it ({@link moveSegment} moves the
 * free end only, and {@link orthogonalPoints} draws the corner). Introducing a
 * bend beside a node had no gesture at all before: the segment nearest the
 * card is the one a reader wants out of the way of another card, and it was
 * the one piece of every connection that could not be touched.
 *
 * A terminal segment needs room for that stub and a visible turn, so it is
 * offered later than an interior one — below that it is already bent, and the
 * vertical it bends into is a grip of its own.
 */
export function draggableSegments(points: Waypoint[]): Segment[] {
    const out: Segment[] = [];
    for (let i = 0; i < points.length - 1; i += 1) {
        const [a, b] = [points[i], points[i + 1]];
        const terminal = i === 0 || i === points.length - 2;
        const shortest = terminal ? BENDABLE : GRIPPABLE;
        if (Math.abs(a.x - b.x) + Math.abs(a.y - b.y) < shortest) continue;
        out.push({
            index: i,
            a,
            b,
            horizontal: a.y === b.y,
            mid: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 },
        });
    }
    return out;
}

/**
 * Move one segment along its normal.
 *
 * The two ends move together, so the segment keeps its orientation and the
 * neighbours it joins stay perpendicular to it — orthogonality is preserved by
 * construction rather than repaired afterwards. Returns the new waypoint list:
 * every interior point of the route, which is what the edge stores from the
 * moment it is touched by hand.
 *
 * An end that sits ON a port is not among them — the route's endpoints are the
 * handles themselves and never stored — so dragging the segment at a node
 * moves its free end alone. The line then leaves the port as it always did,
 * turns one stub out, and runs on: a bend where there was none, which is the
 * only way to introduce one beside a card.
 */
export function moveSegment(
    points: Waypoint[],
    index: number,
    delta: number,
): Waypoint[] {
    const horizontal = points[index].y === points[index + 1].y;
    // A route with no bend at all is anchored at BOTH ends, so there is no
    // free end to move: the drag has to write the whole jog. Two points, one
    // stub out of each port — the shape the line would have been given had the
    // ports not happened to line up.
    if (points.length === 2) {
        const [from, to] = points;
        const out = from.x + STUB;
        const back = to.x - STUB;
        const [left, right] = back - out >= 1
            ? [out, back]
            : [(from.x + to.x) / 2, (from.x + to.x) / 2];
        return [
            { x: Math.round(left), y: Math.round(from.y + delta) },
            { x: Math.round(right), y: Math.round(to.y + delta) },
        ];
    }
    return points.slice(1, -1).map((p, i) => {
        // slice(1) shifts every index down by one.
        const at = i + 1;
        if (at !== index && at !== index + 1) return p;
        return horizontal
            ? { x: p.x, y: Math.round(p.y + delta) }
            : { x: Math.round(p.x + delta), y: p.y };
    });
}

/** Rounded corners on an axis-aligned polyline, each clamped to half the
 *  shorter of its two segments so two close bends cannot bulge. */
export function roundedPath(points: Waypoint[], radius: number): string {
    if (points.length < 2) return "";
    let d = `M ${points[0].x},${points[0].y}`;
    for (let i = 1; i < points.length - 1; i += 1) {
        const here = points[i];
        const a = towards(here, points[i - 1], Math.min(radius, distance(points[i - 1], here) / 2));
        const b = towards(here, points[i + 1], Math.min(radius, distance(here, points[i + 1]) / 2));
        d += ` L ${a.x},${a.y} Q ${here.x},${here.y} ${b.x},${b.y}`;
    }
    const last = points[points.length - 1];
    return `${d} L ${last.x},${last.y}`;
}

/**
 * A point a given fraction along the route, measured ALONG the line — which is
 * what places the queue of items waiting in front of a step, at even distances
 * whatever the line does on its way there.
 */
export function pointAlong(points: Waypoint[], fraction: number): Waypoint {
    if (points.length < 2) return points[0] ?? { x: 0, y: 0 };
    const lengths = points.slice(1).map((p, i) => distance(points[i], p));
    const target = lengths.reduce((a, b) => a + b, 0) * fraction;
    let walked = 0;
    for (let i = 0; i < lengths.length; i += 1) {
        if (walked + lengths[i] >= target) return towards(points[i], points[i + 1], target - walked);
        walked += lengths[i];
    }
    return points[points.length - 1];
}

/**
 * The fraction of the route that lies `back` canvas units before its end.
 *
 * A fraction is the wrong unit for "just in front of the step": on a short hop
 * 0.9 is twenty units, on a wrapped band it is two hundred. The items that
 * cannot enter a step have to pile up at the same visible distance from it
 * whatever the line does on its way there.
 */
export function fractionBefore(points: Waypoint[], back: number): number {
    if (points.length < 2) return 0;
    const total = points
        .slice(1)
        .reduce((sum, p, i) => sum + distance(points[i], p), 0);
    if (total <= 0) return 0;
    // On a short hop the queue cannot keep its full distance from the step; it
    // moves in rather than off the line. Clamping the DISTANCE and not the
    // fraction is what keeps a long route looking the same as a short one.
    return Math.max(0, (total - Math.min(back, total * 0.8)) / total);
}

function distance(a: Waypoint, b: Waypoint): number {
    return Math.hypot(b.x - a.x, b.y - a.y) || 1;
}

function towards(from: Waypoint, to: Waypoint, by: number): Waypoint {
    const len = distance(from, to);
    return { x: from.x + ((to.x - from.x) / len) * by, y: from.y + ((to.y - from.y) / len) * by };
}
