import { driver, type DriveStep, type Driver } from "driver.js";
import { i18n } from "@/i18n";
import { resolveAnchor, type TourAnchor } from "./anchors";
import { tourKey, type Tour } from "./tours";

/**
 * The one place that talks to driver.js.
 *
 * Everything the library needs to be told — its texts, its colours, how it
 * opens, what happens when a step has nothing to point at — is decided here,
 * so that the catalogue can stay a list of names and the rest of the
 * application never imports a tour library at all.
 *
 * How it looks lives in `tour.css`, next to the library's own sheet: a
 * stylesheet is the right tool for a stylesheet, and putting the colours in
 * `overlayColor` here would take them out of the theme.
 */

/** How long a tour waits for an anchor that is on its way (a column that is
 *  still opening, a list still loading). Long enough for a render, short
 *  enough that a missing anchor does not read as a hang. */
const WAIT_FOR_ANCHOR_MS = 400;

/** And how long a tour waits BEFORE it starts, for the one anchor it declares
 *  it cannot do without. Longer, because this one is a fetch and not a render:
 *  the holdings arrive over the network. Nothing is on screen while it waits,
 *  so the cost of being generous is nothing. */
const AWAIT_ANCHOR_MS = 6000;

/** How long the page has to stop changing before a tour is built over it.
 *  A quarter of a second is a beat: long enough that a list arriving in two
 *  renders counts as one arrival, short enough not to read as a delay. */
const SETTLED_MS = 250;

/** And the longest that quiet is waited for. Some surfaces never go quiet — a
 *  run view with a live slot strip, an answer streaming into a column — and a
 *  tour that waits for silence on one of those would never open at all. Three
 *  seconds because it is only ever spent on a page that is genuinely still
 *  filling in: a page that is done goes quiet a quarter of a second after it
 *  is done, whatever this says. */
const SETTLE_MAX_MS = 3000;

/**
 * Wait until the page stops adding things to itself.
 *
 * An anchor being PRESENT is not the same as the page being finished, and the
 * difference is where a tour gets hurt. `resolveAnchor` finds the pipeline
 * editor's palette the moment the view mounts; the graph it is about arrives
 * over the network afterwards, and lays out a canvas, a card for every step and
 * an inspector — under a tour that has already measured the page, counted its
 * steps and opened its first box against geometry that no longer exists.
 *
 * So the last thing before a tour is built is a quiet window. It is asked of
 * the DOM rather than of the views because the views are the wrong place to
 * ask: half of them belong to another package, every one of them would need to
 * report a state it does not otherwise have, and a tour would then be as
 * correct as the least careful of them. What a tour actually needs to know is
 * one fact about the whole screen — is anything still appearing on it — and
 * that fact is observable directly.
 *
 * Capped, and the cap is not a fallback but the normal case for a live page.
 * A tour opening over a surface that is still moving is the lesser fault; the
 * same judgement `placingNext` makes one layer down.
 */
export function settled(quiet = SETTLED_MS, cap = SETTLE_MAX_MS): Promise<void> {
    if (typeof MutationObserver === "undefined" || typeof document === "undefined") {
        return Promise.resolve();
    }
    return new Promise((resolve) => {
        let idle = 0;
        let deadline = 0;
        const done = () => {
            clearTimeout(idle);
            clearTimeout(deadline);
            watch.disconnect();
            resolve();
        };
        // Only things appearing and disappearing. An attribute changing is a
        // page reacting to a pointer, which is not the page still loading —
        // and counting those would keep the quiet from ever arriving.
        const watch = new MutationObserver(() => {
            clearTimeout(idle);
            idle = window.setTimeout(done, quiet);
        });
        watch.observe(document.body, { childList: true, subtree: true });
        idle = window.setTimeout(done, quiet);
        deadline = window.setTimeout(done, cap);
    });
}

/** Poll for an anchor until it is there or the time is up. Resolves either
 *  way — a corpus with nothing in it is not an error, and the tour then runs
 *  without the step, which is the ordinary rule. */
