<script setup lang="ts">
import { useI18n } from "vue-i18n";
import ExplainRow from "../explain/ExplainRow.vue";

/**
 * How to read and work this canvas — drawn.
 *
 * It was six paragraphs behind the ? over the palette, and every one of them
 * described something the reader is looking at: a card, a port, a line, a
 * badge, a highlighted path. A sentence about a shape costs a reader the whole
 * translation from words back to the picture; the shape beside the sentence
 * costs nothing.
 *
 * There was a second line here, dashed, and a sentence explaining that a
 * dashed connection only GROUNDS the step it arrives at. Both are gone with
 * the distinction (2026-09-04): a projection says which of its inbound edges
 * is which by the PORT the edge lands on, in words, on the card — and a rule
 * that has to be looked up in the help before a picture means anything was
 * never carrying its weight.
 *
 * The specimens are the canvas's own vocabulary — the card shape
 * (`rounded-[10px] border bg-card`), the round port, the grip in
 * `--accent-blue` at 0.55, `--pipeline-edge` for a connection, the amber ring
 * that means "this one". Anything hand-mixed here would be a second opinion
 * about the drawing, free to drift from it.
 *
 * The two shortcut chips are the one row with no picture, because a key is not
 * a shape — it is a key, and the honest drawing of it is the key.
 */
const { t } = useI18n();
</script>

