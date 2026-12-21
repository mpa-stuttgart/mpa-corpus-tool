<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { Ban, ChevronDown, X } from "@lucide/vue";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
    NumberField,
    NumberFieldContent,
    NumberFieldDecrement,
    NumberFieldIncrement,
    NumberFieldInput,
} from "@/components/ui/number-field";
import { Checkbox } from "@/components/ui/checkbox";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { ScrollArea } from "@/components/ui/scroll-area";
import { TooltipHint } from "@/components/ui/tooltip";
import { getField, labelOf, type Registry } from "@/lib/query/registry";
import { DATE_PRESETS } from "@/lib/query/dates";
import {
    CONFIRM_DELETE_CLAUSES,
    modeApplies,
    removeNode,
    setFilterOp,
    setFilterValues,
    setRowOperator,
    setTextMode,
    setTextTerm,
    toggleNegation,
    type BlockItem,
} from "@/lib/query/edit";
import type {
    FilterNode,
    FilterOp,
    FilterValueNode,
    NodeOp,
    QueryNode,
    TextMode,
    TextNode,
    TextScope,
} from "@/lib/query/types";

/**
 * One block of the advanced search field (docs/develop/query-language.md §7.2, §7.3).
 *
 * A block is never partially editable inline: it deletes as a whole, and every
 * change goes through the popover this component opens. The popover writes
 * LIVE — no OK button — by emitting a rebuilt AST root; the field re-serializes
 * and re-parses it, which is what keeps blocks, query string and URL in step.
 *
 * The component is recursive: a group block renders the blocks inside it and
 * passes their edits up unchanged.
 */
const props = defineProps<{
    item: BlockItem;
    /** The whole tree — every edit returns a new one of these. */
    root: QueryNode | null;
    registry: Registry;
}>();

const emit = defineEmits<{ update: [root: QueryNode | null] }>();

const { t, locale } = useI18n();

const open = ref(false);
/** A group with more than two clauses asks before it takes them all (§7.2). */
const confirmingDelete = ref(false);
/** A summary block (nesting past the display cap) expands in place on click. */
const expanded = ref(false);

const filterNode = computed<FilterNode | null>(() =>
    props.item.type === "clause" && props.item.node.kind === "filter" ? props.item.node : null,
);
const textNode = computed<TextNode | null>(() =>
    props.item.type === "clause" && props.item.node.kind === "text" ? props.item.node : null,
);
const field = computed(() =>
    filterNode.value ? getField(props.registry, filterNode.value.field) : null,
);

const fieldLabel = computed(() =>
    field.value ? labelOf(field.value, t, String(locale.value)) : (filterNode.value?.field ?? ""),
);

/** The block's caption: `label: value` for filters, the term for text (§7.1). */
const caption = computed(() => {
    const filter = filterNode.value;
    if (filter) {
        if (filter.op === "exists") return t("query.block.exists", { field: fieldLabel.value });
        const values = filter.values.map((v) => v.label || String(v.value ?? v.raw));
        if (filter.op === "..") {
            return `${fieldLabel.value}: ${values[0] ?? ""} – ${values[1] ?? ""}`;
        }
        const prefixes: Partial<Record<NodeOp, string>> = {
            ":>": "> ",
            ":>=": "≥ ",
            ":<": "< ",
            ":<=": "≤ ",
        };
        const prefix = prefixes[filter.op] ?? "";
        return `${fieldLabel.value}: ${prefix}${values.join(", ")}`;
    }
    const node = textNode.value;
    if (!node) return "";
    const term = node.mode === "regex" ? `/${node.value}/` : node.value;
    return node.scope ? `${t(`query.scope.${node.scope}`)}: ${term}` : term;
});

/** Small mode indicator on a text block (phrase / exact / wildcard / fuzzy). */
const textModeLabel = computed(() => {
    const mode = textNode.value?.mode;
    if (!mode || mode === "analyzed") return "";
    return t(`query.mode.${mode}.short`);
});

const removeLabel = computed(() =>
    props.item.type === "clause" && filterNode.value
        ? t("query.block.removeFilter")
        : t("query.block.remove"),
);

function apply(next: QueryNode | null) {
    emit("update", next);
}

