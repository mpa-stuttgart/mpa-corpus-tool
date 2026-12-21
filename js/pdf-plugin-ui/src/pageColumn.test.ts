import { afterEach, describe, expect, it, vi } from "vitest";
import { KEEP_MARGIN, NEAR_MARGIN, lastAtOrAbove, pageWatcher, type Zone } from "./pageColumn";

describe("lastAtOrAbove", () => {
    const tops = Array.from({ length: 2000 }, (_, i) => i * 1000);
    const topOf = (i: number) => tops[i];

    it("finds the page the line falls on", () => {
        expect(lastAtOrAbove(tops.length, topOf, 1_234_567)).toBe(1234);
        expect(lastAtOrAbove(tops.length, topOf, 1_234_000)).toBe(1234);
        expect(lastAtOrAbove(tops.length, topOf, 1_233_999)).toBe(1233);
    });

    it("answers the first page above the column and the last below it", () => {
        expect(lastAtOrAbove(tops.length, topOf, -50)).toBe(0);
        expect(lastAtOrAbove(tops.length, topOf, 9e9)).toBe(1999);
        expect(lastAtOrAbove(0, topOf, 10)).toBe(0);
    });

    it("measures a dozen pages, not the column", () => {
        const measured = vi.fn(topOf);
        lastAtOrAbove(tops.length, measured, 1_999_500);
        expect(measured.mock.calls.length).toBeLessThanOrEqual(12);
    });
});

/** A stand-in for the browser's observer: records what it watches and lets
 *  the test say what crossed which margin. */
class FakeObserver {
    static made: FakeObserver[] = [];
    watched = new Set<Element>();
    readonly callback: (entries: { target: Element; isIntersecting: boolean }[]) => void;
    readonly options: { rootMargin: string };
    constructor(
        callback: (entries: { target: Element; isIntersecting: boolean }[]) => void,
        options: { rootMargin: string },
    ) {
        this.callback = callback;
        this.options = options;
        FakeObserver.made.push(this);
    }
    observe(el: Element) { this.watched.add(el); }
    unobserve(el: Element) { this.watched.delete(el); }
    disconnect() { this.watched.clear(); }
    cross(target: Element, isIntersecting: boolean) { this.callback([{ target, isIntersecting }]); }
}

describe("pageWatcher", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
        FakeObserver.made = [];
    });

    function setUp() {
        vi.stubGlobal("IntersectionObserver", FakeObserver);
        const watcher = pageWatcher({} as Element);
        const [near, kept] = FakeObserver.made;
        return { watcher, near, kept };
    }

    it("watches every page with one observer per zone", () => {
        const { watcher, near, kept } = setUp();
        const pages = Array.from({ length: 500 }, () => ({}) as Element);
        for (const el of pages) watcher.observe(el, () => {});
        expect(FakeObserver.made).toHaveLength(2);
        expect(near.options.rootMargin).toBe(NEAR_MARGIN);
        expect(kept.options.rootMargin).toBe(KEEP_MARGIN);
        expect(near.watched.size).toBe(500);
        expect(kept.watched.size).toBe(500);
    });

    it("tells each page about its own zones, until it stops listening", () => {
        const { watcher, near, kept } = setUp();
        const a = {} as Element;
        const b = {} as Element;
        const seen: [string, Zone, boolean][] = [];
        const stopA = watcher.observe(a, (zone, inside) => seen.push(["a", zone, inside]));
        watcher.observe(b, (zone, inside) => seen.push(["b", zone, inside]));
        near.cross(a, true);
        kept.cross(b, false);
        stopA();
        near.cross(a, false);
        expect(seen).toEqual([["a", "near", true], ["b", "kept", false]]);
        expect(near.watched.has(a)).toBe(false);
    });
});
