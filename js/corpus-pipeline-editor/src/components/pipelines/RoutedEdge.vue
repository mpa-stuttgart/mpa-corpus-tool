<script setup lang="ts">
import { computed, ref } from "vue";
import type { CSSProperties } from "vue";
import { useVueFlow } from "@vue-flow/core";
import { useI18n } from "vue-i18n";
import { usePreferredReducedMotion } from "@vueuse/core";
import {
    draggableSegments,
    fractionBefore,
    moveSegment,
    orthogonalPoints,
    pointAlong,
    roundedPath,
} from "./edgepath";
import type { EdgeFlow } from "../../lib/runs";
import type { Waypoint } from "../../stores/pipelines";

/**
 * A connection that can be routed by hand.
 *
 * The automatic layout decides where a line runs, and no layout gets every
 * line right — so every segment of every connection carries a grip. Hovering
 * the line shows them; dragging one moves that segment sideways, and only
 * sideways, so the route stays orthogonal however it is pushed around. Nothing
 * has to be double-clicked, added or armed first: the line is grabbable where
 * it is.
 *
 * The two segments that touch a port carry one as well. That end is anchored,
 * so the drag BENDS the line there instead of moving it: out of the port, one
 * stub, and on where the pointer put it — which is how a bend gets introduced
 * beside a card, the place a line most often has to be taken out of the way.
 *
 * What takes the pointer is bigger than what is drawn, and it keeps its size on
 * SCREEN: at the zoom that fits a long pipeline a 2 px line and a 6 px bar are
 * under a pixel each, and a route that can only be edited zoomed in is one
 * nobody edits.
 *
 * Double-clicking the line puts it back on the automatic route.
 *
 * The bends are LAYOUT, like a node position — saved with the graph, never
 * part of a step fingerprint. Rerouting a connection recomputes nothing.
 *
 * It carries no LABEL (2026-09-04). An edge used to print the name of the
 * outcome it leaves by, which is the word already on the card, at the anchor
 * the line starts from. Said twice it bought nothing, and it cost the drawing:
 * a word on an edge is sized in canvas units, so it grows as the graph is
 * zoomed out, and on a nineteen-step pipeline the labels ended up bigger than
 * the cards and lay across their neighbours.
 *
 * The runs page hands the same connection a `flow`, and then dots travel it:
 * that is the operation view's whole point — a graph at work has to look like
 * one. The editor passes none and stays a still drawing.
 */
/**
 * VueFlow hands an edge component two dozen attributes it does not declare —
 * `sourceNode`, `interactionWidth`, the label styling, the marker positions.
 * This template has several roots (the line, its wide invisible twin, the
 * grips, the dots), so Vue cannot fall them through to one element and warns
 * about every single edge on every render. None of them belongs on a `path`
 * anyway: what this draws, it draws from its own props.
 */
defineOptions({ inheritAttrs: false });

const props = defineProps<{
    id: string;
    sourceX: number;
    sourceY: number;
    targetX: number;
    targetY: number;
    markerEnd?: string;
    style?: CSSProperties;
    selected?: boolean;
    data: {
        waypoints: Waypoint[];
        locked: boolean;
        setWaypoints: (id: string, points: Waypoint[]) => void;
        /** Only the runs page sets this — see the flow dots below. */
        flow?: EdgeFlow | null;
    };
}>();

const { vueFlowRef, viewport } = useVueFlow();
const { t } = useI18n();

// Motion that carries information still has to be opt-out: with reduced motion
// the line simply stands still, and the same throughput is on the node card as
// a number.
const reducedMotion = usePreferredReducedMotion();
const flow = computed(() =>
    reducedMotion.value === "reduce" ? null : (props.data.flow ?? null),
);

const hovered = ref(false);
const dragging = ref<number | null>(null);
const grips = computed(
    () => !props.data.locked && (hovered.value || props.selected || dragging.value !== null),
);

/** Corner rounding, clamped per corner to half the shorter adjacent segment. */
const RADIUS = 10;

const waypoints = computed<Waypoint[]>(() => props.data.waypoints ?? []);

