<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronDown, ChevronUp, Plus, Trash2 } from "@lucide/vue";
import { Button, TooltipButton } from "../../ui/button";
import { Checkbox } from "../../ui/checkbox";
import { Input } from "../../ui/input";
import { Textarea } from "../../ui/textarea";
import { Select, SelectContent, SelectItem, SelectTrigger } from "../../ui/select";
import type { NodeParamSpec } from "../../stores/pipelines";

/**
 * A list-shaped parameter: a table of short cells.
 *
 * The router's rules, the regexes of an attribute step, a field mapping — all
 * of them are rows of a few named cells and differ only in their headings, so
 * the headings come from the schema (`NodeParamSpec.columns`) and nothing here
 * knows what a rule or a pattern IS. That is the same contract the rest of this
 * form follows: the registry describes, the editor renders.
 *
 * Until this existed, a `rules` parameter rendered as NOTHING — the form
 * skipped it — so `route.rule` was editable through the API and nowhere else.
 *
 * And until `cells` existed, every one of them rendered as a TEXT BOX, which
 * is the same mistake one level down: "does this field belong in the filter
 * bar" was answered by typing the word `yes`, and a comparison by typing `==`
 * and hoping. A boolean spelled by hand has no way to show its other answer
 * and every way to be spelled so it means nothing — `_FALSE` in
 * `mpa_corpus.fields` is the list of ways somebody wrote "no" that had to be
 * guessed at. The registry says which columns are a boolean and which are a
 * closed set (`nodes.LIST_CELLS`); this draws them, still without knowing what
 * a row means, so a table a plugin invents gets the same treatment.
 *
 * The free-text cells are monospace on purpose: every one of them is a regex,
 * an identifier or a field name, and in those the difference between `l` and
 * `1` decides what a step does. A `text` cell is the exception — it is a
 * sentence a model is asked with, written in words.
 */
const props = defineProps<{
    modelValue: unknown;
    columns: string[];
    cells?: NodeParamSpec["cells"];
    /** The parameter's name — the i18n keys for its headings hang off it, so
     *  `patterns.pattern` can read differently from `cleanup.pattern`. */
    param: string;
}>();

const emit = defineEmits<{ (e: "update:modelValue", rows: Record<string, unknown>[]): void }>();

const { t, te } = useI18n();

/** The empty option of a closed set, as a value a listbox can carry. reka's
 *  Select refuses `""` — an item with no value is how it says "nothing is
 *  selected" — and `display` has a legitimate empty answer: this field is
 *  filtered on and not shown. So the blank travels under a name inside the
 *  control and is written back out as the blank it is. */
const NONE = "__none__";

const rows = computed<Record<string, unknown>[]>(() => {
    const raw = props.modelValue;
    return Array.isArray(raw) ? (raw as Record<string, unknown>[]) : [];
});

function cell(column: string): { type: string; options: string[] } {
    return props.cells?.[column] ?? { type: "string", options: [] };
}

/** The heading of a column: the parameter's own wording where the catalogue
 *  has one, otherwise the generic one, otherwise the bare name — a plugin's
 *  invented column still gets a legible label. */
function heading(column: string): string {
    const own = `pipeline.inspector.rows.${props.param}.${column}`;
    if (te(own)) return t(own);
    const generic = `pipeline.inspector.rows.${column}`;
    return te(generic) ? t(generic) : column;
}

/** A boolean cell written either way: a checkbox writes `true`/`false`, a row
 *  saved before there was a checkbox says `yes`. Both have to read the same
 *  here for the same reason they do in `fields._flag` — an operator opening an
 *  old graph must see the answer that graph is actually running under. */
function checked(row: Record<string, unknown>, column: string): boolean {
    const raw = row[column];
    if (typeof raw === "boolean") return raw;
    return !["", "0", "false", "no", "nein", "off", "-"]
        .includes(String(raw ?? "").trim().toLowerCase());
}

function chosen(row: Record<string, unknown>, column: string): string {
    const raw = String(row[column] ?? "");
    return raw === "" ? NONE : raw;
}

function text(row: Record<string, unknown>, column: string): string {
    return String(row[column] ?? "");
}

