import { onBeforeUnmount, ref, watch, type Ref } from "vue";
import {
    commonPrefix,
    nextReveal,
    stableEnd,
    toWordBoundary,
} from "@/lib/streamReveal";

/** Shortest gap between two repaints of the revealed text, ms. A repaint
 *  re-parses the whole markdown; word steps at this rate read as a flow. */
export const REVEAL_FRAME_MS = 45;

function prefersReducedMotion(): boolean {
    return typeof window !== "undefined" &&
        !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

/**
 * The part of a streamed text that is on screen (see lib/streamReveal).
 *
 * `source` is the text as it has arrived, `live` whether it is still arriving.
 * A text that is already complete when it is first seen — a reopened
 * conversation, a finished turn scrolled back to — is shown whole at once;
 * only text that arrives while one watches is paced. The pace survives the
 * source being replaced (the final `result` restates the answer): it resumes
 * from what both versions share instead of starting over.
 */
export function useStreamReveal(
    source: () => string | undefined,
    live: () => boolean,
): { shown: Ref<string>; revealing: Ref<boolean> } {
    const shown = ref(live() ? "" : (source() ?? ""));
    const revealing = ref(false);
    let count = shown.value.length;
    let raf = 0;
    let last = 0;

    function stop() {
        if (raf) cancelAnimationFrame(raf);
        raf = 0;
        revealing.value = false;
    }

    function paint(text: string, end: number) {
        const next = text.slice(0, end);
        if (next !== shown.value) shown.value = next;
    }

    function tick(now: number) {
        raf = 0;
        const text = source() ?? "";
        const settled = !live();
        const dt = last ? now - last : REVEAL_FRAME_MS;
        if (dt < REVEAL_FRAME_MS) {
            raf = requestAnimationFrame(tick);
            return;
        }
        last = now;
        count = nextReveal(count, text.length, dt, settled);
        let end = toWordBoundary(text, count);
        // Also while draining a finished answer: its tail must not flash a
        // half-typed `[Quelle` either (and there every construct is closed).
        if (end < text.length) {
            const stable = stableEnd(text, end);
            // A finished answer with a mark that never closes (a stray `**`)
            // would hold forever — and keep its actions away. Once nothing
            // more can arrive, it is shown as it is.
            end = settled && stable <= shown.value.length ? text.length : stable;
        }
        // Held back behind an open mark: do not let the pace run ahead of the
        // screen, or the mark's closing would release a whole burst at once.
        // Moved on past a closed construct: the pace goes on from there.
        count = end;
        paint(text, end);
        if (end >= text.length) {
            // Caught up: rest until more arrives (the watcher restarts it).
            count = text.length;
            stop();
            return;
        }
        raf = requestAnimationFrame(tick);
    }

    function start() {
        if (raf) return;
        revealing.value = true;
        last = 0;
        raf = requestAnimationFrame(tick);
    }

    watch(
        [source, live],
        ([text]) => {
            const next = text ?? "";
            // Replaced or withdrawn (the final restatement, a discard, a
            // resume): keep what the two versions share.
            if (!next.startsWith(shown.value)) {
                const keep = commonPrefix(shown.value, next);
                count = Math.min(count, keep);
                paint(next, keep);
            }
            if (!next) {
                count = 0;
                stop();
                return;
            }
            if (prefersReducedMotion()) {
                count = next.length;
                paint(next, next.length);
                stop();
                return;
            }
            if (shown.value.length < next.length) start();
        },
        { flush: "sync" },
    );

    onBeforeUnmount(stop);
    return { shown, revealing };
}
