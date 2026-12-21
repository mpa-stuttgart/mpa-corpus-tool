import { scoped } from "../lib/scope";
import { defineStore } from "pinia";
import { computed, ref } from "vue";

/** One `human.review` step with something waiting in it. */
export interface ReviewBacklog {
    pipeline_id: number;
    pipeline_name: string;
    /** WHICH version holds the queue. A queue belongs to the run that filled
     *  it — two versions of a pipeline have their own step keys and so their
     *  own queues — and without this the click would land on whichever run the
     *  runs page happens to open on, showing an empty queue under the right
     *  label. */
    run_id: number;
    node_id: string;
    label: string | null;
    pending: number;
}

/**
 * What the sidebar rail needs from the machine, polled cheaply from every page
 * (`GET /api/pipelines/runs/status`, run rows and one count per review step —
 * none of the counting pass the full runs payload does): `open` decides whether
 * the runs button shows at all, `computing` whether its dot pulses (the machine
 * is actually moving work — the pulse follows the canvas, not the bookkeeping),
 * `held` whether everything open is braked (paused/halted) rather than merely
 * waiting. A run that is open but still keeps the button — the way back to
 * "resume" must not disappear — without the pulse.
 *
 * `reviews` is the queue waiting for a PERSON, and it is not one of those three.
 * It shows the button on its own, because a review step is the one step no run
 * ever finishes — the worker never picks it up, so its backlog outlives the run
 * that made it, and gating it on an open run is how 220 waiting figures end up
 * with no affordance anywhere in the application. It does not pulse either:
 * pulsing says the machine is moving, and here it is precisely not.
 *
 * The rail owns the polling: start() on sign-in, stop() on sign-out. Any
 * failed poll (401 after sign-out, the API restarting) clears the bits —
 * better a button that is briefly gone than one that pulses on stale truth.
 */
export const useRunsStatusStore = defineStore("runsStatus", () => {
    const open = ref(false);
    const computing = ref(false);
    const held = ref(false);
    const reviews = ref<ReviewBacklog[]>([]);
    /** Which pipelines are actually moving work, not just whether any is. */
    const computingPipelines = ref<number[]>([]);
    let poller: ReturnType<typeof setInterval> | null = null;

    /** What one pipeline's dot should say: the machine moving beats a queue
     *  waiting, for the same reason the rail's dot does — a slice in flight is
     *  the thing that will change in a minute. Null when neither. */
    function pipelineState(id: number): "computing" | "review" | null {
        if (computingPipelines.value.includes(id)) return "computing";
        return reviews.value.some((r) => r.pipeline_id === id) ? "review" : null;
    }

    /** Items waiting for a person, over every review step of every pipeline. */
    const reviewsPending = computed(() =>
        reviews.value.reduce((sum, r) => sum + r.pending, 0));

    function clear(): void {
        open.value = false;
        computing.value = false;
        held.value = false;
        reviews.value = [];
        computingPipelines.value = [];
    }

    async function load(): Promise<void> {
        try {
            const res = await fetch(scoped("/api/pipelines/runs/status"), {
                credentials: "include",
            });
            if (!res.ok) {
                clear();
                return;
            }
            const body = await res.json();
            open.value = !!body.open;
            computing.value = !!body.computing;
            held.value = !!body.held;
            reviews.value = Array.isArray(body.reviews) ? body.reviews : [];
            computingPipelines.value = Array.isArray(body.computing_pipelines)
                ? body.computing_pipelines : [];
        } catch {
            clear();
        }
    }

    function onVisibility(): void {
        if (!document.hidden) void load();
    }

    /** Begin polling (call on sign-in; a second call is a no-op). */
    function start(): void {
        if (poller) return;
        void load();
        poller = setInterval(() => {
            if (!document.hidden) void load();
        }, 15000);
        document.addEventListener("visibilitychange", onVisibility);
    }

    /** Stop polling and clear the bits (sign-out, app teardown). */
    function stop(): void {
        if (poller) clearInterval(poller);
        poller = null;
        document.removeEventListener("visibilitychange", onVisibility);
        clear();
    }

    return { open, computing, held, reviews, reviewsPending,
             computingPipelines, pipelineState, load, start, stop };
});
