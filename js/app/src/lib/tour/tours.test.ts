/// <reference types="node" />
import { readFileSync, readdirSync } from "node:fs";
import { basename, join, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
// The MERGED catalogues, not the application's own: two tours speak from the
// editor package's, and what has to resolve at runtime is the merge.
import { messages } from "@/i18n/messages";
import { COLUMN_ORDER } from "@/stores/workbench";
import { TOUR_ANCHORS, type TourAnchor } from "./anchors";
import { TOURS, TOURS_BY_ID, tourKey } from "./tours";

/**
 * The guard over the guided tours.
 *
 * A tour fails in the one way that is invisible: driver.js finds nothing,
 * skips the step, and the tour is a step shorter for everyone who runs it
 * afterwards. Nothing throws, nothing is logged, and the person it was written
 * for is the last one who could report it. So the three ways it can rot get a
 * test each — an anchor renamed out from under a step, a text key that exists
 * in one language only, and a tour that nothing offers.
 *
 * The templates are read from disk rather than mounted: this suite has no DOM,
 * and what it is checking is what the SOURCE says, which is where the mistake
 * is made.
 */

const SRC = fileURLToPath(new URL("../..", import.meta.url));
/** The pipeline editor is a package of its own, and two tours point into it —
 *  so its templates are part of what "is this anchor really there" means. The
 *  same two roots `motion.test.ts` walks. */
const EDITOR = join(SRC, "..", "..", "corpus-pipeline-editor", "src");

function vueFiles(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) return vueFiles(full);
        return entry.name.endsWith(".vue") ? [full] : [];
    });
}

