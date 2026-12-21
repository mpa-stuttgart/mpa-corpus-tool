<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { usePreferredReducedMotion } from "@vueuse/core";
import ExplainRow from "../explain/ExplainRow.vue";

/**
 * What the moving picture on this page means — drawn, not described.
 *
 * It stood as one paragraph of eight lines behind the ? on the slot strip, and
 * a paragraph is the wrong shape for it: every statement in it is about
 * something the reader can SEE two centimetres away — a bar, a colour, a
 * packet of dots, a pile in front of a card. So each is a specimen of the real
 * thing beside one sentence, and the eye pairs them without being told to.
 *
 * The specimens use the canvas's own classes and tokens (`pipeline-flow-dot`,
 * `--pipeline-edge`, `--accent-blue`). A hand-mixed swatch is a second place
 * that has to stay in agreement with the first, and the day it stops nothing
 * reports it — the legend simply lies.
 *
 * The packet is the one specimen that MOVES, because the thing it explains is
 * a movement: dots crossing as a packet and then a pause is not a picture of a
 * stream. Under reduced motion it stands still as a packet, which still says
 * "these arrive together" — the one statement that survives without motion.
 */
const { t } = useI18n();

const reducedMotion = usePreferredReducedMotion();
const animate = computed(() => reducedMotion.value !== "reduce");

/** The route the packet runs, shared by the path element and the motions on
 *  it — written once so a dot can never travel a line that is not drawn. */
const WIRE = "M15,15 H69";

/** Four dots, staggered by a fraction of the cycle: that IS the packet. The
 *  gap after them is the rest of the cycle, and it is the pause between two
 *  slices. */
const PACKET = [0, 0.16, 0.32, 0.48];

/** Where the packet stands when it may not move: mid-wire, still a packet. */
const PACKET_AT_REST = [34, 42, 50, 58];

/** A pile in front of a step, counted back from the card at x=69 — the same
 *  shape as the real queue (fixed gaps, nearest dot closest to the step). */
const QUEUE = [64, 57, 50];

/** The packet that ran up behind the pile and holds there. It stands clear of
 *  the queue: "held behind a pile" and "part of the pile" are two different
 *  findings, and at 30 px the only thing that keeps them apart is the gap. */
const HELD = [36, 29, 22];
</script>