export function waitForAnchor(anchor: TourAnchor): Promise<void> {
    if (resolveAnchor(anchor)) return Promise.resolve();
    return new Promise((resolve) => {
        const deadline = Date.now() + AWAIT_ANCHOR_MS;
        const timer = setInterval(() => {
            if (!resolveAnchor(anchor) && Date.now() < deadline) return;
            clearInterval(timer);
            resolve();
        }, 100);
    });
}

/** The running tour, or nothing. A module singleton because there IS only one
 *  screen: two tours at once would fight over the same overlay, and the second
 *  one would win by accident. */
let running: Driver | null = null;

/**
 * How a tour ended — and the whole reason the answer is not a boolean.
 *
 * A tour is destroyed for three quite different reasons, and only one of them
 * is the reader being done with it:
 *
 * - `shown` — the reader ended it. Pressed Done, pressed the close button,
 *   pressed Esc, clicked the dim, or stepped past the last step. Every one of
 *   those is a decision, and a decision is what the memory is for.
 * - `interrupted` — something that is not the reader took it down. A
 *   navigation, another tour starting, a surface being closed under it.
 * - `empty` — it never opened, because nothing it names was on the page.
 *
 * The two that are not `shown` used to be indistinguishable from it: the
 * promise resolved in `onDestroyed`, which fires for all of them alike, so a
 * tour that was cancelled after two of its six steps was written down as seen
 * and never offered again. It happened on every page that writes its own
 * state into the address — the pipeline editor puts the graph it opened into
 * the path, the run view puts the run and the step there — so the tour those
 * two pages start was destroyed a moment later by its own page finishing
 * loading, and marked as read.
 *
 * driver.js can tell the first case apart and only the first case:
 * `onDestroyStarted` is called for a destroy the READER asked for, and not for
 * `destroy()` called from code. So that hook is where `shown` is decided, and
 * everything else falls through to `interrupted`.
 */
export type TourEnd = "shown" | "interrupted" | "empty";

/**
 * Which run of a tour is the current one.
 *
 * A tour does not start the moment it is asked for: it may have to wait for
 * the surface it is about to arrive (`Tour.awaitAnchor`, up to six seconds of
 * fetch). Nothing is on screen during that wait, so `stopTour` has nothing to
 * destroy — and without this counter a tour stopped while it was getting ready
 * would go on to open, on the page the reader had already left for.
 *
 * Bumped by `stopTour` and read after every await: a run whose number has
 * moved on is a run somebody has already called off.
 */
let generation = 0;

/** Re-measure the highlight where it is, and put the box back beside it. For
 *  a surface that keeps growing under the tour — a chat with an answer
 *  streaming into it — the box would otherwise stay where the thing used to
 *  be. */
export function refreshTour(): void {
    reposition();
}

/** The nearest ancestor that scrolls, or nothing. */
function scrollParent(el: HTMLElement): HTMLElement | null {
    for (let node = el.parentElement; node; node = node.parentElement) {
        const style = getComputedStyle(node);
        const scrolls = [style.overflowY, style.overflow].some(
            (value) => value === "auto" || value === "scroll",
        );
        if (scrolls && node.scrollHeight > node.clientHeight) return node;
    }
    return null;
}

/** How much of the box is left above a tall anchor after it has been put at
 *  the top: enough to read as a margin, not enough to waste the box. */
const TALL_ANCHOR_MARGIN_PX = 12;

/**
 * Put the TOP of a tall anchor on screen.
 *
 * driver.js decides between centring a step and aligning its top by measuring
 * it against `window.innerHeight` — but a workbench column's chat is a short
 * box in a tall window, so a step tree that overflows THAT box is still judged
 * short and centred inside it. What you then see is the middle of the thing
 * being explained, with its beginning above the edge.
 *
 * This is a scroll like any other, so it happens while the box is still being
 * placed and never after it has been shown.
 */
function alignTallAnchor(element?: Element): void {
    if (!(element instanceof HTMLElement)) return;
    const box = scrollParent(element);
    if (!box || element.offsetHeight <= box.clientHeight) return;
    const offset = element.getBoundingClientRect().top - box.getBoundingClientRect().top;
    box.scrollTop += offset - TALL_ANCHOR_MARGIN_PX;
}

/** driver.js's own `stagePadding`, left at its default: the lit rectangle is
 *  this much larger than the element on every side, so a box that clears the
 *  element by less than this is still standing on the light. */
