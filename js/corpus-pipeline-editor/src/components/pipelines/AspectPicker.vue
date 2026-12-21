<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { Settings2, SlidersHorizontal, X } from "@lucide/vue";
import { Button } from "../../ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "../../ui/popover";
import { TooltipHint } from "../../ui/tooltip";
import { ALL, shortName, summarise, toggle, type AspectNode } from "../../lib/aspects";

/**
 * Pick a set of aspects and watch the graph answer — from a button in the
 * canvas corner, not a row that is always there.
 *
 * The gate rule is an inference over the whole graph, and at a hundred nodes
 * nobody traces it by eye. `null` is no preview (the canvas is its ordinary
 * self); `[]` IS a preview — of a file that asks for nothing, which in a fully
 * annotated graph is a file nothing happens to, and worth being able to see.
 * `*` is everything, including what a later step declares.
 *
 * The three counts are the point, and the third is the one worth having: a node
 * nothing gates costs the same whatever is ticked.
 *
 * It also opens the levels dialog (`configure`): the names ticked here are the
 * ones the levels word and order.
 */
const props = defineProps<{
    catalog: string[];
    nodes: AspectNode[];
    selected: string[] | null;
}>();

const emit = defineEmits<{
    (e: "update:selected", value: string[] | null): void;
    (e: "configure"): void;
}>();

const { t } = useI18n();

const open = ref(false);

/** The dialog is modal and the popover is not: closed first, so the dialog is
 *  not opened on top of a panel that closes the moment it takes the focus. */
function configure(): void {
    open.value = false;
    emit("configure");
}

const on = computed(() => props.selected !== null);
const chosen = computed(() => new Set(props.selected ?? []));
const everything = computed(() => chosen.value.has(ALL));
const counts = computed(() => summarise(props.nodes, props.selected ?? []));

function flip(aspect: string): void {
    const base = (props.selected ?? []).filter((a) => a !== ALL);
    emit("update:selected", toggle(base, aspect));
}
</script>

<template>
    <Popover v-if="catalog.length" v-model:open="open">
        <PopoverTrigger as-child>
            <Button
                size="sm"
                variant="outline"
                class="h-7 gap-1.5 bg-background px-2 text-xs shadow-sm"
                :class="on ? 'border-accent-blue/50 text-accent-blue-ink' : 'text-foreground/70'"
            >
                <SlidersHorizontal class="size-3.5" />
                {{ on
                    ? t("pipeline.aspects.previewing", {
                        runs: counts.runs + counts.always,
                        total: nodes.length,
                    })
                    : t("pipeline.aspects.preview") }}
            </Button>
        </PopoverTrigger>
        <PopoverContent side="bottom" align="end" class="w-80 text-xs">
            <div class="mb-2 flex items-center gap-2">
                <TooltipHint :text="t('pipeline.aspects.previewHint')">
                    <span class="text-sm font-medium">{{ t("pipeline.aspects.preview") }}</span>
                </TooltipHint>
                <Button
                    v-if="on"
                    size="sm"
                    variant="ghost"
                    class="ml-auto h-6 gap-1 px-1.5 text-[11px]"
                    @click="emit('update:selected', null)"
                >
                    <X class="size-3" />
                    {{ t("pipeline.aspects.stop") }}
                </Button>
            </div>

            <div class="flex flex-wrap gap-1.5">
                <button
                    type="button"
                    :aria-pressed="on && !everything && chosen.size === 0"
                    class="rounded-[6px] px-2 py-0.5 text-[11px] transition"
                    :class="on && chosen.size === 0
                        ? 'bg-accent-blue/15 text-accent-blue-ink'
                        : 'bg-muted text-foreground/60 hover:bg-muted/70'"
                    @click="emit('update:selected', [])"
                >{{ t("pipeline.aspects.nothing") }}</button>
                <button
                    type="button"
                    :aria-pressed="everything"
                    class="rounded-[6px] px-2 py-0.5 text-[11px] transition"
                    :class="everything
                        ? 'bg-accent-blue/15 text-accent-blue-ink'
                        : 'bg-muted text-foreground/60 hover:bg-muted/70'"
                    @click="emit('update:selected', [ALL])"
                >{{ t("pipeline.aspects.everything") }}</button>
                <span class="mx-0.5 w-px self-stretch bg-border" />
                <TooltipHint v-for="a in catalog" :key="a" :text="a">
                    <button
                        type="button"
                        :aria-pressed="everything || chosen.has(a)"
                        class="rounded-[6px] px-2 py-0.5 text-[11px] transition"
                        :class="everything || chosen.has(a)
                            ? 'bg-accent-blue/15 text-accent-blue-ink'
                            : 'bg-muted text-foreground/60 hover:bg-muted/70'"
                        @click="flip(a)"
                    >{{ shortName(a) }}</button>
                </TooltipHint>
            </div>

            <div v-if="on" class="mt-3 flex items-center gap-2 border-t pt-2 text-[11px] text-foreground/60">
                <span>{{ counts.runs }} {{ t("pipeline.aspects.state.runs") }}</span>
                <span>{{ counts.off }} {{ t("pipeline.aspects.state.off") }}</span>
                <TooltipHint :text="t('pipeline.aspects.alwaysHint')">
                    <span class="text-accent-amber-ink">
                        {{ counts.always }} {{ t("pipeline.aspects.state.always") }}
                    </span>
                </TooltipHint>
            </div>

            <div class="mt-3 border-t pt-2">
                <button
                    type="button"
                    class="flex items-center gap-1.5 text-[11px] text-foreground/60 transition-colors hover:text-foreground"
                    @click="configure"
                >
                    <Settings2 class="size-3.5" /> {{ t("pipeline.levels.configure") }}
                </button>
            </div>
        </PopoverContent>
    </Popover>
</template>
