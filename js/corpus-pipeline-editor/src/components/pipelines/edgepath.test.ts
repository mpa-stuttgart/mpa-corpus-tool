import { describe, expect, it } from "vitest";
import {
    STUB,
    draggableSegments,
    fractionBefore,
    moveSegment,
    orthogonalPoints,
    pointAlong,
    roundedPath,
    simplify,
} from "./edgepath";
import type { Waypoint } from "../../stores/pipelines";

const source = { x: 0, y: 0 };
const target = { x: 400, y: 120 };

/** Every segment runs along an axis — the invariant the whole editor rests on. */
function isOrthogonal(points: Waypoint[]): boolean {
    return points.slice(1).every((p, i) => p.x === points[i].x || p.y === points[i].y);
}

describe("orthogonal connections", () => {
    it("routes with right angles and nothing else", () => {
        expect(isOrthogonal(orthogonalPoints(source, target))).toBe(true);
    });

    it("draws a straight line when the ports already line up", () => {
        expect(orthogonalPoints(source, { x: 400, y: 0 })).toEqual([
            source,
            { x: 400, y: 0 },
        ]);
    });

    it("jogs halfway across, not at the port", () => {
        // Turning immediately out of the port leaves a long line hugging the
        // target instead of a balanced connection.
        const points = orthogonalPoints(source, target);
        expect(points[1]).toEqual({ x: 200, y: 0 });
        expect(points[2]).toEqual({ x: 200, y: 120 });
    });

    it("goes around when the target lies to the left", () => {
        // The return edge of a wrapped band: it has to leave right, travel back
        // on its own channel and come in from the left.
        const back = orthogonalPoints(source, { x: -300, y: 200 });
        expect(isOrthogonal(back)).toBe(true);
        expect(Math.max(...back.map((p) => p.x))).toBe(STUB);
        expect(back[back.length - 1]).toEqual({ x: -300, y: 200 });
    });

    it("keeps right angles even when the bends do not line up", () => {
        // Bends come from ELK and from dragging, and neither guarantees that
        // consecutive ones share a coordinate. A corner is inserted where they
        // do not.
        const points = orthogonalPoints(source, target, [
            { x: 90, y: -60 },
            { x: 250, y: 200 },
        ]);
        expect(isOrthogonal(points)).toBe(true);
        expect(points[0]).toEqual(source);
        expect(points[points.length - 1]).toEqual(target);
    });

    it("snaps a bend that nearly meets the port it aims at", () => {
        // ELK routes to the port position it was given; the canvas draws from
        // the handle it measured. A pixel of disagreement would otherwise show
        // as a hairline dog-leg beside every port, with a phantom grip on it.
        const points = orthogonalPoints(source, target, [
            { x: 180, y: 1 },
            { x: 180, y: 119 },
        ]);
        expect(points).toEqual([
            source,
            { x: 180, y: 0 },
            { x: 180, y: 120 },
            target,
        ]);
    });

    it("offers no grip on a segment too short to grab", () => {
        const points = orthogonalPoints(source, target, [
            { x: 200, y: 0 },
            { x: 200, y: 6 },
            { x: 260, y: 6 },
        ]);
        for (const s of draggableSegments(points)) {
            expect(Math.abs(s.a.x - s.b.x) + Math.abs(s.a.y - s.b.y)).toBeGreaterThan(9);
        }
    });

    it("does not leave a bend that does not bend", () => {
        expect(
            simplify([
                { x: 0, y: 0 },
                { x: 50, y: 0 },
                { x: 100, y: 0 },
                { x: 100, y: 50 },
            ]),
        ).toEqual([
            { x: 0, y: 0 },
            { x: 100, y: 0 },
            { x: 100, y: 50 },
        ]);
    });
});

