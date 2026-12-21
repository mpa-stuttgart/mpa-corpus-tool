<script setup lang="ts">
import { computed, onMounted, ref, useTemplateRef } from "vue";
import { unrefElement } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { FileText, ListFilter, Plus } from "@lucide/vue";
import FilterBadge from "./FilterBadge.vue";
import MultiSelectMenu from "./MultiSelectMenu.vue";
import RangeMenu from "./RangeMenu.vue";
import TextFilterMenu from "./TextFilterMenu.vue";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useFilters, type FilterValue } from "@/composables/useFilters";
import type { DeclaredField } from "@/lib/query/registry";
import {
    controlFor,
    isFilterActive,
    withoutFilter,
    type FilterControl,
    type FilterState,
} from "@/lib/filters";

/**
 * The row of filter badges — ONE BADGE PER DECLARED FACET.
 *
 * There were six, hard-coded, in the order and the wording of the MPA's own
 * fields: document type, process, material group, standard, customer, year.
 * Since 2026-08-29 a field is declared by the step that states it and
 * `GET /api/filters` publishes what the adopted data set declares, so this
 * component knows how to draw the three CONTROLS a field can have and nothing
 * about what a corpus contains. Switching the data set changes the bar.
 *
 * WHAT IS NOT SET STAYS FOLDED AWAY (2026-09-02). Both arrangements used to
 * differ in this too: the composer showed only what was active, the browser
 * showed every facet, always. Six pills over a list of reports is a control
 * surface wider than the answer it filters, standing there on every visit
 * whether anyone filters or not — and the facets of a corpus are not a menu one
 * reads, they are something one goes looking for. So both arrangements now show
 * the SET filters and a way in to the rest; only the way in differs, because
 * the two surfaces ask different questions:
 *
 * - Default (sources browser, step 4): a quiet `Filter` toggle unfolds the
 *   whole row at once — one is browsing, and which facets a corpus even has is
 *   part of what one came to find out. Menus open downward.
 * - `compact` (agent composer, step 6): a `+` menu adds them ONE at a time,
 *   next to the `#` PDF-reference seam — one is writing a question, and a row
 *   of controls unfolding under the text field is in the way of that. Menus
 *   open upward (`menuPlacement="top"`).
 *
 * In both, a badge that carries a selection stays put when the rest folds
 * away: a filter one cannot see is a filter one forgets is on.
 */
const props = withDefaults(
    defineProps<{
        modelValue: FilterState;
        menuPlacement?: "bottom" | "top";
        compact?: boolean;
    }>(),
    { menuPlacement: "bottom", compact: false },
);

const emit = defineEmits<{
    "update:modelValue": [value: FilterState];
    /** Compact (composer) only: the "reference a document" entry was picked —
     *  the composer opens the `#` mention menu. */
    reference: [];
}>();

const { t, locale } = useI18n();
const { data, loading, load } = useFilters();

onMounted(load);

interface Badge {
    /** The field ID — what the state is keyed by and what `/api/search` takes. */
    id: string;
    label: string;
    control: FilterControl;
    options: readonly FilterValue[];
    min: number | null;
    max: number | null;
}

/**
 * The badges, in the order the endpoint published them. A field's declared
 * TYPE decides which control it gets — that is the whole of what used to be
 * three hand-written sections of template.
 */
const badges = computed<Badge[]>(() =>
    (data.value?.fields ?? [])
        .filter((f) => f.facet)
        .map((f: DeclaredField) => ({
            id: f.id,
            label: nameOf(f),
            control: controlFor(f.type),
            options: f.values ?? [],
            min: f.min ?? null,
            max: f.max ?? null,
        })),
);

/** What a field is called here. Declared per language, so there is no i18n key
 *  to look up — the archive named it, not the application. */
function nameOf(f: DeclaredField): string {
    return f.name[locale.value] || f.name["en-US"] || Object.values(f.name)[0] || f.id;
}

