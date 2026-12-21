<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Check, Loader2, Settings2, TriangleAlert, Undo2 } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import type { AspectRemoval } from "@/stores/projects";
import { ALL, flip, rowsOf, union, type AspectLevel } from "./aspectLevels";
import { chipState, sourceScope } from "./aspectStates";
import { useAspectLabels } from "./useAspectLabels";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * What a project, folder or file is analysed for — any number of aspects.
 *
 * One row per aspect, in the operator's order (`AspectLevelsDialog`), each with
 * its name and description; below them "Everything", which is not an aspect
 * but the wildcard that also takes in what a later step declares. Nothing
 * ticked is nothing. What the choice — or the click under the pointer — keeps
 * running is emitted as `preview` and drawn by the host beside this panel
 * (`AspectRunsPreview`), where it stays on screen.
 *
 * A folder or file ADDS to what it inherits (union, never a removal), so an
 * inherited aspect is shown ticked and cannot be unticked here, and the
 * preview is over the sum.
 *
 * A file whose SOURCE set its scope (`sourceBase`, a rule of a directory
 * agent) is the exception: there the source's set stands in for the project's
 * base, and what is chosen here REPLACES it — lower as well as higher — until
 * "Follow the source again" forgets the choice (`update` with `null`). Folders
 * above it still add, and stay inherited.
 *
 * A choice that takes something away is asked about first when the host can
 * say what it would stop (`check`): how many documents lose which aspect, and
 * which steps stop for them. Adding is applied at once — it only ever puts
 * work into the backlog, and the "what runs" card already shows how much.
 */
const props = defineProps<{
    levels: AspectLevel[];
    catalog: string[];
    /** What this row itself says. `null` is "nobody chose". */
    own: string[] | null;
    /** What it gets from above — empty for a project. */
    inherited?: string[];
    variant: "project" | "file";
    /** Files of the project with no text in the corpus (project only). */
    unpublished?: number;
    /** Whether the regular runs pick the project up (project only). Absent
     *  draws no switch. */
    analysisEnabled?: boolean;
    /** The project above a folder or file is switched off (file only). */
    projectPaused?: boolean;
    /** What a proposed set would stop, asked before applying one that takes
     *  something away. Absent (the create dialog: nothing to take away yet)
     *  applies every choice at once, and so does an answer of `null`. `null`
     *  as the set is "follow the source again". */
    check?: (names: string[] | null) => Promise<AspectRemoval | null>;
    /** File only: the scope its source set, `null` where none did. */
    sourceBase?: string[] | null;
    /** Project only: how many of its files take their scope from their
     *  source and do not follow this one. */
    sourceScoped?: number;
    /** Offer the way to the levels dialog. */
    canEditLevels?: boolean;
}>();

const emit = defineEmits<{
    (e: "update", value: string[] | null): void;
    (e: "update:analysis", value: boolean): void;
    (e: "preview", value: { aspects: string[]; title: string }): void;
    (e: "edit-levels"): void;
}>();

const { t } = useI18n();
const { aspectName, aspectHint, describe } = useAspectLabels();

/** Whether this file's base is its source's (`sourceBase`), and the row as
 *  read with it (`sourceScope`): while it follows the source, the source's
 *  set is what the row says, and a click starts from it. */
const sourced = computed(() => props.variant === "file" && Array.isArray(props.sourceBase));
const sourceBase = computed(() => props.sourceBase ?? []);
const row = computed(() => sourceScope(
    props.own, props.inherited ?? [], sourced.value ? sourceBase.value : null));
const follows = computed(() => row.value.follows);
const own = computed(() => row.value.own);
const inherited = computed(() => row.value.inherited);
const effective = computed(() => union(inherited.value, own.value));
const everything = computed(() => effective.value.includes(ALL));

/** The aspects on offer — with whatever this row holds that the graph no
 *  longer serves, so it can be unticked instead of kept invisibly. */