const STAGE_PADDING_PX = 10;
/** And what reads as a gap on top of it. */
const CLEARANCE_PX = 8;
/** How near the edge of the window the box may come. */
const EDGE_PX = 12;
/** driver.js's own `popoverOffset`, also left at its default: the gap it keeps
 *  between the lit rectangle and the box. */
const POPOVER_OFFSET_PX = 10;
/** What a step's box is worth in height when there is none to measure — a
 *  title, a few lines and the footer. */
const NOMINAL_BOX_PX = 210;
/** And how short the box may be made before moving it stops being a kindness:
 *  a title, a line of text and the button that carries the tour on. */
const MIN_BOX_PX = 140;

/** The name driver.js gives the empty element it highlights for a step that
 *  points at nothing. Such a step is centred on the screen ON PURPOSE. */
const DUMMY_ELEMENT_ID = "driver-dummy-element";

/**
 * Where a box goes that has to get out of the way: the roomier of the two
 * bands — over the stage, under it — hugging the stage, and never taller than
 * the band it is in.
 *
 * Pure and exported for the sake of the test: the arithmetic is the whole of
 * the decision, and this project has no DOM to run the rest in.
 */
export function clearBand(
    stage: { top: number; bottom: number },
    boxHeight: number,
    viewport: number,
): { top: number; height: number } {
    const gap = STAGE_PADDING_PX + CLEARANCE_PX;
    const over = stage.top - gap - EDGE_PX;
    const under = viewport - stage.bottom - gap - EDGE_PX;
    const above = over >= under;
    const height = Math.max(Math.min(boxHeight, above ? over : under), 0);
    return { top: above ? stage.top - gap - height : stage.bottom + gap, height };
}

/**
 * Keep the box off the thing it explains.
 *
 * driver.js looks for a side with room for the WHOLE popover — left, right,
 * top, bottom, in that order — and when none of the four has it, it gives up
 * and pins the box to the bottom edge of the window. On this application the
 * bottom edge of the window is the composer, so a step about its controls
 * opened on top of those controls.
 *
 * The fallback is not wrong in general; it just does not know what it is
 * covering. So when driver says it gave up — hiding the arrow is the only sign
 * it leaves — the box is moved into the band that has more room, and the text
 * inside it is capped if the band is shorter than the box. A step whose text
 * has to be scrolled is a poor step; a step that covers its own subject is not
 * a step at all.
 */
function keepClearOfStage(): void {
    const box = document.querySelector<HTMLElement>(".driver-popover");
    if (!box) return;
    const text = box.querySelector<HTMLElement>(".driver-popover-description");
    // A cap belongs to the step that needed it and to no other.
    text?.style.removeProperty("max-height");

    const element = running?.getActiveElement();
    if (!(element instanceof HTMLElement) || element.id === DUMMY_ELEMENT_ID) return;
    const arrow = box.querySelector(".driver-popover-arrow");
    if (!arrow?.classList.contains("driver-popover-arrow-none")) return;

    const stage = element.getBoundingClientRect();
    const rect = box.getBoundingClientRect();
    // Only when it is genuinely in the way. Driver's fallback often lands
    // somewhere harmless, and a box that moves for no reason is a box that
    // moves while it is being read.
    const clear = rect.bottom <= stage.top || rect.top >= stage.bottom
        || rect.right <= stage.left || rect.left >= stage.right;
    if (clear) return;
    const band = clearBand(stage, rect.height, window.innerHeight);
    // A stage taller than the window leaves no band worth moving into, and an
    // unreadable box is worse than a covered one. Driver's answer stands.
    if (band.height < MIN_BOX_PX) return;
    box.style.top = `${band.top}px`;
    box.style.bottom = "auto";
    // The head and the foot stay whatever happens — the step's own title, and
    // the button that carries the tour on. So the text is what gives way.
    if (text && band.height < rect.height) {
        const shortfall = rect.height - band.height;
        const room = text.getBoundingClientRect().height - shortfall;
        text.style.maxHeight = `${Math.max(room, 0)}px`;
    }
}