/** Emit a copy of the state with one field's selection replaced. */
function patch(id: string, part: Partial<FilterState>) {
    const next = withoutFilter(props.modelValue, id);
    emit("update:modelValue", {
        values: { ...next.values, ...(part.values ?? {}) },
        texts: { ...next.texts, ...(part.texts ?? {}) },
        ranges: { ...next.ranges, ...(part.ranges ?? {}) },
    });
}

function clear(id: string) {
    emit("update:modelValue", withoutFilter(props.modelValue, id));
}

function selected(id: string): string[] {
    return props.modelValue.values[id] ?? [];
}

function text(id: string): string {
    return props.modelValue.texts[id] ?? "";
}

function range(id: string) {
    return props.modelValue.ranges[id] ?? { from: null, to: null };
}

/** The chips a badge shows: the display labels of what is selected. */
function chips(b: Badge): string[] {
    if (b.control === "values") {
        return selected(b.id).map((value) => {
            const opt = b.options.find((o) => o.value === value);
            return opt?.label || opt?.value || value;
        });
    }
    if (b.control === "text") {
        const value = text(b.id).trim();
        return value ? [value] : [];
    }
    const { from, to } = range(b.id);
    if (from !== null && to !== null) return [from === to ? String(from) : `${from}–${to}`];
    if (from !== null) return [t("filters.range.fromShort", { value: from })];
    if (to !== null) return [t("filters.range.toShort", { value: to })];
    return [];
}

// --- Which badges are visible ---------------------------------------------

// Default arrangement: the whole row, unfolded by the toggle. Component-local
// on purpose — it is the state of a glance, not a setting somebody maintains,
// and a remembered one would quietly hand the next visitor a surface they did
// not open.
const expanded = ref(false);

// Compact arrangement: badges the user has revealed via "+" that carry no
// selection yet.
const revealed = ref<Set<string>>(new Set());

// The badge most recently added via "+", so it can mount with its menu already
// open — the user almost always wants to pick a value right away.
const justRevealed = ref<string | null>(null);

function shows(id: string): boolean {
    if (isFilterActive(props.modelValue, id)) return true;
    return props.compact ? revealed.value.has(id) : expanded.value;
}

/** Filters not currently shown — the "+" menu's add list. */
const addable = computed(() => badges.value.filter((b) => !shows(b.id)));

// The "+" add-menu is controlled so it can close itself the instant a filter is
// picked — otherwise it would linger over the badge whose menu we just opened.
const addMenuOpen = ref(false);
/** The "+" button, handed to its menu as the reference: under `<Tooltip>` the
 *  trigger anchors the tooltip (the nearest popper context wins), and a menu
 *  without an anchor opens off-screen. */
const addTrigger = useTemplateRef("addTrigger");
const addAnchor = computed(() => unrefElement(addTrigger) ?? undefined);

function reveal(id: string) {
    revealed.value = new Set(revealed.value).add(id);
    justRevealed.value = id;
    addMenuOpen.value = false;
}

/** Close the "+" menu and ask the composer to open its `#` reference menu. */
function pickReference() {
    addMenuOpen.value = false;
    emit("reference");
}
</script>