const rows = computed(() => rowsOf(
    props.levels, props.catalog, [...inherited.value, ...(own.value ?? [])]));

/** Ticked by this row, ticked from above (not this row's to untick), or not. */
function state(aspect: string): "own" | "inherited" | "off" {
    if (aspect === ALL) {
        if (inherited.value.includes(ALL)) return "inherited";
        return (own.value ?? []).includes(ALL) ? "own" : "off";
    }
    if (everything.value) return inherited.value.includes(ALL) ? "inherited" : "own";
    return chipState(aspect, own.value, effective.value);
}

/** A row's one hint: the aspect's id under its name, and why a row ticked
 *  from above does not untick here. One tooltip for the row, since a hint on
 *  the name inside it would fight the row's own for the same pointer. */
function rowHint(aspect: string): string {
    const parts = [aspect === ALL ? "" : aspect,
                   state(aspect) === "inherited" ? t("projects.scope.fromAbove") : "",
                   follows.value && state(aspect) === "own"
                       ? t("projects.scope.fromSourceHint") : ""];
    return parts.filter(Boolean).join(" · ");
}

function click(aspect: string): void {
    if (state(aspect) === "inherited") return;
    void propose(flip(own.value, aspect, rows.value, inherited.value));
}

// --- taking something away ------------------------------------------------------

/** A choice waiting for "yes", with what it would stop. */
const pending = ref<{ names: string[] | null; removal: AspectRemoval } | null>(null);
const checking = ref(false);
const warning = ref<HTMLElement | null>(null);
let asked = 0;

/** Apply a set — straight away when it takes nothing away that this row said,
 *  otherwise after asking what that would stop. Only this row's own names can
 *  be taken away here; what it inherits is not its to remove. */
async function propose(names: string[] | null): Promise<void> {
    const mine = ++asked;
    pending.value = null;
    // `null` follows the source again: what it takes away is whatever the row
    // holds now that neither the source nor a folder above gives it.
    const after = names ?? union(inherited.value, sourceBase.value);
    const takesAway = (own.value ?? []).some((n) => !after.includes(n));
    if (!takesAway || !props.check) {
        emit("update", names);
        return;
    }
    checking.value = true;
    try {
        const removal = await props.check(names);
        if (mine !== asked) return;
        if (removal && removal.documents > 0) {
            pending.value = { names, removal };
            // The picker scrolls, and the question lands below the options —
            // out of sight exactly when it is the one thing to read.
            void nextTick(() => warning.value?.scrollIntoView({ block: "nearest" }));
        } else emit("update", names);
    } finally {
        if (mine === asked) checking.value = false;
    }
}

function confirmRemoval(): void {
    if (!pending.value) return;
    emit("update", pending.value.names);
    pending.value = null;
}

function cancelRemoval(): void {
    asked += 1;
    pending.value = null;
    checking.value = false;
}

/** A pending question is about the row it was asked for. */
watch(() => props.own, () => { pending.value = null; });

/** The step and, for a publish's vector half, the channel. */
function stepLabel(step: AspectRemoval["steps"][number]): string {
    return step.channel ? `${step.node_id} · ${step.channel}` : step.node_id;
}

/** The row under the pointer. "What runs" answers for what clicking it would
 *  leave, so a person can look before choosing — choosing applies at once
 *  and may put a whole project into the backlog. */
const hovered = ref<string | null>(null);

const previewed = computed(() => (hovered.value === null || state(hovered.value) === "inherited"
    ? effective.value
    : union(inherited.value, flip(own.value, hovered.value, rows.value, inherited.value))));

// --- what runs -----------------------------------------------------------------

const previewTitle = computed(() => {
    const aspect = hovered.value;
    if (aspect === null || state(aspect) === "inherited") return t("projects.scope.runsTitle");
    return t(state(aspect) === "off" ? "projects.scope.runsWith" : "projects.scope.runsWithout",
             { level: aspectName(aspect, props.levels) });
});