function remove() {
    if (props.item.type !== "clause" && props.item.clauses > CONFIRM_DELETE_CLAUSES
        && !confirmingDelete.value) {
        confirmingDelete.value = true;
        return;
    }
    confirmingDelete.value = false;
    open.value = false;
    apply(removeNode(props.root, props.item.owner));
}

function negate() {
    apply(toggleNegation(props.root, props.item.owner));
}

// --- value editors -----------------------------------------------------------

const needle = ref("");

const options = computed(() => {
    const all = field.value?.values ?? [];
    const q = needle.value.trim().toLowerCase();
    if (!q) return all;
    return all.filter(
        (o) => o.value.toLowerCase().includes(q) || o.label.toLowerCase().includes(q),
    );
});

const selected = computed(() => new Set(filterNode.value?.values.map((v) => String(v.value)) ?? []));

function setValues(values: Array<{ value: string; label?: string }>, op?: NodeOp) {
    const filter = filterNode.value;
    if (!filter) return;
    apply(
        setFilterValues(
            props.root,
            filter,
            values.map((v) => ({ raw: v.value, value: v.value, label: v.label })),
            op ?? (filter.op === "exists" ? ":" : filter.op),
        ),
    );
}

function toggleValue(value: string, label: string) {
    const filter = filterNode.value;
    if (!filter) return;
    const kept = filter.values.filter((v) => String(v.value) !== value);
    // Multi-value means OR — ticking a third option widens the clause, it never
    // ANDs (§3.2), and the header above the list says so.
    const next = kept.length === filter.values.length
        ? [...(field.value?.multi ? filter.values : []), { raw: value, value, label }]
        : kept;
    apply(setFilterValues(props.root, filter, next));
}

function pickSingle(value: string, label: string) {
    setValues([{ value, label }]);
}

/** The one chosen value of a single-choice field, for the radio group. */
const single = computed(() => [...selected.value][0] ?? "");

function pickRadio(value: unknown): void {
    const option = options.value.find((o) => o.value === String(value));
    if (option) pickSingle(option.value, option.label);
}

/** Number/date operator row — one clause, one operator (§7.3). */
const OPS: Array<{ op: FilterOp; key: string }> = [
    { op: ":", key: "eq" },
    { op: ":>", key: "gt" },
    { op: ":>=", key: "ge" },
    { op: ":<", key: "lt" },
    { op: ":<=", key: "le" },
    { op: "..", key: "between" },
];

const availableOps = computed(() => OPS.filter((o) => field.value?.operators.includes(o.op)));

/**
 * A number this clause can be edited from. The editor writes LIVE, so every
 * intermediate state is serialized and parsed again — and a clause without a
 * usable number has no spelling that survives that trip: `jahr:2010..` reads
 * back as `jahr:>=2010`, `jahr:` as the search word "jahr". So an operator
 * switch fills what it needs instead of leaving a half-written clause behind.
 */
function seedValue(): FilterValueNode | null {
    const existing = filterNode.value?.values.find((v) => v.value !== null && v.value !== "");
    if (existing) return { ...existing };
    // Nothing to start from — the clause is in the "has any value" state.
    const spec = field.value;
    if (!spec) return null;
    if (spec.type === "number") {
        // The corpus bounds from /api/filters are the only meaningful default.
        const seed = spec.min ?? spec.max ?? 0;
        return { raw: String(seed), value: seed };
    }
    if (spec.type === "date") {
        const token = DATE_PRESETS[0].token;
        return { raw: token, value: token };
    }
    const option = spec.values?.[0];
    if (option) return { raw: option.value, value: option.value, label: option.label };
    // A free-text field (customer) has no option list: an empty value keeps the
    // block alive with its input ready, which beats deleting it under the click.
    return spec.type === "text" ? { raw: "", value: "" } : null;
}

function setOp(op: FilterOp) {
    const filter = filterNode.value;
    if (!filter) return;
    apply(setFilterOp(props.root, filter, op, seedValue));
}

/**
 * Never group the digits: a year is 2010, not 2.010, and the value has to
 * survive re-parsing as the plain token it is written as.
 */
const NUMBER_FORMAT: Intl.NumberFormatOptions = { useGrouping: false };