<template>
    <ul class="grid gap-2.5">
        <!-- A block becomes a card. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <rect
                    x="0.5" y="9.5" width="25" height="11" rx="3"
                    fill="var(--card)" stroke="var(--border)"
                />
                <rect
                    x="4" y="13.5" width="18" height="3" rx="1.5"
                    fill="var(--muted-foreground)" fill-opacity="0.5"
                />
                <path
                    d="M31 15 H42 M38.5 11.8 L42 15 L38.5 18.2"
                    fill="none" stroke="var(--muted-foreground)" stroke-width="1.2"
                    stroke-linecap="round" stroke-linejoin="round"
                />
                <rect
                    x="47.5" y="5.5" width="36" height="19" rx="4"
                    fill="var(--card)" stroke="var(--border)"
                />
                <path d="M47.5 12.5 H83.5" stroke="var(--border)" stroke-width="1" />
                <rect
                    x="51" y="7.5" width="18" height="3" rx="1.5"
                    fill="var(--foreground)" fill-opacity="0.55"
                />
                <rect
                    x="51" y="16" width="24" height="3" rx="1.5"
                    fill="var(--muted-foreground)" fill-opacity="0.5"
                />
            </svg>
            <template #caption>{{ t("pipeline.help.place") }}</template>
        </ExplainRow>

        <!-- Out on the right, in on the left, and a grip on the segment. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <rect
                    x="0.5" y="7.5" width="22" height="15" rx="3"
                    fill="var(--card)" stroke="var(--border)"
                />
                <rect
                    x="61.5" y="7.5" width="22" height="15" rx="3"
                    fill="var(--card)" stroke="var(--border)"
                />
                <path d="M23 15 H61" fill="none" stroke="var(--pipeline-edge)" stroke-width="2" />
                <g fill="var(--pipeline-edge)" stroke="var(--background)" stroke-width="1.5">
                    <circle cx="23" cy="15" r="3" />
                    <circle cx="61" cy="15" r="3" />
                </g>
                <rect
                    x="37" y="12" width="10" height="6" rx="3"
                    fill="var(--accent-blue)" fill-opacity="0.55"
                    stroke="var(--background)" stroke-width="1"
                />
            </svg>
            <template #caption>{{ t("pipeline.help.connect") }}</template>
        </ExplainRow>

        <!-- The one rule of this drawing that cannot be guessed: which line
             brings a step its items and which merely grounds it. Two rows, one
             above the other, so the difference is a comparison and not a
             memory. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <path d="M2 15 H82" fill="none" stroke="var(--pipeline-edge)" stroke-width="2" />
                <g class="pipeline-flow-dot">
                    <circle cx="32" cy="15" r="3" />
                    <circle cx="42" cy="15" r="3" />
                    <circle cx="52" cy="15" r="3" />
                </g>
            </svg>
            <template #caption>{{ t("pipeline.help.ports") }}</template>
        </ExplainRow>

        <!-- The badge on a card. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <rect
                    x="8.5" y="3.5" width="67" height="23" rx="4"
                    fill="var(--card)" stroke="var(--border)"
                />
                <rect
                    x="13" y="7.5" width="22" height="3" rx="1.5"
                    fill="var(--foreground)" fill-opacity="0.5"
                />
                <!-- The badge has to be the thing the eye lands on, so it is
                     drawn larger than the title above it — at 30 px the real
                     proportions turn both into two grey bars. -->
                <rect
                    x="13" y="14" width="40" height="9" rx="3.5"
                    fill="var(--primary)" fill-opacity="0.14"
                />
                <rect
                    x="17" y="17" width="32" height="3" rx="1.5"
                    fill="var(--primary)" fill-opacity="0.8"
                />
            </svg>
            <template #caption>{{ t("pipeline.help.badge") }}</template>
        </ExplainRow>

        <!-- Selecting a card lights the way its items came. Ring on the chosen
             one, border on the ones on the path — the canvas's own distinction
             between "this one" and "belongs with it". -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <path
                    d="M19 15 H31 M50 15 H62" fill="none"
                    stroke="var(--accent-blue)" stroke-width="2"
                />
                <g fill="var(--card)" stroke="var(--accent-blue)" stroke-opacity="0.6">
                    <rect x="0.5" y="10.5" width="18" height="9" rx="2.5" />
                    <rect x="31.5" y="10.5" width="18" height="9" rx="2.5" />
                </g>
                <rect
                    x="62.5" y="10.5" width="21" height="9" rx="2.5"
                    fill="var(--card)" stroke="var(--accent-blue)"
                />
                <rect
                    x="60.5" y="8.5" width="25" height="13" rx="4"
                    fill="none" stroke="var(--accent-blue)" stroke-opacity="0.45"
                />
            </svg>
            <template #caption>{{ t("pipeline.help.path") }}</template>
        </ExplainRow>

        <!-- Nothing to save; a version is something you start. -->
        <ExplainRow>
            <svg viewBox="0 0 84 30" class="h-[30px] w-[84px]">
                <rect
                    x="0.5" y="8.5" width="30" height="13" rx="3"
                    fill="var(--card)" stroke="var(--border)" stroke-dasharray="4 3"
                />
                <path
                    d="M37 15 H48 M44.5 11.8 L48 15 L44.5 18.2"
                    fill="none" stroke="var(--muted-foreground)" stroke-width="1.2"
                    stroke-linecap="round" stroke-linejoin="round"
                />
                <circle cx="66" cy="15" r="9" fill="none" stroke="var(--border)" />
                <path d="M63 10.6 L71.5 15 L63 19.4 Z" fill="var(--primary)" />
            </svg>
            <template #caption>{{ t("pipeline.help.draft") }}</template>
        </ExplainRow>

        <!-- A key drawn as anything but a key would be a riddle. -->
        <ExplainRow>
            <span class="flex flex-col items-center gap-1">
                <kbd
                    class="rounded-[4px] border bg-muted px-1.5 py-px
                           text-[9px] font-medium leading-tight"
                >{{ t("pipeline.help.keyDelete") }}</kbd>
                <kbd
                    class="rounded-[4px] border bg-muted px-1.5 py-px
                           text-[9px] font-medium leading-tight"
                >{{ t("pipeline.help.keyUndo") }}</kbd>
            </span>
            <template #caption>{{ t("pipeline.help.keys") }}</template>
        </ExplainRow>
    </ul>
</template>
