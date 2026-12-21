<script setup lang="ts">
import { computed, useTemplateRef } from "vue";
import { unrefElement } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { percentOf, type ContextFill, type ContextParts } from "@/lib/contextFill";

/*
 * The LOCAL model's context window, live per round — and what it is made of
 * when clicked (2026-09-26: the ring has to be clickable and say
 * more). The ring is the reading; the sheet it opens is the account: the
 * parts of the prompt, what the round keeps free for its answer, where the
 * compaction starts, whether the engine counted or the backend estimated,
 * and the course of the turn round by round.
 */

const props = defineProps<{ fill: ContextFill }>();
/** The sheet is open — the composer keeps the ring while it is, even when
 *  the turn ends under it. */
const open = defineModel<boolean>("open", { default: false });
/** The ring, handed to the sheet as its reference: under `<Tooltip>` the
 *  trigger anchors the tooltip (the nearest popper context wins), and a
 *  popover without an anchor is placed off-screen. */
const trigger = useTemplateRef("trigger");
const anchor = computed(() => unrefElement(trigger) ?? undefined);

const { t, locale } = useI18n();

const fmt = computed(() => new Intl.NumberFormat(locale.value));
const n = (v: number) => fmt.value.format(v);

const pct = computed(() => percentOf(props.fill.used, props.fill.budget));
const label = computed(() => t("agent.contextFill",
    { pct: pct.value, used: n(props.fill.used), budget: n(props.fill.budget) }));

/**
 * The ring the fill is drawn on.
 *
 * A 20-unit box with a 3-unit stroke, so a radius of 8 keeps the whole stroke
 * inside: 8 + 3/2 is 9.5, half a unit clear of the edge. The circumference is
 * the dash, and the unfilled part of it is the offset — which is the whole
 * trick, and the reason a ring needs no width arithmetic in the template.
 */
const RADIUS = 8;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;
const dashOffset = computed(() => CIRCUMFERENCE * (1 - pct.value / 100));

/** Amber from the compaction threshold on (or 80 % where none is known):
 *  from there the next round condenses the transcript. */
const high = computed(() => {
    const at = props.fill.compactAt;
    return at ? props.fill.used >= at : pct.value >= 80;
});

/** The segments of the bar, in the order the prompt is built. */
const PART_KEYS: (keyof ContextParts)[] = ["system", "tools", "dialog", "results"];
const PART_CLASS: Record<keyof ContextParts, string> = {
    system: "bg-primary/80",
    tools: "bg-primary/40",
    dialog: "bg-accent-blue",
    results: "bg-accent-blue/45",
};
const parts = computed(() => {
    const p = props.fill.parts;
    if (!p) return null;
    return PART_KEYS
        .map((key) => ({ key, tokens: p[key], share: (p[key] / props.fill.budget) * 100 }))
        .filter((s) => s.key !== "tools" || s.tokens > 0);
});

const free = computed(() => Math.max(0, props.fill.budget - props.fill.used));
/** What the round's answer may take of the free part — the backend clamps
 *  the budget to it, so it never reaches past the window. */
const reserve = computed(() =>
    props.fill.output === null ? null : Math.min(props.fill.output, free.value));
const reserveShare = computed(() =>
    reserve.value === null ? 0 : (reserve.value / props.fill.budget) * 100);
const compactShare = computed(() =>
    props.fill.compactAt === null ? null : (props.fill.compactAt / props.fill.budget) * 100);

/** The turn's course, newest last; the bar of each round against the window. */
const course = computed(() => props.fill.course);
</script>