/**
 * Which side of the anchor the box opens on.
 *
 * driver.js asks for `bottom`, and when the box does not fit there it tries
 * left, right, top, bottom in that order — a sensible order for a page, and
 * the wrong one here. This application is built of vertical strips: to the
 * left and to the right of a workbench column stands ANOTHER column, and a box
 * that opens over it explains one surface while covering a second. The room
 * that belongs to a column is above its controls and below them, so the choice
 * is made between those two, and the taller free band wins.
 *
 * Asked at the moment the step begins, because that is the last moment before
 * driver.js builds the box — a side decided any later is a box that moves
 * while it is being read. Pure and exported for the sake of the test, like
 * `clearBand`: the arithmetic is the whole of the decision.
 */
export function sideFor(
    stage: { top: number; bottom: number },
    boxHeight: number,
    viewport: number,
): "top" | "bottom" {
    const needed = boxHeight + STAGE_PADDING_PX + POPOVER_OFFSET_PX;
    const over = stage.top;
    const under = viewport - stage.bottom;
    // Above whenever there is room for it. A composer sits at the foot of its
    // column and a control is explained from above it, which is also where the
    // box covers the least: under a control is the surface the control acts on.
    if (over >= needed) return "top";
    return under >= over ? "bottom" : "top";
}

function verticalSide(element: Element): "top" | "bottom" {
    // The box for THIS step does not exist yet. The one still standing from the
    // step before is the best measure there is — driver.js hides it a moment
    // after this hook — and the first step of a tour makes do with the guess.
    // It is only the opening guess: the same question is put again below, to a
    // box that exists and an anchor that has stopped moving.
    const standing = document.querySelector<HTMLElement>(".driver-popover");
    const height = standing?.getBoundingClientRect().height || NOMINAL_BOX_PX;
    return sideFor(element.getBoundingClientRect(), height, window.innerHeight);
}

/* ---------------------------------------------------------------------------
 * Placing a step, and showing it only once it is placed.
 *
 * A step arrives in pieces. driver.js slides the stage over from the previous
 * one (400 ms), asks the browser to scroll the anchor into view while it does —
 * smoothly, so that scroll is still running afterwards — and builds the box
 * halfway through, out of the geometry of that one moment. Anything that moves
 * after that, the box has to be moved after: which is a box that opens in one
 * place and arrives in another, half a second later, in front of a reader who
 * has already begun reading it (reported 2026-09-07).
 *
 * So nothing is shown until nothing is moving. From the start of a step its box
 * carries `tour-placing` — built, measured, moved, invisible — and it opens
 * once, where it is going to stay. The gate counts frames rather than waiting
 * out a duration, because there is no duration to wait for: a smooth scroll is
 * as long as the distance it covers, and an anchor that is already on screen is
 * not scrolled at all.
 */

/** Frames the anchor must hold still. Two would say "the scroll has stopped";
 *  the third is against a scroll that has not started yet. */
const STILL_FRAMES = 3;
/** And the shortest a step may take to open. A smooth scroll begins a frame or
 *  two after it is asked for, so stillness before this has not been shown
 *  anything to be still about. It runs under the stage animation and therefore
 *  costs no time of its own. */
const PLACING_MIN_MS = 150;
/** The longest it may be held back. Something that never comes to rest — an
 *  answer still streaming into the column the step points at — gets its box
 *  anyway: a box that follows a moving thing is the lesser of the two faults. */
const PLACING_MAX_MS = 900;

/**
 * What the gate does this frame.
 *
 * Pure and exported for the sake of the test, like `clearBand` and `sideFor`:
 * the rule is the whole of the decision, and what surrounds it is four lines of
 * DOM this project has no browser to run.
 */
export function placingNext(state: {
    still: number;
    waited: number;
    aligned: boolean;
}): "wait" | "align" | "show" {
    if (state.waited >= PLACING_MAX_MS) return "show";
    if (state.still < STILL_FRAMES || state.waited < PLACING_MIN_MS) return "wait";
    // Aligning a tall anchor is a scroll of its own, so it happens here — while
    // the box is still hidden — and the gate then waits for it to settle like
    // it waits for every other movement.
    return state.aligned ? "show" : "align";
}

const PLACING_CLASS = "tour-placing";

/** True from the start of a step until its box has been shown. While it is
 *  true nothing else may re-measure: driver.js does not adopt the new element
 *  as its own until the stage has finished sliding over, so a `refresh()`
 *  before that puts the box back beside the PREVIOUS step's anchor. */