const points = computed<Waypoint[]>(() =>
    orthogonalPoints(
        { x: props.sourceX, y: props.sourceY },
        { x: props.targetX, y: props.targetY },
        waypoints.value,
    ),
);

/** Pointer targets, in canvas units, sized so they stay constant on screen.
 *  Never smaller than what they are at zoom 1: a target that SHRINKS as one
 *  zooms in would be the same complaint from the other end. */
const HIT = 24;
const hit = computed(() => Math.max(HIT, HIT / viewport.value.zoom));

/** The area that takes a grip's drag: across the segment the full target, along
 *  it never more than the segment itself, so the grip of the next segment
 *  keeps its own end of the corner. */
function hitBox(s: { a: Waypoint; b: Waypoint; mid: Waypoint; horizontal: boolean }) {
    const length = Math.abs(s.b.x - s.a.x) + Math.abs(s.b.y - s.a.y);
    const along = Math.min(hit.value * 2, length);
    const [w, h] = s.horizontal ? [along, hit.value] : [hit.value, along];
    return { x: s.mid.x - w / 2, y: s.mid.y - h / 2, width: w, height: h };
}

const path = computed(() => roundedPath(points.value, RADIUS));
const segments = computed(() => draggableSegments(points.value));

/* --- the pile in front of a step ---------------------------------------------
 *
 * Work that cannot get into the step at the end of this line does not vanish —
 * it waits there. So it is DRAWN there: a short queue of dots just before the
 * node, and the packet behind it runs up and holds instead of crossing.
 *
 * This is information, not decoration, so it survives reduced motion: the pile
 * is static (its breathing is a CSS animation the media query switches off),
 * and it is read from the raw data rather than from the motion-gated `flow`.
 */
const jam = computed(() => {
    const f = props.data.flow;
    return f && f.stuck > 0 ? f : null;
});

/** Where the queue stands: fixed CANVAS distances from the step, so it looks
 *  the same on a short hop and on a line that crosses the whole drawing. */
const QUEUE_GAP = 15;
const QUEUE_FIRST = 16;

const queue = computed(() => {
    const f = jam.value;
    if (!f) return [];
    return Array.from({ length: f.stuck }, (_, i) =>
        pointAlong(points.value, fractionBefore(points.value, QUEUE_FIRST + i * QUEUE_GAP)));
});

/** Where a packet that cannot get through comes to a stand — right behind the
 *  queue, as a fraction of the route (what animateMotion counts in). */
const stopAt = computed(() =>
    fractionBefore(points.value, QUEUE_FIRST + (jam.value?.stuck ?? 0) * QUEUE_GAP + 10),
);

/* --- editing --------------------------------------------------------------- */

/** Pointer position in canvas coordinates. Computed from the container and the
 *  viewport transform rather than through a helper, so it stays right whatever
 *  the pane is scrolled or zoomed to. */
function toFlow(event: PointerEvent | MouseEvent): Waypoint {
    const rect = vueFlowRef.value?.getBoundingClientRect();
    const { x, y, zoom } = viewport.value;
    return {
        x: (event.clientX - (rect?.left ?? 0) - x) / zoom,
        y: (event.clientY - (rect?.top ?? 0) - y) / zoom,
    };
}