/** Comments are not markup — a note explaining an anchor must not count as one. */
function withoutComments(source: string): string {
    return source.replace(/<!--[\s\S]*?-->/g, "").replace(/\/\*[\s\S]*?\*\//g, "");
}

/**
 * The anchor names a template declares.
 *
 * Both spellings count: the plain `data-tour="sources.search"` and the bound
 * `:data-tour="index === 0 ? 'sources.hit' : undefined"` a list uses to mark
 * only its first row.
 */
function declaredAnchors(source: string): string[] {
    const found: string[] = [];
    // Not preceded by `[`: that is a SELECTOR, and a component may well name
    // an anchor to ask whether a press landed on it (the holdings head asks it
    // about the hand-off button). Reading a name is not declaring it.
    for (const [, value] of withoutComments(source).matchAll(/(?<!\[):?data-tour="([^"]*)"/g)) {
        if (/^[\w.]+$/.test(value)) found.push(value);
        else for (const [, name] of value.matchAll(/'([\w.]+)'/g)) found.push(name);
    }
    return found;
}

const FILES = [...vueFiles(join(SRC, "components")), ...vueFiles(EDITOR)];

/**
 * Anchor name → the templates that declare it.
 *
 * A SET of files, not a count of occurrences: a surface that comes in two
 * mutually exclusive shapes declares the same anchor twice in one template
 * (the holdings field is a plain search box or a query field; the first row of
 * the list is a hit group or a document row). That is one anchor in one place.
 * Two FILES would not be — then two surfaces answer to one name and which one
 * a step lands on is whichever the document happens to hold first.
 */
const DECLARED = new Map<string, Set<string>>();
for (const file of FILES) {
    for (const name of declaredAnchors(readFileSync(file, "utf8"))) {
        const at = DECLARED.get(name) ?? new Set<string>();
        at.add(file);
        DECLARED.set(name, at);
    }
}

/** An anchor with a `data-tour` of its own, as against one that borrows a name
 *  the house already gives the element (`data-column`) or narrows a shared
 *  `data-tour` by the column it stands in. */
function isOwn(anchor: TourAnchor): boolean {
    return TOUR_ANCHORS[anchor] === `[data-tour="${anchor}"]`;
}

/** Every `[attribute="value"]` in a selector, in order. */
function parts(selector: string): [string, string][] {
    return [...selector.matchAll(/\[([\w-]+)="([^"]+)"\]/g)].map((m) => [m[1], m[2]]);
}

/**
 * The `data-tour` names a selector mentions, whether or not they are anchor
 * names themselves: a shared `data-tour` narrowed by the column it stands in
 * is addressed through that column, under a name of its own.
 */
const REFERENCED = new Set(
    Object.values(TOUR_ANCHORS).flatMap((selector) =>
        parts(selector).filter(([attribute]) => attribute === "data-tour").map(([, name]) => name),
    ),
);

describe("every step points at something that exists", () => {
    for (const tour of TOURS) {
        for (const step of tour.steps) {
            if (!step.anchor) continue;
            const anchor = step.anchor;
            it(`${tour.id}/${step.key} → ${anchor}`, () => {
                expect(TOUR_ANCHORS).toHaveProperty(anchor);
                if (isOwn(anchor)) expect([...(DECLARED.get(anchor) ?? [])]).toHaveLength(1);
            });
        }
    }

    it("declares no anchor the catalogue has stopped using", () => {
        const used = new Set(TOURS.flatMap((tour) => tour.steps.map((step) => step.anchor)));
        expect(Object.keys(TOUR_ANCHORS).filter((name) => !used.has(name as TourAnchor)))
            .toEqual([]);
    });

    it("puts every own anchor in exactly one template", () => {
        const wrong = [...REFERENCED]
            .filter((name) => (DECLARED.get(name)?.size ?? 0) !== 1)
            .sort();
        expect(wrong).toEqual([]);
    });

    it("marks nothing with a data-tour the catalogue does not know", () => {
        const unknown = [...DECLARED.keys()].filter((name) => !REFERENCED.has(name)).sort();
        expect(unknown).toEqual([]);
    });

    it("borrows only attributes that are really there", () => {
        // `[data-column="sources"]` is written as `:data-column="id"` in the
        // column, so the literal never appears — what has to hold is that the
        // attribute exists and that the value is a column there is. A shared
        // `data-tour` narrowed by a column has to satisfy both halves.
        const borrowed = Object.entries(TOUR_ANCHORS).filter(([name]) => !isOwn(name as TourAnchor));
        expect(borrowed.length).toBeGreaterThan(0);
        for (const [, selector] of borrowed) {
            const pieces = parts(selector);
            expect(pieces.length, selector).toBeGreaterThan(0);
            for (const [attribute, value] of pieces) {
                if (attribute === "data-column") {
                    expect(COLUMN_ORDER, selector).toContain(value);
                    expect(FILES.some((f) => readFileSync(f, "utf8").includes("data-column")))
                        .toBe(true);
                } else if (attribute === "data-tour") {
                    expect(DECLARED.get(value)?.size ?? 0, selector).toBe(1);
                } else {
                    expect(FILES.some((f) => readFileSync(f, "utf8").includes(attribute)))
                        .toBe(true);
                }
            }
        }
    });

    it("never points at a plugin's own surface", () => {
        // The host does not know what is inside a plugin sheet and must not
        // anchor into one (docs/develop/guided-tours.md, section 7, point 4).
        const inside = FILES.filter((f) => f.includes("plugin"))
            .filter((f) => declaredAnchors(readFileSync(f, "utf8")).length > 0);
        expect(inside).toEqual([]);
    });

    it("hands an anchor given to a component on to an element", () => {
        // `<AnalysisStatusBar data-tour="…">` passes the name down as a
        // fallthrough attribute, and Vue drops it when the component's root is
        // no single element — a bare slot, a fragment, a library wrapper that
        // renders none. A console warning is all that says so; the step is
        // simply gone. So a component of the app that is given an anchor opens
        // with an element, or with another such component that does, or
        // forwards `$attrs` itself. The library wrappers under `ui/` are given
        // anchors too and forward them by construction; they are not read.
        const own = new Map(
            FILES.filter((f) => !f.includes(`${sep}ui${sep}`)).map((f) => [basename(f, ".vue"), f]),
        );
        const reaches = (file: string, seen: Set<string>): boolean => {
            const source = readFileSync(file, "utf8");
            if (/inheritAttrs:\s*false/.test(source) && /v-bind="\$attrs"/.test(source)) return true;
            const body = withoutComments(source.slice(source.search(/^<template>/m) + "<template>".length));
            const root = body.match(/<([A-Za-z][\w-]*)/)?.[1] ?? "";
            if (/^[a-z]/.test(root) && root !== "template" && root !== "slot") return true;
            const next = own.get(root);
            if (!next || seen.has(next)) return false;
            return reaches(next, new Set([...seen, next]));
        };
        const dropped: string[] = [];
        for (const file of FILES) {
            const body = withoutComments(readFileSync(file, "utf8"));
            for (const [, tag, attributes] of body.matchAll(/<([A-Z]\w*)\b([^<>]*?)\/?>/g)) {
                if (!/:?data-tour="/.test(attributes)) continue;
                const target = own.get(tag);
                if (target && !reaches(target, new Set([target]))) dropped.push(tag);
            }
        }
        expect(dropped).toEqual([]);
    });
});

describe("every word a tour says exists in both languages", () => {
    function has(catalogue: unknown, path: string): boolean {
        let node: unknown = catalogue;
        for (const part of path.split(".")) {
            if (node === null || typeof node !== "object") return false;
            node = (node as Record<string, unknown>)[part];
            if (node === undefined) return false;
        }
        return true;
    }

    const de = messages["de"];
    const en = messages["en-US"];

    const keys = [
        "tours.next",
        "tours.previous",
        "tours.done",
        "tours.progress",
        "tours.menu.title",
        "tours.menu.hint",
        "tours.menu.here",
        "tours.menu.seen",
        "tours.menu.settings",
        "tours.preference.label",
        "tours.preference.hint",
        "tours.preference.reset",
        ...TOURS.flatMap((tour) => [
            // Through `tourKey`, because two of them speak from the editor
            // package's own catalogue (Tour.keyBase) — and the whole point of
            // this check is that those are not the ones nobody notices.
            tourKey(tour, "title"),
            tourKey(tour, "hint"),
            `tours.menu.tier.${tour.tier}`,
            ...tour.steps.flatMap((step) => [
                tourKey(tour, `step.${step.key}.title`),
                tourKey(tour, `step.${step.key}.body`),
            ]),
        ]),
    ];

    it("finds every key in German", () => {
        expect(keys.filter((key) => !has(de, key))).toEqual([]);
    });

    it("finds every key in English", () => {
        expect(keys.filter((key) => !has(en, key))).toEqual([]);
    });

    it("keeps the two placeholders driver.js fills in", () => {
        // The progress line runs through two templating languages: vue-i18n
        // fills `{current}`/`{total}` with driver.js's own `{{current}}` /
        // `{{total}}`, which driver then replaces with the numbers. Both ends
        // have to hold — asking for the key without the two values leaves
        // vue-i18n interpolating them with nothing, and the footer reads as a
        // lone " of " in the corner. Which is exactly what shipped once.
        for (const catalogue of [de, en]) {
            const text = (catalogue as { tours: { progress: string } }).tours.progress;
            expect(text).toContain("{current}");
            expect(text).toContain("{total}");
        }
        const source = readFileSync(join(SRC, "lib/tour/driver.ts"), "utf8");
        const call = /progressText:\s*t\(\s*"tours\.progress"\s*,([\s\S]*?)\}\),/.exec(source);
        expect(call, "progressText must pass both placeholders").not.toBeNull();
        expect(call![1]).toContain("{{current}}");
        expect(call![1]).toContain("{{total}}");
    });
});

describe("the catalogue itself", () => {
    it("has no id twice", () => {
        expect(new Set(TOURS.map((tour) => tour.id)).size).toBe(TOURS.length);
    });

    it("reaches every tour by its id", () => {
        expect(Object.keys(TOURS_BY_ID).sort()).toEqual(TOURS.map((tour) => tour.id).sort());
    });

    it("gives every tour something to show", () => {
        // An empty tour is a question mark that does nothing when pressed.
        //
        // This rule used to have a second half, about steps that apply only
        // under a condition (`TourStep.when`): a tour whose every step was
        // conditional could come up empty. The one step that ever carried a
        // condition was "you can interject while it works", and it went with
        // the tour that ran over a working column.
        expect(TOURS.filter((tour) => tour.steps.length === 0).map((tour) => tour.id))
            .toEqual([]);
    });

    it("names only real tours at a page's head", () => {
        // `<TourHelpButton :tours="['eval', 'compare']" />` — a typo here is a
        // question mark that opens a menu with a blank row in it.
        const named = FILES.flatMap((file) =>
            [...readFileSync(file, "utf8").matchAll(/:tours="\[([^\]]*)\]"/g)].flatMap((m) =>
                [...m[1].matchAll(/'([\w-]+)'/g)].map((id) => id[1]),
            ),
        );
        expect(named.length).toBeGreaterThan(0);
        expect(named.filter((id) => !(id in TOURS_BY_ID)).sort()).toEqual([]);
    });

    it("gives every page-scoped tour a question mark at a head", () => {
        // The rule from section 5: a page carries its help at its head, the
        // workbench carries it in the rail. A route-scoped tour that no header
        // names is one only the rail can reach — which is the workbench's
        // arrangement, on a page that is not the workbench.
        const named = new Set(
            FILES.flatMap((file) =>
                [...readFileSync(file, "utf8").matchAll(/:tours="\[([^\]]*)\]"/g)].flatMap((m) =>
                    [...m[1].matchAll(/'([\w-]+)'/g)].map((id) => id[1]),
                ),
            ),
        );
        const missing = TOURS.filter((tour) => tour.scope.kind === "route")
            .filter((tour) => !named.has(tour.id))
            .map((tour) => tour.id)
            .sort();
        // The run view and the pipeline editor are the exception the doc
        // names: both already carry a question mark that means something else,
        // and no second one stands beside an existing one.
        expect(missing).toEqual(["pipeline-editor", "runs-operate", "runs-watch"]);
    });

    it("declares what the route watch reads before the watch runs", () => {
        // The route watch in the help menu is `immediate`, so it runs during
        // setup — before any `const` written below it exists. TypeScript sees
        // nothing (the reference is legal, the dead zone is a runtime rule) and
        // the build is clean; the app throws on mount, and the rail with it.
        // It did, on 2026-09-07. So the order of two lines is a test.
        const menu = readFileSync(join(SRC, "components", "tour", "TourMenu.vue"), "utf8");
        const watchAt = menu.indexOf("watch(");
        const offeredAt = menu.indexOf("const offered");
        expect(offeredAt).toBeGreaterThan(-1);
        expect(watchAt).toBeGreaterThan(-1);
        expect(offeredAt).toBeLessThan(watchAt);
    });

    it("offers every tour somewhere", () => {
        // The help menu groups by tier and by scope; a tour outside both is one
        // nobody can ask for.
        for (const tour of TOURS) {
            expect([1, 2, 3]).toContain(tour.tier);
            expect(["app", "column", "route"]).toContain(tour.scope.kind);
            if (tour.scope.kind === "column") expect(COLUMN_ORDER).toContain(tour.scope.column);
        }
    });
});

/**
 * What a tour is written down as having been.
 *
 * A tour is destroyed for three different reasons and only one of them is the
 * reader being done with it (`TourEnd` in `driver.ts`). Until 2026-09-08 they
 * were one reason: the promise resolved in `onDestroyed`, which fires for all
 * of them alike, so a tour cancelled after two of its six steps was written
 * into the memory as seen and never offered again.
 *
 * It bit on the two pages most likely to have a tour running. Both write what
 * they are showing into the address once their data arrives — the editor puts
 * the graph it opened into the path, the run view puts the run and the step —
 * and the route watch, which read `fullPath`, took that for a navigation and
 * ended the tour that its own page had just started.
 *
 * Three lines carry the fix and none of them can be run without a browser, so
 * they are read instead. That is the same bargain the placement rules make one
 * file over: what is testable here is the decision, and the decision is a line.
 */
describe("a tour that was interrupted has not been seen", () => {
    const driver = readFileSync(join(SRC, "lib", "tour", "driver.ts"), "utf8");
    const store = readFileSync(join(SRC, "stores", "tours.ts"), "utf8");
    const menu = readFileSync(join(SRC, "components", "tour", "TourMenu.vue"), "utf8");

    it("tells the reader's own ending from every other one", () => {
        // driver.js calls `onDestroyStarted` for a destroy the READER asked
        // for — Done, the close button, Esc, a click on the dim — and never
        // for `destroy()` called from code. It is the only hook that can tell
        // the two apart, so the distinction has to be made there.
        expect(driver).toContain("onDestroyStarted");
        expect(driver).toContain("byTheReader");
    });

    it("writes down only that ending", () => {
        expect(store).toContain('end === "shown"');
    });

    it("does not mistake an address for a surface", () => {
        // The route watch reads the route NAME. `fullPath` moves whenever a
        // page writes what it is showing into its own address, which is not a
        // navigation and must not end anything.
        expect(menu).not.toContain("route.fullPath");
        expect(menu).toContain("String(route.name ?? \"\")");
    });

    it("builds nothing until the page has stopped building itself", () => {
        // An anchor being present is not the page being finished: the editor's
        // palette is there the moment the view mounts, and the graph, the
        // cards and the inspector arrive over the network afterwards — under a
        // tour that has already counted its steps and measured its first box.
        expect(driver).toContain("await settled()");
    });
});