let placing = false;
let placingFrame = 0;

function stopPlacing(): void {
    if (placingFrame) cancelAnimationFrame(placingFrame);
    placingFrame = 0;
    stopFollowing();
}

/** Where the anchor is, as one string, so that two frames can be compared. */
function placeOf(element: Element): string {
    const rect = element.getBoundingClientRect();
    return `${rect.top}|${rect.left}|${rect.width}|${rect.height}`;
}

/**
 * The side, asked a second time — now that the anchor has stopped moving and
 * the box can be measured instead of guessed at.
 *
 * At the start of the step both were estimates: the anchor was about to be
 * scrolled somewhere else, and the box being measured belonged to the step
 * before. Changing the answer now costs nothing, because nothing has been seen
 * yet, and driver.js reads `side` off the step every time it re-places.
 */
function decideSide(): void {
    const step = running?.getActiveStep();
    const element = running?.getActiveElement();
    const box = document.querySelector<HTMLElement>(".driver-popover");
    if (!step?.popover || !box) return;
    // A step that points at nothing is centred on the screen on purpose.
    if (!(element instanceof HTMLElement) || element.id === DUMMY_ELEMENT_ID) return;
    step.popover.side = sideFor(
        element.getBoundingClientRect(),
        box.getBoundingClientRect().height,
        window.innerHeight,
    );
}

/** Put the box where it belongs, then let it open. */
function showBox(): void {
    placing = false;
    decideSide();
    // driver.js re-measures in a frame of its own, so the correction waits one
    // frame for it — and the box opens after both have had their say.
    running?.refresh();
    requestAnimationFrame(() => {
        // A reader who pressed Next while this one was still being placed has
        // started a step that will show its own box. This one is gone.
        if (placing || !running) return;
        keepClearOfStage();
        document.querySelector(".driver-popover")?.classList.remove(PLACING_CLASS);
        followAnchor();
    });
}

/**
 * Keep the lit rectangle on the anchor for as long as the step is open.
 *
 * `resize` and `scroll` are not the only things that move an anchor: a banner
 * that appears above it, a list of examples that arrives, a composer that grows
 * by a line all shift the page without either event — and the stage stayed
 * where the anchor had been, cutting through the composer on the opening step
 * of the agent tour (seen live 2026-09-24). One rectangle read per frame, and
 * only while a tour runs.
 */
let followFrame = 0;

function stopFollowing(): void {
    if (followFrame) cancelAnimationFrame(followFrame);
    followFrame = 0;
}

function followAnchor(): void {
    stopFollowing();
    const element = running?.getActiveElement();
    if (!(element instanceof HTMLElement) || element.id === DUMMY_ELEMENT_ID) return;
    let place = placeOf(element);
    const frame = () => {
        followFrame = 0;
        if (!running || placing) return;
        // The anchor itself replaced (a composer swapped for another): driver.js
        // holds the old element and would keep its box in the corner over a
        // dimmed page. Nothing left to point at is the end of the tour.
        if (!element.isConnected) {
            stopTour();
            return;
        }
        const now = placeOf(element);
        if (now !== place) {
            place = now;
            reposition();
        }
        followFrame = requestAnimationFrame(frame);
    };
    followFrame = requestAnimationFrame(frame);
}

/**
 * Watch the anchor until it holds still, then show the box.
 *
 * Started when the stage has arrived and not before: until then driver.js is
 * still measuring against the step before, and asking it to re-place the box
 * would move it to the wrong anchor entirely.
 */
function placeWhenStill(element?: Element): void {
    stopPlacing();
    if (!(element instanceof HTMLElement)) {
        showBox();
        return;
    }
    const started = Date.now();
    let place = "";
    let still = 0;
    let aligned = false;
    const frame = () => {
        placingFrame = 0;
        if (!running) return;
        const now = placeOf(element);
        still = now === place ? still + 1 : 0;
        place = now;
        const next = placingNext({ still, waited: Date.now() - started, aligned });
        if (next === "show") {
            showBox();
            return;
        }
        if (next === "align") {
            aligned = true;
            still = 0;
            alignTallAnchor(element);
        }
        placingFrame = requestAnimationFrame(frame);
    };
    placingFrame = requestAnimationFrame(frame);
}

