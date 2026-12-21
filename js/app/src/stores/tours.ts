import { defineStore } from "pinia";
import { computed, reactive, ref } from "vue";
import { useStorage, useWindowSize } from "@vueuse/core";
import {
    isRunning, refreshTour, runTour, stopTour, tourGeneration, waitForAnchor,
} from "@/lib/tour/driver";
import { TOURS_BY_ID, type TourId } from "@/lib/tour/tours";
import { STORAGE_KEYS } from "@/lib/storageKeys";

/**
 * What the guided tours remember, and when they are allowed to speak.
 *
 * Per BROWSER, in localStorage, like the theme and the data state — decided on
 * 2026-09-07 (docs/develop/guided-tours.md, section 7, point 3). An account-bound
 * memory would be an endpoint and a schema place for a problem nobody has
 * reported; the price is that a second machine shows the welcome tour again.
 *
 * Two entries, and the split matters: `mpa-tours` is what has been SEEN,
 * `mpa-tours-auto` is whether unprompted tours are wanted at all. Resetting
 * the first is "show me again"; turning the second off is "never on your own",
 * and the question mark still works. One entry could not say both.
 */

/** Below this the workbench is one column and a tour would be pointing at
 *  things that are not on the screen. It can still be asked for. */
const NARROW_VIEWPORT = 640;

/** How long after a keystroke the tours stay quiet. Someone mid-sentence is
 *  the one person who must not have the screen taken away from them. */
const TYPING_QUIET_MS = 2000;

export const useToursStore = defineStore("tours", () => {
    /** Tour id → the version of it that has been seen. */
    const seen = useStorage<Record<string, number>>(STORAGE_KEYS.tours, {});
    /** Whether a tour may start on its own. The question mark ignores this. */
    const autoStart = useStorage<boolean>(STORAGE_KEYS.toursAuto, true);

    const { width } = useWindowSize();

    /** Which surfaces are working right now (an answer streaming in). Set by
     *  the columns themselves; read here so that no tour ever starts over a
     *  running research. */
    const busy = reactive(new Set<string>());
    function setBusy(source: string, value: boolean) {
        const starting = value && !busy.size;
        if (value) busy.add(source);
        else busy.delete(source);
        // And none stays open over one either. Sending the question from the
        // lit composer of the agent tour replaced the composer under it: the
        // box was left in the top corner over a dimmed page, for the whole of
        // the research (seen live 2026-09-24). Starting the work is the
        // reader's own answer to the tour, so it counts as seen.
        if (starting && active.value) {
            const id = active.value;
            seen.value = { ...seen.value, [id]: TOURS_BY_ID[id].version };
            stopTour();
        }
    }

    /** The tour on screen, if any. */
    const active = ref<TourId | null>(null);

    let lastTyped = 0;
    if (typeof document !== "undefined") {
        // Capture phase: a field that stops the event still counts as typing.
        document.addEventListener(
            "keydown",
            (event) => {
                // The tour's own keys are not typing — otherwise stepping
                // through one with the arrows keeps resetting the quiet time.
                if (isRunning()) return;
                if (event.key.length === 1 || event.key === "Backspace") lastTyped = Date.now();
            },
            { capture: true },
        );
        // And a click ends the sentence. The rule protects somebody who is
        // mid-word, not somebody who has just reached for a control — without
        // this, typing a query and then pressing the switch beside it lands
        // inside the quiet time, and the tour that switch is supposed to open
        // is discarded and never asked for again.
        document.addEventListener("pointerdown", () => {
            if (!isRunning()) lastTyped = 0;
        }, { capture: true });
    }

    function hasSeen(id: TourId): boolean {
        return (seen.value[id] ?? 0) >= TOURS_BY_ID[id].version;
    }

    /**
     * Why an unprompted tour may not start right now, or `null` if it may.
     *
     * Reduced motion is deliberately NOT on this list: it means calmer
     * transitions, not less explanation.
     */
    function blockedBy(): string | null {
        if (active.value) return "running";
        if (width.value < NARROW_VIEWPORT) return "narrow";
        if (Date.now() - lastTyped < TYPING_QUIET_MS) return "typing";
        // A dialog is a question already being asked. The exception — a tour
        // ABOUT a dialog — arrives with the settings tour and will name it.
        if (document.querySelector('[role="dialog"][data-state="open"]')) return "dialog";
        // Any column producing an answer. Without exception: a tour that opens
        // over work in progress takes the screen from the work, whatever it is
        // explaining — tried on 2026-09-07 with a tour ABOUT the work, and
        // withdrawn the same day. What that tour said is said afterwards now.
        if (busy.size) return "busy";
        return null;
    }

    /**
     * A surface reporting that it is being used for the first time.
     *
     * Discarded, not queued, when something else is in the way — the trigger
     * fires again the next time the surface is used, and until it has actually
     * run the tour stays unseen. A queue would produce the one thing a tour
     * must never do: arrive after the moment it was about.
     */
    async function request(id: TourId) {
        if (!autoStart.value) return;
        if (hasSeen(id)) return;
        if (blockedBy()) return;

        // A tour that opens on a cold load waits for the surface it is about
        // (Tour.awaitAnchor). The wait happens BEFORE the tour is marked as
        // running, and the way is checked again afterwards: six seconds is
        // long enough for somebody to have started typing, and taking the
        // screen away from them then is the one thing this must not do.
        const wait = TOURS_BY_ID[id].awaitAnchor;
        if (wait) {
            const mine = tourGeneration();
            await waitForAnchor(wait);
            // Two ways this wait can have been overtaken. Six seconds is long
            // enough for somebody to have started typing, and taking the
            // screen away from them then is the one thing this must not do;
            // and it is long enough to have LEFT the surface, in which case the
            // anchor is gone, the wait runs to its deadline and the tour would
            // open on a page it has nothing to say about.
            if (tourGeneration() !== mine || blockedBy()) return;
        }

        void start(id);
    }

    /**
     * Run a tour because someone asked for it. Ignores the memory and the
     * auto-start switch; that is what the question mark is for.
     */
    async function start(id: TourId) {
        const tour = TOURS_BY_ID[id];
        active.value = id;
        try {
            const end = await runTour(tour);
            // ONLY the reader's own ending. Pressing Esc is a decision and
            // counts; a tour that had nothing on the page to show has not
            // happened; and a tour something took down mid-way has not been
            // seen either — see `TourEnd`. That last case is the one this used
            // to get wrong, and it got it wrong on exactly the pages where a
            // tour is most likely to be running: the two that write their own
            // state into the address a moment after they load.
            if (end === "shown") seen.value = { ...seen.value, [id]: tour.version };
        } finally {
            // Only if it is still THIS tour: starting one from the help menu
            // ends whatever was running, and the tour that was interrupted
            // must not clear the flag its successor has just set.
            if (active.value === id) active.value = null;
        }
    }

    function stop() {
        stopTour();
    }

    /** Re-measure the highlight where it is — for a surface that grows under a
     *  running tour, which is what the agent's own column does. */
    function refresh() {
        refreshTour();
    }

    /** Forget every tour, so they all introduce themselves again. */
    function resetAll() {
        seen.value = {};
    }

    const seenCount = computed(
        () => Object.keys(seen.value).filter((id) => id in TOURS_BY_ID).length,
    );

    return {
        seen,
        autoStart,
        active,
        seenCount,
        hasSeen,
        request,
        start,
        stop,
        refresh,
        resetAll,
        setBusy,
    };
});