<template>
    <Popover v-model:open="open">
        <Tooltip>
            <TooltipTrigger as-child>
                <PopoverTrigger
                    ref="trigger"
                    class="flex size-8 shrink-0 items-center justify-center rounded-md hover:bg-accent
                           focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    :aria-label="label"
                    data-testid="context-meter"
                >
                    <!-- A ring, not a bar: it stands in a row of round icon
                         buttons, where a horizontal rule reads as a divider
                         between them rather than as a reading of its own. It
                         is also the honest shape for a window that fills up
                         and starts again on the next round.
                         Turned a quarter, so the fill starts at twelve
                         o'clock and goes the way a clock goes; the cap is
                         round so a first per cent is a dot and not a
                         hairline. -->
                    <svg class="size-[18px] -rotate-90" viewBox="0 0 20 20" aria-hidden="true">
                        <circle cx="10" cy="10" :r="RADIUS" fill="none" stroke-width="3"
                                class="stroke-muted" />
                        <circle
                            cx="10" cy="10" :r="RADIUS" fill="none" stroke-width="3"
                            stroke-linecap="round"
                            :stroke-dasharray="CIRCUMFERENCE"
                            :stroke-dashoffset="dashOffset"
                            class="transition-[stroke-dashoffset] duration-300"
                            :class="high ? 'stroke-accent-amber' : 'stroke-primary/60'"
                        />
                    </svg>
                </PopoverTrigger>
            </TooltipTrigger>
            <TooltipContent v-if="!open">{{ label }}</TooltipContent>
        </Tooltip>
        <PopoverContent :reference="anchor" side="top" align="end" class="w-80 p-0 text-xs" data-testid="context-detail">
            <div class="border-b px-3 py-2">
                <div class="flex items-baseline justify-between gap-2">
                    <span class="font-medium">{{ t("agent.context.title") }}</span>
                    <span class="truncate text-muted-foreground">{{ fill.model }}</span>
                </div>
                <div class="mt-0.5 tabular-nums">
                    {{ t("agent.context.used", { used: n(fill.used), budget: n(fill.budget), pct }) }}
                </div>
            </div>

            <div class="space-y-2 px-3 py-2.5">
                <!-- The window as one bar: the prompt's parts, the answer's
                     reserve behind them, the compaction threshold as a tick. -->
                <div class="relative h-2.5 w-full overflow-hidden rounded-[3px] bg-muted">
                    <div class="flex h-full">
                        <template v-if="parts">
                            <div v-for="s in parts" :key="s.key" :class="PART_CLASS[s.key]"
                                 :style="{ width: `${s.share}%` }" />
                        </template>
                        <div v-else class="bg-primary/60" :style="{ width: `${pct}%` }" />
                        <div v-if="reserveShare > 0"
                             class="border-y border-r border-dashed border-muted-foreground/50"
                             :style="{ width: `${reserveShare}%` }" />
                    </div>
                    <div v-if="compactShare !== null"
                         class="absolute inset-y-0 w-px bg-accent-amber"
                         :style="{ left: `${compactShare}%` }" />
                </div>

                <ul class="space-y-1">
                    <template v-if="parts">
                        <li v-for="s in parts" :key="s.key" class="flex items-center gap-2">
                            <span class="size-2 shrink-0 rounded-[2px]" :class="PART_CLASS[s.key]" />
                            <span class="min-w-0 flex-1">{{ t(`agent.context.part.${s.key}`) }}</span>
                            <span class="tabular-nums">{{ n(s.tokens) }}</span>
                        </li>
                    </template>
                    <li v-if="reserve !== null" class="flex items-center gap-2">
                        <span class="size-2 shrink-0 rounded-[2px] border border-dashed border-muted-foreground/60" />
                        <span class="min-w-0 flex-1">{{ t("agent.context.reserve") }}</span>
                        <span class="tabular-nums">{{ n(reserve) }}</span>
                    </li>
                    <li class="flex items-center gap-2">
                        <span class="size-2 shrink-0 rounded-[2px] bg-muted" />
                        <span class="min-w-0 flex-1">{{ t("agent.context.free") }}</span>
                        <span class="tabular-nums">{{ n(free) }}</span>
                    </li>
                </ul>

                <p v-if="fill.compactAt !== null" class="flex gap-2 text-muted-foreground">
                    <span class="mt-0.5 h-2.5 w-px shrink-0 bg-accent-amber" />
                    <span>{{ t("agent.context.compactAt", {
                        tokens: n(fill.compactAt), pct: percentOf(fill.compactAt, fill.budget) }) }}</span>
                </p>
                <p class="text-muted-foreground">
                    {{ fill.counted === true ? t("agent.context.counted")
                        : fill.counted === false ? t("agent.context.estimated")
                            : t("agent.context.unknownCount") }}
                    <template v-if="parts">{{ t("agent.context.shares") }}</template>
                </p>
            </div>

            <div v-if="course.length > 1" class="border-t px-3 py-2">
                <div class="mb-1 text-muted-foreground">{{ t("agent.context.course") }}</div>
                <ol class="space-y-0.5">
                    <li v-for="(e, i) in course" :key="i" class="flex items-center gap-2">
                        <template v-if="e.kind === 'round'">
                            <span class="w-14 shrink-0">{{ t("agent.context.round", { n: e.round }) }}</span>
                            <span class="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-muted">
                                <span class="block h-full rounded-full bg-primary/60"
                                      :style="{ width: `${percentOf(e.used, fill.budget)}%` }" />
                            </span>
                            <span class="w-14 shrink-0 text-right tabular-nums">{{ n(e.used) }}</span>
                        </template>
                        <template v-else>
                            <span class="min-w-0 flex-1 text-muted-foreground">
                                {{ e.before !== undefined && e.after !== undefined
                                    ? t(`agent.context.compacted.${e.mode}`,
                                        { before: n(e.before), after: n(e.after) })
                                    : t(`agent.context.compactedPlain.${e.mode}`) }}
                            </span>
                        </template>
                    </li>
                </ol>
            </div>
        </PopoverContent>
    </Popover>
</template>