/** One correction per frame, in the frame the box first appears: driver.js
 *  positions it the moment `onPopoverRender` returns. */
let queuedCorrection = false;

function correctSoon(): void {
    if (queuedCorrection || !running) return;
    queuedCorrection = true;
    requestAnimationFrame(() => {
        queuedCorrection = false;
        if (running) keepClearOfStage();
    });
}

/**
 * Re-measure everything: the stage, the box, and then the correction.
 *
 * driver.js listens for `scroll` on the WINDOW and in the bubble phase, so a
 * scroll inside a box never reaches it, and every step that points into a
 * column was one scroll away from a highlight drawn around empty desk. Its own
 * re-measure runs in a frame of its own, which is why the correction is queued
 * behind it rather than beside it.
 */
let queuedReposition = false;

function reposition(): void {
    // Not while a step is arriving: the gate owns the geometry until the box is
    // shown, and driver.js would re-place against the previous anchor anyway.
    if (queuedReposition || !running || placing) return;
    queuedReposition = true;
    requestAnimationFrame(() => {
        queuedReposition = false;
        running?.refresh();
        correctSoon();
    });
}

/** Listen for the whole life of the tour. Capture, because `scroll` does not
 *  bubble: that is what makes an inner column's scroll arrive here at all. */
function watchViewport(): () => void {
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, { capture: true, passive: true });
    return () => {
        window.removeEventListener("resize", reposition);
        window.removeEventListener("scroll", reposition, { capture: true });
    };
}

let stopWatching: (() => void) | null = null;

export function isRunning(): boolean {
    return running !== null;
}

/**
 * End the running tour, if any, without counting it as finished.
 *
 * `destroy()` and not a click on the close button: driver.js runs the reader's
 * gestures through `onDestroyStarted` and a programmatic `destroy()` past it,
 * which is exactly the distinction `TourEnd` is built on. The counter is
 * bumped for the tour that is not running YET — see `generation`.
 */
export function stopTour(): void {
    generation += 1;
    running?.destroy();
}

/** The number `stopTour` bumps. Anyone who WAITS before starting a tour reads
 *  it first and gives up if it has moved — `runTour` does it for its own two
 *  waits, and the store does it for the one it does before calling in. */
export function tourGeneration(): number {
    return generation;
}

/**
 * Turn a tour into the steps driver.js drives.
 *
 * Resolution happens HERE, once, before anything is shown — not step by step
 * while the tour runs. That is what keeps "3 of 8" honest: a step whose anchor
 * is not on the page is gone before the numbering is computed, rather than
 * skipped later leaving a hole in the count.
 */
function buildSteps(tour: Tour): DriveStep[] {
    const t = i18n.global.t;
    const steps: DriveStep[] = [];

    for (const step of tour.steps) {
        const present = step.anchor ? resolveAnchor(step.anchor) : null;
        // A step with no anchor at all is centred on purpose. A step whose
        // anchor is missing is either dropped (the rule) or centred (the
        // handful that carry the tour's substance) — see TourStep.whenMissing.
        if (step.anchor && !present && (step.whenMissing ?? "drop") === "drop") continue;

        steps.push({
            element: present ?? undefined,
            // A late-vanishing anchor (a column closed behind the overlay)
            // must not strand the tour on an empty highlight.
            skipMissingElement: true,
            waitForElement: WAIT_FOR_ANCHOR_MS,
            popover: {
                title: t(tourKey(tour, `step.${step.key}.title`)),
                description: t(tourKey(tour, `step.${step.key}.body`)),
            },
        });
    }

    return steps;
}

/**
 * Run a tour. Resolves when it is over, saying HOW it ended — see `TourEnd`.
 *
 * Only `shown` means the reader was the one who ended it, and only `shown` may
 * be written into the memory. A tour that never appeared has not been seen;
 * neither has one that something took down while it was standing.
 */