watch(() => [previewed.value.join("|"), previewTitle.value], () => {
    emit("preview", { aspects: previewed.value, title: previewTitle.value });
}, { immediate: true });
</script>

<template>
    <div class="flex flex-col gap-3 text-sm">
        <!-- Whether the regular runs take this project at all. Above the
             levels, because off makes every level below a plan and not what
             is happening. -->
        <label
            v-if="variant === 'project' && analysisEnabled !== undefined"
            class="flex cursor-pointer items-start justify-between gap-3 border-b pb-3"
        >
            <span class="flex min-w-0 flex-col">
                <span class="text-sm">{{ t("projects.analysis.label") }}</span>
                <span class="text-muted-foreground text-xs">
                    {{ analysisEnabled ? t("projects.analysis.onHint") : t("projects.analysis.offHint") }}
                </span>
            </span>
            <Switch
                class="mt-0.5"
                :model-value="analysisEnabled"
                @update:model-value="emit('update:analysis', Boolean($event))"
            />
        </label>
        <p
            v-if="variant === 'file' && projectPaused"
            class="text-xs text-amber-700 dark:text-amber-300"
        >
            {{ t("projects.analysis.projectPaused") }}
        </p>

        <p class="text-muted-foreground text-xs">
            {{ variant === "project"
                ? t("projects.scope.hintProject")
                : sourced ? t("projects.scope.hintSourceFile") : t("projects.scope.hintFile") }}
        </p>

        <TooltipHint
            v-if="variant === 'project' && sourceScoped"
            :text="t('projects.scope.sourceScopedHint')"
        >
            <p data-source-scoped class="text-xs">
                {{ t("projects.scope.sourceScoped", { n: sourceScoped }, sourceScoped) }}
            </p>
        </TooltipHint>

        <div v-if="sourced" data-source-base class="flex items-center justify-between gap-2 text-xs">
            <span>
                {{ t("projects.scope.fromSource", { level: describe(sourceBase, levels) }) }}
                <span v-if="follows" class="text-muted-foreground">{{ t("projects.scope.followsSource") }}</span>
            </span>
            <TooltipHint v-if="!follows" :text="t('projects.scope.followSourceHint')">
                <Button
                    size="sm"
                    variant="ghost"
                    class="h-7 shrink-0 text-xs"
                    data-follow-source
                    @click="propose(null)"
                >
                    <Undo2 class="size-3.5" /> {{ t("projects.scope.followSource") }}
                </Button>
            </TooltipHint>
        </div>

        <p v-if="variant === 'file'" class="text-xs">
            {{ t("projects.scope.inherited", { level: describe(inherited, levels) }) }}
        </p>

        <div class="flex flex-col gap-0.5">
            <template v-for="(aspect, index) in [...rows, ALL]" :key="aspect">
                <span v-if="aspect === ALL && index > 0" class="bg-border mx-2 my-1 h-px" />
                <TooltipHint :text="rowHint(aspect)">
                    <button
                        type="button"
                        role="checkbox"
                        :aria-checked="state(aspect) !== 'off'"
                        :aria-disabled="state(aspect) === 'inherited' || undefined"
                        class="flex items-start gap-2 rounded-md px-2 py-1.5 text-left transition-colors"
                        :class="state(aspect) === 'inherited' ? 'cursor-default' : 'hover:bg-accent'"
                        @mouseenter="hovered = aspect"
                        @mouseleave="hovered = null"
                        @focus="hovered = aspect"
                        @blur="hovered = null"
                        @click="click(aspect)"
                    >
                        <span
                            class="mt-0.5 flex size-3.5 shrink-0 items-center justify-center rounded-[4px] border transition-colors"
                            :class="state(aspect) === 'own'
                                ? 'border-primary bg-primary text-primary-foreground'
                                : state(aspect) === 'inherited'
                                    ? 'border-muted-foreground/40 bg-muted text-muted-foreground'
                                    : 'border-muted-foreground/50'"
                        >
                            <Check v-if="state(aspect) !== 'off'" class="size-2.5" :stroke-width="3" />
                        </span>
                        <span class="flex min-w-0 flex-col">
                            <span class="text-sm">
                                {{ aspectName(aspect, levels) }}
                            </span>
                            <span v-if="aspectHint(aspect, levels)" class="text-muted-foreground text-xs">
                                {{ aspectHint(aspect, levels) }}
                            </span>
                        </span>
                    </button>
                </TooltipHint>
            </template>
        </div>

        <p v-if="!effective.length" class="text-muted-foreground px-2 text-xs">
            {{ variant === "file" && !sourced ? t("projects.scope.addsNothing") : t("projects.scope.nothing") }}
        </p>

        <p v-if="checking" class="text-muted-foreground flex items-center gap-1.5 px-2 text-xs">
            <Loader2 class="size-3 animate-spin" /> {{ t("projects.scope.removal.checking") }}
        </p>

        <!-- Asked before a choice that takes something away is applied: how
             many documents stop being analysed for what, and which steps stop.
             Nothing computed is deleted, and the card says so — the question
             is about the work that stops, not about losing results. -->
        <div
            v-if="pending"
            ref="warning"
            role="alertdialog"
            class="flex flex-col gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-2.5 text-xs"
        >
            <p class="flex items-start gap-1.5 font-medium text-amber-800 dark:text-amber-200">
                <TriangleAlert class="mt-0.5 size-3.5 shrink-0" />
                {{ t("projects.scope.removal.title", { n: pending.removal.documents }, pending.removal.documents) }}
            </p>
            <ul class="flex flex-col gap-0.5 pl-5">
                <li v-for="a in pending.removal.aspects" :key="a.aspect">
                    {{ t("projects.scope.removal.aspect", {
                        aspect: aspectName(a.aspect, levels), n: a.documents,
                    }, a.documents) }}
                </li>
            </ul>
            <div v-if="pending.removal.steps.length" class="flex flex-wrap items-center gap-1 pl-5">
                <span class="text-muted-foreground mr-0.5">{{ t("projects.scope.removal.stops") }}</span>
                <TooltipHint
                    v-for="step in pending.removal.steps"
                    :key="`${step.node_id}:${step.channel}`"
                    :text="step.kind"
                >
                    <span
                        class="bg-muted text-muted-foreground rounded-[6px] px-1.5 py-0.5 font-mono text-[10px]"
                    >{{ stepLabel(step) }}</span>
                </TooltipHint>
            </div>
            <p class="text-muted-foreground pl-5">{{ t("projects.scope.removal.kept") }}</p>
            <div class="flex justify-end gap-2">
                <Button size="sm" variant="ghost" class="h-7 text-xs" @click="cancelRemoval">
                    {{ t("projects.scope.removal.cancel") }}
                </Button>
                <Button size="sm" variant="destructive" class="h-7 text-xs" @click="confirmRemoval">
                    {{ t("projects.scope.removal.confirm") }}
                </Button>
            </div>
        </div>

        <TooltipHint
            v-if="variant === 'project' && unpublished"
            :text="t('projects.aspects.unpublishedHint')"
        >
            <p class="text-muted-foreground border-t pt-2 text-xs">
                {{ t("projects.aspects.unpublished", { n: unpublished }) }}
            </p>
        </TooltipHint>

        <div v-if="canEditLevels" class="border-t pt-2">
            <button
                type="button"
                class="text-muted-foreground hover:text-foreground flex items-center gap-1.5 text-xs transition-colors"
                @click="emit('edit-levels')"
            >
                <Settings2 class="size-3.5" /> {{ t("projects.scope.editLevels") }}
            </button>
        </div>
    </div>
</template>