<template>
    <div v-if="compact || badges.length" class="flex flex-wrap items-center gap-1.5">
        <!-- Compact: leading "+" menu to reveal filters / reference documents.
             Under the TooltipTrigger the button anchors the tooltip, not the
             popover, so the menu gets the button as its `:reference` (as the
             group switcher does); without it the menu opened off-screen. -->
        <Popover v-if="compact" v-model:open="addMenuOpen">
            <Tooltip>
                <TooltipTrigger as-child>
                    <PopoverTrigger as-child>
                        <button
                            ref="addTrigger"
                            type="button"
                            class="inline-flex size-7 shrink-0 items-center justify-center rounded-full bg-muted/60 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                            :aria-label="t('agent.addFilterOrDoc')"
                        >
                            <Plus class="size-4" />
                        </button>
                    </PopoverTrigger>
                </TooltipTrigger>
                <TooltipContent v-if="!addMenuOpen">{{ t("agent.addFilterOrDoc") }}</TooltipContent>
            </Tooltip>
            <PopoverContent :reference="addAnchor" :side="menuPlacement" align="start" class="w-56 p-1">
                <p v-if="addable.length === 0" class="px-2 py-1.5 text-xs text-muted-foreground">
                    {{ t("agent.allFiltersShown") }}
                </p>
                <button
                    v-for="b in addable"
                    :key="b.id"
                    type="button"
                    class="flex w-full items-center rounded-sm px-2 py-1.5 text-left text-sm hover:bg-accent"
                    @click="reveal(b.id)"
                >
                    {{ b.label }}
                </button>
                <!-- Reference a document (#): opens the composer's mention menu. -->
                <div class="my-1 border-t" />
                <button
                    type="button"
                    class="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm hover:bg-accent"
                    @click="pickReference"
                >
                    <FileText class="size-4 shrink-0" />
                    <span class="flex-1">{{ t("agent.referenceDoc") }}</span>
                </button>
            </PopoverContent>
        </Popover>

        <!-- Default: the toggle that unfolds the rest of the row. Bare text, no
             pill — it is a way in to the controls, not one of them.

             It also SAYS WHAT THE ROW IS. Every badge behind it carries a name
             the DATA SET declares, and a declared name says what a fact is
             called, never that pressing it narrows the list — "Typ" and
             "Umfang" are the words a reader actually stumbles over. Folded, the
             row is that single word, so the one generic word here does the
             whole of the explaining and the hint below carries the mechanics. -->
        <Tooltip v-else>
            <TooltipTrigger as-child>
                <button
                    type="button"
                    class="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-full px-2 text-xs font-medium transition-colors outline-none focus-visible:ring-ring/50 focus-visible:ring-3"
                    :class="
                        expanded
                            ? 'bg-muted text-foreground'
                            : 'text-muted-foreground hover:bg-muted/60 hover:text-foreground'
                    "
                    :aria-expanded="expanded"
                    @click="expanded = !expanded"
                >
                    <ListFilter class="size-3.5 shrink-0" />
                    <span>{{ t("filters.toggle") }}</span>
                </button>
            </TooltipTrigger>
            <TooltipContent side="bottom" align="start" class="max-w-xs">
                <p>{{ expanded ? t("filters.toggleHide") : t("filters.toggleShow") }}</p>
                <p class="mt-1 leading-relaxed opacity-80">{{ t("filters.hint") }}</p>
            </TooltipContent>
        </Tooltip>


        <template v-for="b in badges" :key="b.id">
            <FilterBadge
                v-if="shows(b.id)"
                :label="b.label"
                :chips="chips(b)"
                :menu-placement="menuPlacement"
                :menu-class="b.control === 'values' ? undefined : 'w-64 p-0'"
                :default-open="justRevealed === b.id"
                @clear="clear(b.id)"
            >
                <!-- A closed list: pick from what the corpus holds. -->
                <MultiSelectMenu
                    v-if="b.control === 'values'"
                    :model-value="selected(b.id)"
                    :options="b.options"
                    :loading="loading"
                    @update:model-value="patch(b.id, { values: { [b.id]: $event } })"
                />
                <!-- Free text: a substring, because an exact match on a name
                     somebody typed into a document would find almost nothing. -->
                <TextFilterMenu
                    v-else-if="b.control === 'text'"
                    :model-value="text(b.id)"
                    :placeholder="t('filters.textPlaceholder', { field: b.label })"
                    @update:model-value="patch(b.id, { texts: { [b.id]: $event } })"
                />
                <!-- A comparable field: its two ends. -->
                <RangeMenu
                    v-else
                    :from="range(b.id).from"
                    :to="range(b.id).to"
                    :min="b.min"
                    :max="b.max"
                    @update:from="patch(b.id, { ranges: { [b.id]: { ...range(b.id), from: $event } } })"
                    @update:to="patch(b.id, { ranges: { [b.id]: { ...range(b.id), to: $event } } })"
                />
            </FilterBadge>
        </template>
    </div>
</template>