describe("dragging a segment", () => {
    it("offers a grip on every segment, the two at the ports included", () => {
        const points = orthogonalPoints(source, target);
        const segments = draggableSegments(points);
        expect(segments.map((s) => s.index)).toEqual([0, 1, 2]);
        expect(segments[1].horizontal).toBe(false);
        expect(segments[1].mid).toEqual({ x: 200, y: 60 });
    });

    it("bends the line at a port instead of pulling it off the handle", () => {
        // The segment leaving the port is anchored at one end. Dragging it
        // moves the free end, and the route keeps its stub and turns behind
        // it — which is how a bend is introduced beside a card at all.
        const points = orthogonalPoints(source, target);
        const after = orthogonalPoints(source, target, moveSegment(points, 0, 40));
        expect(isOrthogonal(after)).toBe(true);
        expect(after[0]).toEqual(source);
        expect(after[after.length - 1]).toEqual(target);
        // Out of the port at the port's own height, then the turn.
        expect(after[1]).toEqual({ x: STUB, y: 0 });
        expect(after[2]).toEqual({ x: STUB, y: 40 });
        expect(after[3]).toEqual({ x: 200, y: 40 });
    });

    it("bends the line at the target port the same way", () => {
        const points = orthogonalPoints(source, target);
        const last = draggableSegments(points).at(-1)!;
        const after = orthogonalPoints(source, target, moveSegment(points, last.index, -50));
        expect(isOrthogonal(after)).toBe(true);
        expect(after[after.length - 1]).toEqual(target);
        // Arrives at the handle's own height, having turned one stub before it.
        expect(after[after.length - 2]).toEqual({ x: 400 - STUB, y: 120 });
        expect(after[after.length - 3]).toEqual({ x: 400 - STUB, y: 70 });
    });

    it("gives a straight connection a jog when it is dragged", () => {
        // Two ports that happen to line up have a route of two points and no
        // free end at all: the drag has to write the whole jog, or the one
        // shape in the editor that cannot be routed by hand would be the
        // commonest one.
        const level = { x: 400, y: 0 };
        const points = orthogonalPoints(source, level);
        expect(points).toHaveLength(2);
        const after = orthogonalPoints(source, level, moveSegment(points, 0, 60));
        expect(isOrthogonal(after)).toBe(true);
        expect(after[0]).toEqual(source);
        expect(after[after.length - 1]).toEqual(level);
        expect(after.some((p) => p.y === 60)).toBe(true);
    });

    it("offers no grip on the stub of a line that already bends at the port", () => {
        // There the drag has nothing left to do: the turn it would make is
        // drawn, and the vertical it turns into carries a grip of its own.
        const points = orthogonalPoints(source, target, [{ x: STUB, y: 120 }]);
        const first = draggableSegments(points).find((s) => s.index === 0);
        expect(first).toBeUndefined();
    });

    it("moves the segment along its normal and keeps the route orthogonal", () => {
        const points = orthogonalPoints(source, target);
        const moved = moveSegment(points, 1, -70);
        const after = orthogonalPoints(source, target, moved);
        expect(isOrthogonal(after)).toBe(true);
        // The vertical jog moved left by 70; both its ends came along.
        expect(after[1]).toEqual({ x: 130, y: 0 });
        expect(after[2]).toEqual({ x: 130, y: 120 });
    });

    it("moves a horizontal segment up and down instead", () => {
        const points = orthogonalPoints(source, target, [
            { x: 120, y: -80 },
            { x: 280, y: -80 },
        ]);
        const horizontal = draggableSegments(points).find((s) => s.horizontal)!;
        const moved = moveSegment(points, horizontal.index, 30);
        const after = orthogonalPoints(source, target, moved);
        expect(isOrthogonal(after)).toBe(true);
        expect(after.some((p) => p.y === -50)).toBe(true);
    });

    it("survives dragging until a segment collapses", () => {
        // Push the jog onto the port's own column: the route degenerates and
        // must still come out as a valid line rather than as NaN.
        const points = orthogonalPoints(source, target);
        const moved = moveSegment(points, 1, -200);
        const after = orthogonalPoints(source, target, moved);
        expect(isOrthogonal(after)).toBe(true);
        expect(roundedPath(after, 10)).not.toMatch(/NaN/);
    });
});

describe("labels and drawing", () => {
    it("places the label a third along the line, not at the middle", () => {
        // Four branches of one classifier converge on the same input, so their
        // midpoints land within a few pixels of each other and the labels pile
        // into a stack. Near the source the routes are still apart.
        const points = orthogonalPoints(source, target);
        const at = pointAlong(points, 0.33);
        expect(at.x).toBeLessThan(pointAlong(points, 0.5).x + 1);
        expect(at.x).toBeGreaterThan(source.x);
    });

    it("rounds every corner and keeps the endpoints exact", () => {
        const points = orthogonalPoints(source, target);
        const d = roundedPath(points, 10);
        expect(d.startsWith("M 0,0")).toBe(true);
        expect(d.endsWith("L 400,120")).toBe(true);
        expect(d.match(/Q /g)).toHaveLength(points.length - 2);
    });

    it("never rounds a corner wider than its own segment", () => {
        const d = roundedPath(
            [
                { x: 0, y: 0 },
                { x: 100, y: 0 },
                { x: 100, y: 4 },
                { x: 200, y: 4 },
            ],
            10,
        );
        const xs = [...d.matchAll(/[-\d.]+,[-\d.]+/g)].map((m) => Number(m[0].split(",")[0]));
        expect(Math.max(...xs)).toBeLessThanOrEqual(200);
        expect(Math.min(...xs)).toBeGreaterThanOrEqual(0);
    });
});

describe("fractionBefore", () => {
    // A straight line of 200 units, so the arithmetic is checkable by hand.
    const line = [{ x: 0, y: 0 }, { x: 200, y: 0 }];

    it("measures back from the end in canvas units, not in percent", () => {
        expect(fractionBefore(line, 20)).toBeCloseTo(0.9, 5);
        expect(pointAlong(line, fractionBefore(line, 20)).x).toBeCloseTo(180, 5);
    });

    it("keeps the same visible distance on a much longer route", () => {
        const long = [{ x: 0, y: 0 }, { x: 2000, y: 0 }];
        expect(pointAlong(long, fractionBefore(long, 20)).x).toBeCloseTo(1980, 5);
    });

    it("stays on the line when the route is shorter than the distance asked for", () => {
        const short = [{ x: 0, y: 0 }, { x: 10, y: 0 }];
        // 60 units back on a 10-unit hop: as far back as it can go, still on
        // the line.
        expect(fractionBefore(short, 60)).toBeCloseTo(0.2, 5);
        expect(pointAlong(short, fractionBefore(short, 60)).x).toBeCloseTo(2, 5);
    });
});