function startDrag(index: number, horizontal: boolean, event: PointerEvent): void {
    if (props.data.locked) return;
    event.stopPropagation();
    dragging.value = index;
    (event.target as Element).setPointerCapture?.(event.pointerId);

    // Both the starting route and the grab point are captured once: every move
    // is measured against them, so the segment cannot drift away under the
    // pointer as the route is simplified around it.
    const from = points.value;
    const start = toFlow(event);

    const move = (e: PointerEvent) => {
        const now = toFlow(e);
        const delta = horizontal ? now.y - start.y : now.x - start.x;
        props.data.setWaypoints(props.id, moveSegment(from, index, delta));
    };
    const up = (e: PointerEvent) => {
        dragging.value = null;
        (event.target as Element).releasePointerCapture?.(e.pointerId);
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
}

/** Back to the automatic route. */
function reset(event: MouseEvent): void {
    if (props.data.locked || !waypoints.value.length) return;
    event.stopPropagation();
    props.data.setWaypoints(props.id, []);
}
</script>

<template>
    <path
        :id="id"
        class="vue-flow__edge-path"
        :d="path"
        :style="style"
        :marker-end="markerEnd"
    />
    <!-- Wide, invisible twin: a 2 px line is nearly impossible to hit, and the
         hover that reveals the grips hangs off this one. -->
    <path
        class="vue-flow__edge-interaction"
        :d="path"
        fill="none"
        stroke="transparent"
        :stroke-width="hit"
        @mouseenter="hovered = true"
        @mouseleave="hovered = false"
        @dblclick="reset"
    />

    <!-- A slice on its way: the dots cross as a PACKET, not as a stream, and
         the pause behind it is the rest of the cycle. The key carries the
         route, so a dot never keeps running the line the graph had before it
         was laid out again. -->
    <template v-if="flow && flow.dots">
        <circle
            v-for="i in flow.dots"
            :key="`${path}|${flow.dur}|${flow.gap}|${flow.blocked}|${i}`"
            class="pipeline-flow-dot"
            :class="{ 'is-hot': flow.hot, 'is-held': flow.blocked }"
            r="3.5"
        >
            <!-- The offset is NEGATIVE: the packet is on the line from the
                 first frame. A positive begin would park the dots on the
                 canvas origin until their turn came.

                 In front of a blocked step the same animation stops early and
                 HOLDS: keyPoints walks the route only as far as the queue and
                 stays there for the rest of the cycle. That is the difference
                 between "slow" and "not getting in", and it has to be visible
                 without reading a number. -->
            <animateMotion
                v-if="flow.blocked"
                :dur="`${flow.dur}s`"
                :begin="`-${((i - 1) * flow.gap).toFixed(2)}s`"
                :path="path"
                :keyPoints="`0;${stopAt.toFixed(3)};${stopAt.toFixed(3)}`"
                keyTimes="0;0.45;1"
                calcMode="linear"
                repeatCount="indefinite"
            />
            <animateMotion
                v-else
                :dur="`${flow.dur}s`"
                :begin="`-${((i - 1) * flow.gap).toFixed(2)}s`"
                :path="path"
                repeatCount="indefinite"
            />
        </circle>
    </template>

    <!-- The items that are stuck at the step: a short queue in front of it.
         Static on purpose — a pile is not a movement — and drawn whatever the
         motion preference says, because it is the finding, not the decoration. -->
    <g v-if="jam">
        <circle
            v-for="(p, i) in queue"
            :key="`stuck-${i}`"
            class="pipeline-flow-dot is-stuck"
            :class="{ 'is-severe': jam.severe }"
            :cx="p.x"
            :cy="p.y"
            r="4"
        >
            <title>{{ jam.severe || !jam.blocked
                ? t("runs.jam.stuck", { n: jam.stuckCount })
                : t("runs.jam.waiting", { n: jam.stuckCount }) }}</title>
        </circle>
    </g>

    <g v-if="grips" @mouseenter="hovered = true" @mouseleave="hovered = false">
        <g v-for="s in segments" :key="s.index">
            <!-- The transparent half of the grip: what the pointer actually
                 lands on, sized so it is the same on screen at any zoom. -->
            <rect
                class="pipeline-grip-hit"
                :class="s.horizontal ? 'is-horizontal' : 'is-vertical'"
                v-bind="hitBox(s)"
                @pointerdown="startDrag(s.index, s.horizontal, $event)"
            />
            <rect
                class="pipeline-grip"
                :class="s.horizontal ? 'is-horizontal' : 'is-vertical'"
                :x="s.mid.x - (s.horizontal ? 9 : 3)"
                :y="s.mid.y - (s.horizontal ? 3 : 9)"
                :width="s.horizontal ? 18 : 6"
                :height="s.horizontal ? 6 : 18"
                rx="3"
                @pointerdown="startDrag(s.index, s.horizontal, $event)"
            />
        </g>
    </g>
</template>