export async function runTour(tour: Tour): Promise<TourEnd> {
    stopTour();
    const mine = generation;

    // Prepare, then wait, then resolve — in that order, and all of it before a
    // single step is built. A tour that prepared itself step by step would have
    // to resolve step by step too, and then "3 of 6" stops being true.
    tour.before?.();
    if (tour.awaitAnchor) await waitForAnchor(tour.awaitAnchor);
    // And then, for every tour and not only the ones that declare an anchor to
    // wait for: nothing is built until the page has stopped building itself.
    await settled();
    // Both waits are long enough to have left the page this is about. A tour
    // called off while it was waiting stays called off.
    if (generation !== mine) return "interrupted";

    const steps = buildSteps(tour);
    if (steps.length === 0) return "empty";

    const t = i18n.global.t;
    // Where the keyboard was before the overlay took it. A tour is an
    // interruption; an interruption puts things back.
    const focusReturn = document.activeElement as HTMLElement | null;

    // Set by `onDestroyStarted`, which driver.js calls for a destroy the
    // READER asked for and never for `destroy()` called from code.
    let byTheReader = false;

    return new Promise<TourEnd>((resolve) => {
        const instance = driver({
            steps,
            showProgress: steps.length > 1,
            // Two templating languages meet in this one string, and the
            // inner one has to survive the outer one. The catalogue writes
            // "{current} von {total}" so a translator can move the words;
            // vue-i18n fills those in HERE with driver.js's own placeholders,
            // which driver then replaces with the numbers. Passing the key
            // without the two values leaves vue-i18n interpolating them with
            // nothing, and the footer reads " von " — a lone preposition in
            // the corner that says nothing and does nothing.
            progressText: t("tours.progress", {
                current: "{{current}}",
                total: "{{total}}",
            }),
            nextBtnText: t("tours.next"),
            prevBtnText: t("tours.previous"),
            doneBtnText: t("tours.done"),
            // Esc and the arrow keys, and a click on the dim closes it: a tour
            // must always be one gesture away from being over.
            allowClose: true,
            allowKeyboardControl: true,
            overlayClickBehavior: "close",
            // Done, the close button, Esc, a click on the dim, and stepping
            // past the last step: every ending that is the reader's own comes
            // through here and nothing else does. Taking the destroy over is
            // the price of the hook — driver.js hands the decision to whoever
            // declares it — and it is the one line that tells a tour that was
            // read from a tour that was interrupted.
            onDestroyStarted: () => {
                byTheReader = true;
                instance.destroy();
            },
            // The highlighted control stays live. A tour that explains the
            // search field while forbidding a click into it is a screenshot.
            disableActiveInteraction: false,
            smoothScroll: true,
            popoverClass: "tour-popover",
            onHighlightStarted: (element, step) => {
                // A step begins. Nothing of it is shown until everything it
                // stands on has come to rest.
                placing = true;
                stopPlacing();
                // The side is written into the step before the box is built:
                // driver.js reads it when it creates the popover, and anything
                // decided later is a correction to something already standing.
                if (element && step.popover) step.popover.side = verticalSide(element);
            },
            // The stage has arrived, so driver.js now measures against this
            // step's anchor and the gate can begin.
            onHighlighted: (element) => placeWhenStill(element),
            onPopoverRender: (popover) => {
                // The step is announced without moving the focus: a reader
                // stepping through with the arrow keys keeps its place, and
                // the text arrives anyway.
                popover.wrapper.setAttribute("aria-live", "polite");
                popover.wrapper.setAttribute("role", "group");
                popover.wrapper.setAttribute("aria-label", t(tourKey(tour, "title")));
                popover.closeButton.setAttribute("aria-label", t("actions.close"));
                // The box is positioned the moment this hook returns — and it
                // is positioned again, more than once, before anything it is
                // measured against stops moving. So it is built hidden.
                if (placing) popover.wrapper.classList.add(PLACING_CLASS);
            },
            onDestroyed: () => {
                stopPlacing();
                placing = false;
                stopWatching?.();
                stopWatching = null;
                running = null;
                // The element may be gone by now (a column closed under the
                // tour), and focusing a detached node throws nothing but does
                // nothing either — hence the guard rather than a try.
                if (focusReturn?.isConnected) focusReturn.focus();
                resolve(byTheReader ? "shown" : "interrupted");
            },
        });

        running = instance;
        stopWatching = watchViewport();
        instance.drive();
    });
}