<template>
    <ul class="grid gap-2.5">
        <!-- The slot itself: one step at a time, never two. The specimen is
             the strip below this popover, three lanes deep — and the bars do
             not overlap in time, which is the whole statement. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <rect x="0" y="2" width="84" height="6" rx="3" fill="var(--muted)" />
                <rect x="0" y="12" width="84" height="6" rx="3" fill="var(--muted)" />
                <rect x="0" y="22" width="84" height="6" rx="3" fill="var(--muted)" />
                <g fill="var(--primary)" fill-opacity="0.6">
                    <rect x="2" y="2" width="16" height="6" rx="3" />
                    <rect x="21" y="12" width="9" height="6" rx="3" />
                    <rect x="33" y="22" width="22" height="6" rx="3" />
                    <rect x="58" y="2" width="12" height="6" rx="3" />
                </g>
                <rect x="73" y="12" width="11" height="6" rx="3" fill="var(--accent-blue)" />
            </svg>
            <template #caption>{{ t("runs.legend.slot") }}</template>
        </ExplainRow>

        <!-- The three states a bar can be in. This was never in the paragraph
             at all: the ? hangs off the strip, and the strip's own colours
             were the one thing it did not name. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <rect x="0" y="12" width="24" height="6" rx="3" fill="var(--accent-blue)" />
                <rect
                    x="30" y="12" width="24" height="6" rx="3"
                    fill="var(--primary)" fill-opacity="0.6"
                />
                <rect
                    x="60" y="12" width="24" height="6" rx="3"
                    fill="var(--destructive)" fill-opacity="0.7"
                />
            </svg>
            <template #caption>{{ t("runs.legend.bars") }}</template>
        </ExplainRow>

        <!-- A slice on its way. Same motion as the canvas: a negative begin, so
             the packet is on the wire from the first frame rather than parked
             at the origin until its turn comes. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <rect
                    x="0.5" y="8.5" width="14" height="13" rx="3"
                    fill="var(--card)" stroke="var(--border)"
                />
                <rect
                    x="69.5" y="8.5" width="14" height="13" rx="3"
                    fill="var(--card)" stroke="var(--border)"
                />
                <path :d="WIRE" fill="none" stroke="var(--pipeline-edge)" stroke-width="2" />
                <template v-if="animate">
                    <circle
                        v-for="(begin, i) in PACKET"
                        :key="i"
                        class="pipeline-flow-dot is-hot"
                        r="3"
                    >
                        <animateMotion
                            dur="2.6s"
                            :begin="`-${begin}s`"
                            :path="WIRE"
                            repeatCount="indefinite"
                        />
                    </circle>
                </template>
                <template v-else>
                    <circle
                        v-for="x in PACKET_AT_REST"
                        :key="`rest-${x}`"
                        class="pipeline-flow-dot is-hot"
                        :cx="x"
                        cy="15"
                        r="3"
                    />
                </template>
            </svg>
            <template #caption>{{ t("runs.legend.packet") }}</template>
        </ExplainRow>

        <!-- Work that cannot get in: a queue standing in front of the step,
             and the packet holding behind it. Static, like the real one — a
             pile is not a movement. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <rect
                    x="69.5" y="8.5" width="14" height="13" rx="3"
                    fill="var(--card)" stroke="var(--border)"
                />
                <path d="M0,15 H69" fill="none" stroke="var(--pipeline-edge)" stroke-width="2" />
                <circle
                    v-for="x in HELD"
                    :key="`held-${x}`"
                    class="pipeline-flow-dot is-held"
                    :cx="x"
                    cy="15"
                    r="3"
                />
                <circle
                    v-for="x in QUEUE"
                    :key="`jam-${x}`"
                    class="pipeline-flow-dot is-stuck"
                    :cx="x"
                    cy="15"
                    r="4"
                />
            </svg>
            <template #caption>{{ t("runs.legend.jam") }}</template>
        </ExplainRow>

        <!-- The same pile once it is finally failed. One colour apart from the
             row above, and that is exactly the difference being taught. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <rect
                    x="69.5" y="8.5" width="14" height="13" rx="3"
                    fill="var(--card)" stroke="var(--destructive)" stroke-opacity="0.5"
                />
                <path d="M0,15 H69" fill="none" stroke="var(--pipeline-edge)" stroke-width="2" />
                <circle
                    v-for="x in QUEUE"
                    :key="`fail-${x}`"
                    class="pipeline-flow-dot is-stuck is-severe"
                    :cx="x"
                    cy="15"
                    r="4"
                />
            </svg>
            <template #caption>{{ t("runs.legend.failed") }}</template>
        </ExplainRow>

        <!-- Layout and viewport are this reader's, not the graph's: three
             cards on a frame with a dashed cut-out over some of them. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <rect
                    x="0.5" y="1.5" width="83" height="27" rx="4"
                    fill="none" stroke="var(--border)"
                />
                <g fill="var(--muted-foreground)" fill-opacity="0.45">
                    <rect x="8" y="7" width="15" height="7" rx="2" />
                    <rect x="33" y="15" width="15" height="7" rx="2" />
                    <rect x="58" y="7" width="15" height="7" rx="2" />
                </g>
                <rect
                    x="4.5" y="4.5" width="45" height="21" rx="3"
                    fill="none" stroke="var(--accent-blue)" stroke-dasharray="3 2"
                />
            </svg>
            <template #caption>{{ t("runs.legend.local") }}</template>
        </ExplainRow>
    </ul>
</template>
