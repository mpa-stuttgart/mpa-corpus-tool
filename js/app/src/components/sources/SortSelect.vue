<script setup lang="ts">
import { computed, onMounted } from "vue";
import { useI18n } from "vue-i18n";
import { ArrowDownWideNarrow } from "@lucide/vue";
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from "@/components/ui/select";
import { useFilters } from "@/composables/useFilters";
import {
    effectiveOrder,
    fieldOf,
    knownOrder,
    offeredOrders,
    type OrderKey,
    type SortOrder,
} from "@/lib/order";

const model = defineModel<OrderKey>({ required: true });
const props = defineProps<{ searching: boolean }>();
const { t, locale } = useI18n();
const { data, load } = useFilters();

onMounted(() => void load());

/**
 * Sort-order picker for the sources list.
 *
 * The list comes from the data set (`/api/filters`, `orders`): `name` and
 * `length` are the host's own, and the rest is one per sortable declared field
 * — so a department that states a revision can sort by it, and one that states
 * no year is not offered a "Datum" nothing fills. It was a five-key constant
 * in `lib/order`, two of whose entries were the MPA's `year` and `doc_type`
 * under names of their own.
 *
 * "relevance" (BM25) is only meaningful while a keyword query is present, so
 * it is offered only when searching. The displayed selection is the EFFECTIVE
 * order (relevance falls back to the state's default when listing), so what
 * the control shows always matches how the list is actually sorted.
 */
const options = computed<SortOrder[]>(() =>
    offeredOrders(data.value?.orders ?? [], props.searching),
);
const fallback = computed(() => data.value?.default_order ?? "name");
const shown = computed(() => {
    const order = effectiveOrder(model.value, props.searching, fallback.value);
    // A saved link outlives the graph it was made under, so its order may name
    // a field nobody declares any more. The server falls back; showing a key
    // this menu cannot label would be a blank row above a correctly sorted list.
    return knownOrder(order, data.value?.orders ?? [], props.searching)
        ? order
        : fallback.value;
});

/**
 * A host order is named by the interface catalogue, a field order by what the
 * data set CALLS it — the same word its badge above the list carries.
 *
 * A declaration may leave the name for this locale empty, and then the field
 * ID is the honest label: `sources.sort.field:revision` is not a key this
 * catalogue has, and asking for it would put the raw key in the menu.
 */
function label(order: SortOrder): string {
    const field = fieldOf(order.key);
    if (!field) return t(`sources.sort.${order.key}`);
    return order.name[locale.value] || order.name["en-US"] || order.name.de || field;
}

/** The accessible name: what the control is, and what it is set to. On a cold
 *  load the menu is not here yet, so there is a moment with only the former. */
const ariaLabel = computed(() => {
    const order = options.value.find((o) => o.key === shown.value);
    const what = t("sources.sort.label");
    return order ? `${what}: ${label(order)}` : what;
});
</script>

<template>
    <Select :model-value="shown" @update:model-value="model = $event as OrderKey">
        <!-- The label NAMES THE VALUE TOO. `role="combobox"` takes no name from
             its contents, so a bare "Sortierung" was the one thing a screen
             reader heard and the selected order the one thing it never did —
             and dropping the attribute leaves the control nameless. -->
        <SelectTrigger
            data-tour="sources.sort"
            size="sm"
            class="h-8 gap-1.5 text-xs"
            :aria-label="ariaLabel"
        >
            <ArrowDownWideNarrow class="size-3.5 text-muted-foreground" />
            <!-- The value alone ("Umfang", a field name) does not say what the
                 control does — the visible lead-in does. It also covers the
                 cold load, when the data set's menu is not here yet. -->
            <span class="text-muted-foreground">{{ t("sources.sort.label") }}:</span>
            <SelectValue placeholder="…" />
        </SelectTrigger>
        <SelectContent align="end">
            <SelectItem
                v-for="order in options"
                :key="order.key"
                :value="order.key"
                class="text-xs"
            >
                {{ label(order) }}
            </SelectItem>
        </SelectContent>
    </Select>
</template>