/** The typed value of a slot, or undefined for "empty" (the field shows blank). */
function numberValue(index: number): number | undefined {
    const value = filterNode.value?.values[index]?.value;
    return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function setNumber(index: number, next: number | undefined) {
    const filter = filterNode.value;
    if (!filter) return;
    const values = [...filter.values];
    const value = typeof next === "number" && Number.isFinite(next) ? next : null;
    values[index] = { raw: value === null ? "" : String(value), value };
    apply(setFilterValues(props.root, filter, values));
}

/** A `text` filter field (customer) — a substring, not a picker. */
function setTextValue(value: string) {
    const filter = filterNode.value;
    if (!filter) return;
    const trimmed = value.trim();
    // An empty value would drop the clause mid-typing and close the editor;
    // keep it until the user removes the block on purpose.
    apply(setFilterValues(props.root, filter, [{ raw: value, value: trimmed || null }], ":"));
}

/** Date presets write the RELATIVE token, never the resolved date (§7.3). */
function setDateToken(index: number, token: string) {
    const filter = filterNode.value;
    if (!filter) return;
    const values = [...filter.values];
    values[index] = { raw: token, value: token };
    apply(setFilterValues(props.root, filter, values));
}

const TEXT_MODES: TextMode[] = ["analyzed", "phrase", "exact", "wildcard", "fuzzy", "regex"];

/** Where the term is searched — the third button is "everywhere" (no scope). */
const SCOPES: Array<TextScope | null> = [null, "content", "title"];

/**
 * The mode row. A mode the value cannot carry is offered as disabled rather
 * than silently ignored — see {@link modeApplies}.
 */
function modeUsable(mode: TextMode): boolean {
    return modeApplies(textNode.value?.value ?? "", mode);
}

function setMode(mode: TextMode) {
    const node = textNode.value;
    if (!node) return;
    apply(setTextMode(props.root, node, mode));
}

function setScope(scope: TextScope | null) {
    const node = textNode.value;
    if (!node) return;
    apply(setTextTerm(props.root, node, { scope: scope ?? undefined }));
}

function setText(value: string) {
    const node = textNode.value;
    if (!node) return;
    apply(setTextTerm(props.root, node, { value }));
}

function toggleExists() {
    const filter = filterNode.value;
    if (!filter) return;
    if (filter.op !== "exists") {
        apply(setFilterValues(props.root, filter, [], "exists"));
        return;
    }
    // Leaving "has any value" needs a value to leave TO — an empty clause would
    // filter nothing and `setFilterValues` would drop the block entirely, which
    // reads as "the button deleted my filter".
    const seed = seedValue();
    apply(setFilterValues(props.root, filter, seed ? [seed] : [], ":"));
}

/** Group blocks: the operator element between their children (§7.4). */
function flipGroupOperator(node: QueryNode | null, op: "and" | "or") {
    if (!node) return;
    apply(setRowOperator(props.root, node, op));
}

const CHIP =
    "inline-flex h-7 max-w-full items-center gap-1 rounded-full border px-2.5 text-xs font-medium transition-colors outline-none focus-visible:ring-3 focus-visible:ring-ring/50";
const FILTER_CHIP = "border-primary/40 bg-primary/10 text-foreground hover:bg-primary/15";
const TEXT_CHIP = "border-border bg-muted/60 text-foreground hover:bg-muted";
</script>

<template>
    <!-- Group: a bordered block holding its own row of blocks -->
    <div
        v-if="item.type === 'group'"
        class="inline-flex max-w-full items-center gap-1 rounded-md border border-dashed px-1.5 py-1"
        :class="item.negated ? 'border-destructive/50' : 'border-border'"
    >
        <Ban v-if="item.negated" class="size-3 shrink-0 text-destructive" />
        <template v-for="(child, index) in item.row.items" :key="index">
            <TooltipHint v-if="index > 0" :text="t('query.op.toggle')">
                <button
                    type="button"
                    class="shrink-0 rounded px-1 text-[11px] font-semibold uppercase text-muted-foreground hover:bg-accent hover:text-foreground"
                    @click="flipGroupOperator(item.row.node, item.row.op === 'and' ? 'or' : 'and')"
                >
                    {{ t(`query.op.${item.row.op}`) }}
                </button>
            </TooltipHint>
            <QueryBlock
                :item="child"
                :root="root"
                :registry="registry"
                @update="apply"
            />
        </template>
        <TooltipHint
            :text="confirmingDelete ? t('query.block.confirmGroup', { count: item.clauses }) : t('query.block.remove')"
        >
            <button
                type="button"
                class="shrink-0 rounded-full p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
                :aria-label="t('query.block.remove')"
                @click="remove"
            >
                <X class="size-3" />
            </button>
        </TooltipHint>
    </div>

    <!-- Collapsed group beyond the nesting cap: "( n Bedingungen )" -->
    <button
        v-else-if="item.type === 'summary' && !expanded"
        type="button"
        :class="[CHIP, TEXT_CHIP]"
        @click="expanded = true"
    >
        {{ t("query.block.summary", { count: item.clauses }) }}
    </button>
    <div
        v-else-if="item.type === 'summary'"
        class="inline-flex items-center gap-1 rounded-md border border-dashed px-1.5 py-1"
    >
        <span class="text-[11px] text-muted-foreground">
            {{ t("query.block.summary", { count: item.clauses }) }}
        </span>
        <button
            type="button"
            class="rounded-full p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
            :aria-label="t('query.block.remove')"
            @click="remove"
        >
            <X class="size-3" />
        </button>
    </div>

    <!-- Clause: chip plus value editor -->
    <span v-else class="inline-flex max-w-full items-center">
        <Popover v-model:open="open">
            <PopoverTrigger as-child>
                <button
                    type="button"
                    :class="[
                        CHIP,
                        filterNode ? FILTER_CHIP : TEXT_CHIP,
                        'min-w-0 rounded-r-none border-r-0',
                    ]"
                    :aria-label="caption"
                >
                    <Ban v-if="item.negated" class="size-3 shrink-0 text-destructive" />
                    <span class="min-w-0 flex-1 truncate">{{ caption }}</span>
                    <span
                        v-if="textModeLabel"
                        class="shrink-0 rounded bg-background/70 px-1 text-[10px] uppercase text-muted-foreground"
                    >
                        {{ textModeLabel }}
                    </span>
                    <ChevronDown class="size-3 shrink-0 opacity-60" />
                </button>
            </PopoverTrigger>

            <PopoverContent side="bottom" align="start" class="w-72 p-0">
                <!-- enum / ref -->
                <div v-if="field && (field.type === 'enum' || field.type === 'ref')">
                    <p class="border-b px-3 py-2 text-xs text-muted-foreground">
                        {{ field.multi ? t("query.editor.anyOf") : t("query.editor.oneOf") }}
                    </p>
                    <div v-if="(field.values?.length ?? 0) > 8" class="border-b p-2">
                        <Input
                            v-model="needle"
                            type="text"
                            class="h-8"
                            :placeholder="t('filters.filterValues')"
                            autocomplete="off"
                        />
                    </div>
                    <div v-if="field.multi" class="flex gap-2 border-b px-3 py-1.5 text-xs">
                        <button
                            type="button"
                            class="text-muted-foreground hover:text-foreground"
                            @click="setValues(options.map((o) => ({ value: o.value, label: o.label })))"
                        >
                            {{ t("query.editor.all") }}
                        </button>
                        <button
                            type="button"
                            class="text-muted-foreground hover:text-foreground"
                            @click="setValues([])"
                        >
                            {{ t("query.editor.none") }}
                        </button>
                    </div>
                    <p
                        v-if="options.length === 0"
                        class="px-3 py-6 text-center text-xs text-muted-foreground"
                    >
                        {{ t("filters.noValues") }}
                    </p>
                    <ScrollArea v-else class="h-56">
                        <ul v-if="field.multi" class="p-1">
                            <li v-for="option in options" :key="option.value">
                                <label
                                    class="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm hover:bg-accent"
                                >
                                    <Checkbox
                                        :model-value="selected.has(option.value)"
                                        @update:model-value="toggleValue(option.value, option.label)"
                                    />
                                    <TooltipHint :text="option.label">
                                        <span class="min-w-0 flex-1 truncate">
                                            {{ option.label }}
                                        </span>
                                    </TooltipHint>
                                </label>
                            </li>
                        </ul>
                        <!-- One of many: a real radio group, so the arrow keys
                             walk it as one and the dot is drawn by the
                             application. The row carries the click itself —
                             a `label` around it would point at nothing, because
                             the control below is a button and not an input. -->
                        <RadioGroup
                            v-else
                            as="ul"
                            class="gap-0 p-1"
                            :model-value="single"
                            @update:model-value="pickRadio"
                        >
                            <li
                                v-for="option in options"
                                :key="option.value"
                                class="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm hover:bg-accent"
                                @click="pickSingle(option.value, option.label)"
                            >
                                <RadioGroupItem :value="option.value" />
                                <TooltipHint :text="option.label">
                                    <span class="min-w-0 flex-1 truncate">
                                        {{ option.label }}
                                    </span>
                                </TooltipHint>
                            </li>
                        </RadioGroup>
                    </ScrollArea>
                </div>

                <!-- boolean -->
                <div v-else-if="field && field.type === 'boolean'" class="p-2">
                    <div class="flex gap-1">
                        <Button
                            v-for="option in [
                                { value: 'true', label: t('query.editor.true') },
                                { value: 'false', label: t('query.editor.false') },
                            ]"
                            :key="option.value"
                            type="button"
                            size="sm"
                            :variant="selected.has(option.value) ? 'default' : 'outline'"
                            class="flex-1"
                            @click="pickSingle(option.value, option.label)"
                        >
                            {{ option.label }}
                        </Button>
                    </div>
                </div>

                <!-- text filter field (customer): one plain input, one operator -->
                <div v-else-if="field && field.type === 'text'" class="space-y-2 p-2">
                    <Input
                        :model-value="String(filterNode?.values[0]?.value ?? '')"
                        type="text"
                        class="h-8"
                        autocomplete="off"
                        @update:model-value="setTextValue(String($event))"
                    />
                    <p v-if="field.hintKey" class="px-0.5 text-[11px] leading-snug text-muted-foreground">
                        {{ t(field.hintKey) }}
                    </p>
                </div>

                <!-- number / date: operator row plus one or two value inputs -->
                <div v-else-if="field && (field.type === 'number' || field.type === 'date')" class="space-y-2 p-2">
                    <div class="flex flex-wrap gap-1">
                        <Button
                            v-for="option in availableOps"
                            :key="option.op"
                            type="button"
                            size="sm"
                            :variant="filterNode?.op === option.op ? 'default' : 'outline'"
                            class="h-7 px-2 text-xs"
                            @click="setOp(option.op)"
                        >
                            {{ t(`query.editor.op.${option.key}`) }}
                        </Button>
                    </div>

                    <template v-if="field.type === 'number'">
                        <div class="flex items-center gap-2">
                            <NumberField
                                :model-value="numberValue(0)"
                                :format-options="NUMBER_FORMAT"
                                class="min-w-0 flex-1"
                                @update:model-value="setNumber(0, $event)"
                            >
                                <NumberFieldContent>
                                    <NumberFieldDecrement />
                                    <NumberFieldInput />
                                    <NumberFieldIncrement />
                                </NumberFieldContent>
                            </NumberField>
                            <template v-if="filterNode?.op === '..'">
                                <span class="shrink-0 text-xs text-muted-foreground">–</span>
                                <NumberField
                                    :model-value="numberValue(1)"
                                    :format-options="NUMBER_FORMAT"
                                    class="min-w-0 flex-1"
                                    @update:model-value="setNumber(1, $event)"
                                >
                                    <NumberFieldContent>
                                        <NumberFieldDecrement />
                                        <NumberFieldInput />
                                        <NumberFieldIncrement />
                                    </NumberFieldContent>
                                </NumberField>
                            </template>
                        </div>
                    </template>

                    <template v-else>
                        <div class="flex flex-wrap gap-1">
                            <Button
                                v-for="preset in DATE_PRESETS"
                                :key="preset.token"
                                type="button"
                                size="sm"
                                variant="outline"
                                class="h-7 px-2 text-xs"
                                @click="setDateToken(0, preset.token)"
                            >
                                {{ t(preset.labelKey) }}
                            </Button>
                        </div>
                        <Input
                            :model-value="filterNode?.values[0]?.raw ?? ''"
                            type="date"
                            class="h-8"
                            @update:model-value="setDateToken(0, String($event))"
                        />
                        <Input
                            v-if="filterNode?.op === '..'"
                            :model-value="filterNode?.values[1]?.raw ?? ''"
                            type="date"
                            class="h-8"
                            @update:model-value="setDateToken(1, String($event))"
                        />
                    </template>
                </div>

                <!-- text clause: value, where it is searched, and how (§7.3) -->
                <div v-else-if="textNode" class="space-y-2 p-2">
                    <Input
                        :model-value="textNode.value"
                        type="text"
                        class="h-8 font-mono"
                        autocomplete="off"
                        spellcheck="false"
                        @update:model-value="setText(String($event))"
                    />
                    <p class="px-0.5 text-[11px] uppercase tracking-wide text-muted-foreground">
                        {{ t("query.editor.scope") }}
                    </p>
                    <div class="flex flex-wrap gap-1">
                        <Button
                            v-for="scope in SCOPES"
                            :key="scope ?? 'any'"
                            type="button"
                            size="sm"
                            :variant="(textNode.scope ?? null) === scope ? 'default' : 'outline'"
                            class="h-7 px-2 text-xs"
                            @click="setScope(scope)"
                        >
                            {{ scope ? t(`query.scope.${scope}`) : t("query.scope.any") }}
                        </Button>
                    </div>
                    <p class="px-0.5 text-[11px] uppercase tracking-wide text-muted-foreground">
                        {{ t("query.editor.matchMode") }}
                    </p>
                    <div class="flex flex-wrap gap-1">
                        <TooltipHint
                            v-for="mode in TEXT_MODES"
                            :key="mode"
                            :text="modeUsable(mode) ? t(`query.mode.${mode}.help`) : t('query.mode.needsOneWord')"
                        >
                            <Button
                                type="button"
                                size="sm"
                                :variant="textNode.mode === mode ? 'default' : 'outline'"
                                class="h-7 px-2 text-xs"
                                :disabled="!modeUsable(mode)"
                                @click="setMode(mode)"
                            >
                                {{ t(`query.mode.${mode}.label`) }}
                            </Button>
                        </TooltipHint>
                    </div>
                    <p class="px-0.5 text-[11px] leading-snug text-muted-foreground">
                        {{ t(`query.mode.${textNode.mode}.help`) }}
                    </p>
                </div>

                <!-- Every popover: negate, has-any-value, remove (§7.3).
                     Wrapping, not squeezing: the labels are translated, so no
                     fixed width holds for every language. -->
                <div class="flex flex-wrap items-center gap-1 border-t p-2">
                    <div class="flex flex-wrap gap-1">
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            class="h-7 px-2 text-xs"
                            :disabled="field?.negatable === false"
                            @click="negate"
                        >
                            {{ item.negated ? t("query.editor.unnegate") : t("query.editor.negate") }}
                        </Button>
                        <Button
                            v-if="field && field.nullable !== false"
                            type="button"
                            size="sm"
                            variant="ghost"
                            class="h-7 px-2 text-xs"
                            @click="toggleExists"
                        >
                            {{
                                filterNode?.op === "exists"
                                    ? t("query.editor.anyValueOff")
                                    : t("query.editor.anyValue")
                            }}
                        </Button>
                    </div>
                    <TooltipHint :text="removeLabel">
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            class="ml-auto h-7 px-2 text-xs text-destructive hover:text-destructive"
                            :aria-label="removeLabel"
                            @click="remove"
                        >
                            {{ t("query.block.remove") }}
                        </Button>
                    </TooltipHint>
                </div>
            </PopoverContent>
        </Popover>

        <!-- The × deletes the whole block, never part of it (§7.2) -->
        <button
            type="button"
            :class="[
                CHIP,
                filterNode ? FILTER_CHIP : TEXT_CHIP,
                'shrink-0 rounded-l-none px-1.5',
            ]"
            :aria-label="removeLabel"
            @click="remove"
        >
            <X class="size-3" />
        </button>
    </span>
</template>