function setCell(index: number, column: string, value: unknown): void {
    emit(
        "update:modelValue",
        rows.value.map((row, i) => (i === index ? { ...row, [column]: value } : row)),
    );
}

function addRow(): void {
    const empty: Record<string, unknown> = {};
    for (const column of props.columns) {
        empty[column] = cell(column).type === "bool" ? false : "";
    }
    emit("update:modelValue", [...rows.value, empty]);
}

function removeRow(index: number): void {
    emit(
        "update:modelValue",
        rows.value.filter((_, i) => i !== index),
    );
}

/** Rows are tried in order and the first value for a field wins, so the order
 *  is part of the meaning and has to be editable. */
function move(index: number, by: number): void {
    const next = [...rows.value];
    const target = index + by;
    if (target < 0 || target >= next.length) return;
    [next[index], next[target]] = [next[target], next[index]];
    emit("update:modelValue", next);
}
</script>

<template>
    <div class="grid gap-1.5">
        <div
            v-for="(row, i) in rows"
            :key="i"
            class="grid gap-1 rounded-[10px] border p-2"
        >
            <div v-for="column in columns" :key="column" class="grid gap-0.5">
                <span class="text-[10px] text-muted-foreground">{{ heading(column) }}</span>

                <!-- A yes/no answer, as a yes/no control. -->
                <Checkbox
                    v-if="cell(column).type === 'bool'"
                    :model-value="checked(row, column)"
                    class="mt-1 justify-self-start"
                    :aria-label="heading(column)"
                    @update:model-value="setCell(i, column, Boolean($event))"
                />

                <!-- A closed set. The identifiers are shown verbatim: they are
                     technical values, like a node's outcome ids, and the one
                     thing a person needs to see is which of them exist. -->
                <Select
                    v-else-if="cell(column).type === 'select'"
                    :model-value="chosen(row, column)"
                    @update:model-value="setCell(i, column, $event === NONE ? '' : String($event))"
                >
                    <SelectTrigger
                        size="sm"
                        class="w-full font-mono text-xs"
                        :aria-label="heading(column)"
                    >
                        <span class="truncate">
                            {{ text(row, column) || t("pipeline.inspector.rows.none") }}
                        </span>
                    </SelectTrigger>
                    <SelectContent>
                        <SelectItem
                            v-for="option in cell(column).options"
                            :key="option || NONE"
                            :value="option || NONE"
                            class="font-mono text-xs"
                        >
                            {{ option || t("pipeline.inspector.rows.none") }}
                        </SelectItem>
                    </SelectContent>
                </Select>

                <!-- A sentence, not an identifier — the one cell of these
                     tables written in words. -->
                <Textarea
                    v-else-if="cell(column).type === 'text'"
                    :model-value="text(row, column)"
                    rows="2"
                    class="text-xs leading-relaxed md:text-xs"
                    @update:model-value="setCell(i, column, String($event))"
                />

                <Input
                    v-else
                    :model-value="text(row, column)"
                    class="h-8 font-mono text-xs"
                    @update:model-value="setCell(i, column, String($event))"
                />
            </div>
            <div class="flex items-center justify-end gap-1 pt-0.5">
                <span class="mr-auto font-mono text-[10px] text-muted-foreground">
                    {{ i + 1 }}
                </span>
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    :disabled="i === 0"
                    :tooltip="t('pipeline.inspector.rows.up')"
                    @click="move(i, -1)"
                >
                    <ChevronUp class="size-4" />
                </TooltipButton>
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    :disabled="i === rows.length - 1"
                    :tooltip="t('pipeline.inspector.rows.down')"
                    @click="move(i, 1)"
                >
                    <ChevronDown class="size-4" />
                </TooltipButton>
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    :tooltip="t('pipeline.inspector.rows.remove')"
                    @click="removeRow(i)"
                >
                    <Trash2 class="size-4" />
                </TooltipButton>
            </div>
        </div>
        <Button size="sm" variant="outline" @click="addRow">
            <Plus class="size-4" />
            {{ t("pipeline.inspector.rows.add") }}
        </Button>
    </div>
</template>
