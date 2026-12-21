import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * The guard over `motion.css`.
 *
 * Every overlay used to carry its own chain of shadcn animation utilities, and
 * because each chain was written out per component they drifted: the dialog ran
 * 200 ms over a veil that ran 150 ms, the scroll dialog animated its backdrop
 * and not its box, and two surfaces had no animation at all. The fix was to
 * name a ROLE per surface and keep the timing in one file — which only holds as
 * long as nobody hand-writes a chain again. A re-introduced `animate-in` is
 * invisible in review (it looks like the shadcn default, because it is) and
 * invisible in use (it animates, just differently from everything else), so it
 * gets a test rather than a convention.
 *
 * The chains are not banned by one grep over everything: the plugin UIs are
 * separate packages with their own scoped sheets and do not import
 * `motion.css`, so this test covers exactly the two packages that DO share it.
 */

const here = fileURLToPath(new URL(".", import.meta.url));
const APP = here;
const EDITOR = join(here, "..", "..", "corpus-pipeline-editor", "src");

/** Which role each overlay primitive must name. A file may name more than one:
 *  the scroll dialog is a veil with a panel inside it. */
const ROLES: Record<string, string[]> = {
    "ui/dialog/DialogOverlay.vue": ["motion-veil"],
    "ui/dialog/DialogContent.vue": ["motion-panel"],
    "ui/dialog/DialogScrollContent.vue": ["motion-veil", "motion-panel"],
    "ui/popover/PopoverContent.vue": ["motion-anchored"],
    "ui/select/SelectContent.vue": ["motion-anchored"],
    "ui/tooltip/TooltipContent.vue": ["motion-hint"],
};

/** The host keeps its primitives under components/; the editor package has its
 *  own copy directly under src/. Same files, two roots. */
const ROOTS: [string, string][] = [
    [join(APP, "components"), "app"],
    [EDITOR, "editor"],
];

/** Comments are not markup. A note that says "this used to be `animate-in`" is
 *  exactly the kind of sentence worth writing, and it must not read as the
 *  thing it is warning about. */
function withoutComments(source: string): string {
    return source.replace(/<!--[\s\S]*?-->/g, "").replace(/\/\*[\s\S]*?\*\//g, "");
}

function vueFiles(dir: string): string[] {
    const out: string[] = [];
    for (const entry of readdirSync(dir)) {
        const full = join(dir, entry);
        if (statSync(full).isDirectory()) out.push(...vueFiles(full));
        else if (entry.endsWith(".vue")) out.push(full);
    }
    return out;
}

describe("every overlay primitive names a motion role", () => {
    for (const [root, label] of ROOTS) {
        for (const [file, roles] of Object.entries(ROLES)) {
            it(`${label}: ${file} is ${roles.join(" + ")}`, () => {
                const source = readFileSync(join(root, ...file.split("/")), "utf8");
                for (const role of roles) expect(source).toContain(role);
            });
        }
    }
});

describe("nothing hand-writes an animation chain any more", () => {
    for (const [root, label] of ROOTS) {
        it(`${label} names no animate-in/animate-out`, () => {
            const offenders = vueFiles(root)
                .filter((f) => /\banimate-(in|out)\b/.test(withoutComments(readFileSync(f, "utf8"))))
                .map((f) => f.slice(root.length + 1));
            expect(offenders).toEqual([]);
        });
    }
});

/**
 * The same drift, one layer out. The chat columns each carried their own
 * copy of the arrival — identical keyframes, 280 ms, on a curve nothing else
 * uses — while the departure they pair with ran 150 ms on the house curve. It
 * looked deliberate in each file and disorderly on screen, which is the failure
 * this whole file exists to catch, so the columns get the same treatment as the
 * overlays: name the role, say nothing about the timing.
 */
describe("a column arrives on the house's timing", () => {
    const COLUMNS: [string, string][] = [
        ["components/workbench/WorkbenchColumn.vue", "motion-column-in-left"],
        // The swarm column (2026-09-26) joins to the right of the chat it
        // runs for, on the same timing as every other column that does.
        ["components/swarm/SwarmColumn.vue", "motion-column-in-right"],
    ];
    for (const [file, role] of COLUMNS) {
        it(`${file} is ${role}`, () => {
            expect(readFileSync(join(APP, ...file.split("/")), "utf8")).toContain(role);
        });
    }

    /* An arrival that MOVES sideways, specifically — that is the shape the
     * three copies had. */
    it("no column re-implements the slide in its own sheet", () => {
        const slide = /@keyframes\s+[\w-]*-arrive\b[^{]*\{[^@]*?translateX\(/;
        const offenders = vueFiles(join(APP, "components"))
            .filter((f) => slide.test(withoutComments(readFileSync(f, "utf8"))))
            .map((f) => f.slice(APP.length));
        expect(offenders).toEqual([]);
    });
});

/**
 * The swarm moves as the chat moves (2026-10-15, "A worker looks like the
 * agent"): its rows are the chat's step rows, spinning where a step
 * spins. The roles it had of its own — a tree that fanned out and flowed,
 * lanes with a running arrow, notes flying between branches, sections that
 * folded — went with what they moved, and no swarm surface brings motion of
 * its own back.
 */
describe("the swarm moves as the chat moves", () => {
    it("has no role of its own left in the sheet", () => {
        const css = readFileSync(join(APP, "motion.css"), "utf8");
        expect(css).not.toMatch(/motion-swarm/);
        expect(css).not.toMatch(/motion-fold/);
    });

    it("brings no keyframes and no timing into a swarm surface", () => {
        const offenders = vueFiles(join(APP, "components", "swarm"))
            .filter((f) => {
                const source = withoutComments(readFileSync(f, "utf8"));
                return /@keyframes|animation(-duration)?\s*:|motion-swarm|motion-fold/.test(source);
            })
            .map((f) => f.slice(APP.length));
        expect(offenders).toEqual([]);
    });
});
