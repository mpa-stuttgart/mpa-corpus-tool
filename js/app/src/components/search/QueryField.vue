<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { CircleQuestionMark, PenLine, Search } from "@lucide/vue";
import QueryBlock from "./QueryBlock.vue";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipHint, TooltipTrigger } from "@/components/ui/tooltip";
import { ScrollThumb } from "@/components/ui/scroll-area";
import { serialize } from "@/lib/query/serialize";
import {
    extendSelection,
    pendingOperator,
    removeNode,
    selectedQuery,
    selectionCover,
    selectionRange,
    setRowOperator,
    spaceAction,
    toBlocks,
    type BlockSelection,
} from "@/lib/query/edit";
import { getField, type Registry } from "@/lib/query/registry";
import { moveActive, suggest, type Suggestion } from "@/lib/query/suggest";
import type { Ast, QueryNode } from "@/lib/query/types";

/**
 * The advanced search field (docs/develop/query-language.md §7.1–§7.5): a flex container that looks
 * like one input, the parsed clauses as blocks, and ONE real `<input>` at the
 * end where all typing happens.
 *
 * Deliberately not `contenteditable` — that fights IME input, mobile keyboards,
 * undo history and paste. The blocks are plain elements rendered from the AST;
 * the trailing input holds only the fragment being typed.
 *
 * The query string stays the single source of truth: an edit rebuilds the AST,
 * re-serializes it and hands the new string up, where it is parsed again.
 */
const props = defineProps<{
    modelValue: string;
    ast: Ast;
    registry: Registry;
    placeholder?: string;
}>();

const emit = defineEmits<{
    "update:modelValue": [value: string];
    /** Enter in the trailing input — the search itself runs continuously. */
    submit: [];
    /** The "?" affordance: open the cheat sheet (§7.7). */
    help: [];
}>();

const { t, locale } = useI18n();

/** The UI language decides how field heads and keywords are spelled. */
const lang = computed(() => String(locale.value));

const draft = ref("");
const inputEl = ref<HTMLInputElement | null>(null);
const rawMode = ref(false);
const rawText = ref("");
const rawBox = ref<HTMLTextAreaElement | null>(null);
/** Which block a Backspace has selected (the second one deletes it, §7.2). */
const armedIndex = ref<number | null>(null);

const row = computed(() => toBlocks(props.ast.root));

/** The connective typed last, still waiting for its next block (§7.1). */
const pending = computed(() => pendingOperator(props.modelValue, props.ast.diagnostics));

function write(root: QueryNode | null) {
    armedIndex.value = null;
    selection.value = null;
    emit("update:modelValue", serialize(root, props.registry, lang.value));
}

/** Append the typed fragment to the query string — the completion event of §7.1. */
function commitDraft() {
    const fragment = draft.value.trim();
    if (!fragment) return;
    const base = props.modelValue.trim();
    draft.value = "";
    emit("update:modelValue", base ? `${base} ${fragment}` : fragment);
}

// --- selection & clipboard ----------------------------------------------------

/**
 * The field selects blocks itself instead of letting the browser do it. A DOM
 * selection cannot do this job: it stops at the `<input>` that holds the draft,
 * it will not start on a button, and it highlights the LABELS of the blocks —
 * which is neither the query nor anything that can be pasted back. So the
 * selection is state here, drawn by the blocks and read by the clipboard.
 */
const selection = ref<BlockSelection | null>(null);
const selectedRange = computed(() => selectionRange(selection.value));

function isSelected(index: number): boolean {
    const range = selectedRange.value;
    return Boolean(range && index >= range[0] && index <= range[1]);
}

/**
 * Dragging is watched on the FIELD, not on the blocks: a drag hardly ever starts
 * on one. The trailing input is `flex-1` and fills the whole rest of the row, so
 * pressing down in what looks like empty space presses down on the input — and
 * the gaps, the search icon and the operator elements are no blocks either. A
 * drag therefore takes its anchor from the first block it reaches.
 */
let dragAnchor = -1;
/** Whether the drag has left the block it started on — a click must stay a click. */
let dragMoved = false;
let dragging = false;
/** Set when a drag ends having selected something; swallows the click after it. */
let swallowClick = false;

/** The block under the pointer, from the element the event actually hit. */
function blockIndexAt(target: EventTarget | null): number | null {
    const el = (target as Element | null)?.closest?.("[data-block]");
    if (!el) return null;
    const index = Number((el as HTMLElement).dataset.block);
    return Number.isInteger(index) ? index : null;
}

function onFieldMouseDown(event: MouseEvent) {
    if (event.button !== 0) return;
    // No preventDefault: the caret in the input and a block's popover both still
    // have to work — a press that never moves must stay an ordinary click.
    dragAnchor = blockIndexAt(event.target) ?? -1;
    dragMoved = false;
    dragging = true;
    swallowClick = false;
    selection.value = null;
}

function onFieldMouseMove(event: MouseEvent) {
    // `buttons` rather than the flag alone: a mouseup outside the window is
    // never delivered, and a stale drag would select on plain hovering.
    if (!dragging || event.buttons !== 1) return;
    const index = blockIndexAt(event.target);
    if (index === null) return;
    if (dragAnchor < 0) dragAnchor = index;
    if (!dragMoved && index === dragAnchor) return;
    dragMoved = true;
    selection.value = { anchor: dragAnchor, focus: index };
}

function endDrag() {
    if (dragging && selection.value) {
        // The mousedown left the caret on a block's button, and Ctrl+C is read
        // where the caret is — so a drag that selected something hands it back.
        inputEl.value?.focus();
        swallowClick = true;
    }
    dragging = false;
    dragAnchor = -1;
    dragMoved = false;
}

/** The click that ends a selecting drag must not also open a block's popover. */
function onFieldClickCapture(event: MouseEvent) {
    if (!swallowClick) return;
    swallowClick = false;
    event.stopPropagation();
    event.preventDefault();
}

onMounted(() => window.addEventListener("mouseup", endDrag));
onBeforeUnmount(() => window.removeEventListener("mouseup", endDrag));

/**
 * The query text behind the current selection, or null when the browser should
 * copy by itself — a selection inside the trailing input is ordinary text.
 */
function selectionSource(): string | null {
    const input = inputEl.value;
    if (input && document.activeElement === input && input.selectionStart !== input.selectionEnd) {
        return null;
    }
    if (!selection.value) return null;
    const covered = selectionCover(selection.value, row.value.items.length);
    return selectedQuery(props.modelValue, row.value.items, covered) || null;
}

async function toClipboard(text: string) {
    try {
        await navigator.clipboard.writeText(text);
    } catch {
        // No async clipboard on an insecure origin — the old way works there.
        const helper = document.createElement("textarea");
        helper.value = text;
        helper.setAttribute("aria-hidden", "true");
        helper.style.position = "fixed";
        helper.style.opacity = "0";
        document.body.appendChild(helper);
        helper.select();
        document.execCommand("copy");
        helper.remove();
        inputEl.value?.focus();
    }
}

/** Ctrl+C with the caret in the field but nothing of the draft selected. */
function copyFromField(): boolean {
    const text = selectionSource();
    if (!text) return false;
    void toClipboard(text);
    return true;
}

/**
 * Ctrl+A in the empty input takes the whole field, not the empty draft — the
 * field looks like one input, so the shortcut that means "everything" has to
 * take everything. What is copied afterwards is the query string.
 */
function selectWholeField() {
    if (!row.value.items.length) return;
    selection.value = { anchor: 0, focus: row.value.items.length - 1 };
}

/** Deleting a selection is what the selection promises — one edit, all blocks. */
function deleteSelection() {
    const range = selectedRange.value;
    if (!range) return;
    let root = props.ast.root;
    // Nodes are addressed by identity and the untouched ones keep it across a
    // rebuild, so the later blocks are still findable after the first is gone.
    for (let index = range[0]; index <= range[1]; index += 1) {
        root = removeNode(root, row.value.items[index].owner);
    }
    write(root);
}

// --- suggestions (§7.5) -------------------------------------------------------

const suggestions = computed<Suggestion[]>(() =>
    suggest(draft.value, {
        registry: props.registry,
        locale: lang.value,
        t,
        hasClauses: Boolean(props.ast.root),
    }),
);

/**
 * Whether the list is open is not stored — it follows the draft, and only a
 * deliberate dismissal (Escape, or a suggestion that is already complete) puts
 * it away until the next keystroke.
 *
 * It WAS stored, in a ref that a `watch(draft)` reset on every change. That
 * watcher ran after `accept` had made its decision and overwrote it: the row
 * just accepted stayed on screen, still matching the value it had inserted, and
 * clicking it a second time looked like a click that did nothing.
 */
const dismissed = ref(false);
const dropdownOpen = computed(
    () => !dismissed.value && draft.value.trim().length > 0 && suggestions.value.length > 0,
);
const activeIndex = ref(-1);

/** Typing — as opposed to an insertion — always brings the list back. */
function onInput() {
    dismissed.value = false;
    activeIndex.value = -1;
    armedIndex.value = null;
    selection.value = null;
}

function accept(index: number) {
    const suggestion = suggestions.value[index];
    if (!suggestion) return;
    draft.value = suggestion.insert;
    dismissed.value = false;
    activeIndex.value = -1;
    // An accepted suggestion that is complete is closed into a block right away
    // — the same event a typed space triggers, decided by the same rule. A head
    // (`typ:`) or a comparison (`jahr:>`) is still waiting for its value and
    // stays in the input, with the list up for what comes next.
    if (spaceAction(suggestion.insert, props.registry) === "commit") commitDraft();
    nextTick(() => inputEl.value?.focus());
}

/*
 * The keydown handling is a chain of steps, tried in order. Each step returns
 * true when it has dealt with the key, which ends the chain.
 */

/** Ctrl/Cmd+C, +X and +A over the blocks. */
function onShortcutKey(event: KeyboardEvent): boolean {
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return false;
    const key = event.key.toLowerCase();
    if (key === "c" && copyFromField()) {
        event.preventDefault();
        return true;
    }
    // Cut is copy plus delete, and only over the blocks: with a selection
    // inside the draft `copyFromField` declines and the input cuts its own
    // text, the way it does everywhere else.
    if (key === "x" && selection.value && copyFromField()) {
        event.preventDefault();
        deleteSelection();
        return true;
    }
    if (key === "a" && !draft.value) {
        event.preventDefault();
        selectWholeField();
        return true;
    }
    return false;
}

function onShiftArrow(event: KeyboardEvent): boolean {
    if (!event.shiftKey || (event.key !== "ArrowLeft" && event.key !== "ArrowRight")) return false;
    // With something typed the input selects its own text; with nothing
    // typed the caret sits right of the last block, and Shift+Arrow walks
    // the selection into the blocks (§7.1).
    if (draft.value || !row.value.items.length) return true;
    event.preventDefault();
    const step = event.key === "ArrowLeft" ? -1 : 1;
    selection.value = extendSelection(selection.value, step, row.value.items.length);
    return true;
}

/** A plain arrow drops the block selection and lets the key go on. */
function onPlainArrow(event: KeyboardEvent): boolean {
    if (!event.shiftKey && event.key.startsWith("Arrow")) selection.value = null;
    return false;
}

function onDeleteKey(event: KeyboardEvent): boolean {
    if (!selection.value || (event.key !== "Backspace" && event.key !== "Delete")) return false;
    event.preventDefault();
    deleteSelection();
    return true;
}

function onSuggestionArrow(event: KeyboardEvent): boolean {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return false;
    if (!suggestions.value.length) return true;
    event.preventDefault();
    dismissed.value = false;
    const step = event.key === "ArrowDown" ? 1 : -1;
    activeIndex.value = moveActive(activeIndex.value, step, suggestions.value.length);
    return true;
}

function onTabKey(event: KeyboardEvent): boolean {
    if (event.key !== "Tab" || !dropdownOpen.value || !suggestions.value.length) return false;
    // Tab ACCEPTS, Enter submits — never the same key for both (§7.5).
    event.preventDefault();
    accept(activeIndex.value >= 0 ? activeIndex.value : 0);
    return true;
}

function onEscapeKey(event: KeyboardEvent): boolean {
    if (event.key !== "Escape") return false;
    dismissed.value = true;
    activeIndex.value = -1;
    selection.value = null;
    return true;
}

function onEnterKey(event: KeyboardEvent): boolean {
    if (event.key !== "Enter") return false;
    event.preventDefault();
    // Only a suggestion the user navigated to may be accepted by Enter.
    if (dropdownOpen.value && activeIndex.value >= 0) {
        accept(activeIndex.value);
        return true;
    }
    commitDraft();
    emit("submit");
    return true;
}

function onSpaceKey(event: KeyboardEvent): boolean {
    if (event.key !== " ") return false;
    // A space closes a fragment into a block — unless the written form says
    // otherwise (an open quote holds it, a half-typed clause waits). The
    // rule is in `spaceAction`, where it is tested.
    const action = spaceAction(draft.value, props.registry);
    if (action === "insert") return true;
    event.preventDefault();
    if (action === "commit") commitDraft();
    return true;
}

/** Backspace in an empty draft: the waiting connective, then the last block. */
function onBackspaceKey(event: KeyboardEvent): boolean {
    if (event.key !== "Backspace" || draft.value !== "") return false;
    if (pending.value) {
        // The waiting connective is the last thing typed, so it is the first
        // thing Backspace takes back — before it arms a finished block.
        event.preventDefault();
        emit("update:modelValue", props.modelValue.slice(0, pending.value.start).trimEnd());
        return true;
    }
    if (!row.value.items.length) return false;
    event.preventDefault();
    const last = row.value.items.length - 1;
    if (armedIndex.value === last) {
        const item = row.value.items[last];
        write(removeNode(props.ast.root, item.owner));
        armedIndex.value = null;
    } else {
        armedIndex.value = last;
    }
    return true;
}

const KEYDOWN_STEPS: ((event: KeyboardEvent) => boolean)[] = [
    onShortcutKey,
    onShiftArrow,
    onPlainArrow,
    onDeleteKey,
    onSuggestionArrow,
    onTabKey,
    onEscapeKey,
    onEnterKey,
    onSpaceKey,
    onBackspaceKey,
];

function onKeydown(event: KeyboardEvent) {
    if (event.isComposing) return;
    for (const step of KEYDOWN_STEPS) {
        if (step(event)) return;
    }
}

function flipRowOperator() {
    if (!row.value.node) return;
    write(setRowOperator(props.ast.root, row.value.node, row.value.op === "and" ? "or" : "and"));
}

// --- raw text escape hatch (§7.4) --------------------------------------------

function openRaw() {
    rawText.value = props.modelValue;
    rawMode.value = true;
}

function applyRaw() {
    rawMode.value = false;
    emit("update:modelValue", rawText.value);
}

/** Pasting a whole query into the field parses it and rebuilds the blocks. */
function onPaste(event: ClipboardEvent) {
    const pasted = event.clipboardData?.getData("text") ?? "";
    if (!pasted.includes(":") && !/\s/.test(pasted)) return;
    event.preventDefault();
    const base = props.modelValue.trim();
    const fragment = (draft.value + pasted).trim();
    draft.value = "";
    emit("update:modelValue", base ? `${base} ${fragment}` : fragment);
}

function focusInput() {
    inputEl.value?.focus();
}

/**
 * Clicking the empty space of the field puts the caret in the trailing input.
 * A click on a block must NOT do that: pulling focus out of the popover the
 * same click just opened closes it again in the next tick — the popover
 * flickers and the value editor is unusable.
 */
function onFieldClick(event: MouseEvent) {
    const target = event.target as HTMLElement | null;
    if (target?.closest("button, input, textarea, select, label, a, [role='dialog']")) return;
    focusInput();
}

defineExpose({ focus: focusInput });

/** The example query of the empty state (§7.7) — built from the real registry. */
const examplePlaceholder = computed(() => {
    if (props.placeholder) return props.placeholder;
    const year = getField(props.registry, "year");
    return year ? t("query.placeholder") : "";
});
</script>

<template>
    <div class="space-y-1">
        <!-- Raw view: the same query as plain text (escape hatch, §7.4) -->
        <div v-if="rawMode" class="flex items-start gap-2">
            <div class="group/scroll relative min-w-0 flex-1">
                <textarea
                    ref="rawBox"
                    v-model="rawText"
                    rows="2"
                    class="min-h-16 w-full rounded-md border bg-background px-2 py-1.5 font-mono text-xs outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                    spellcheck="false"
                    @keydown.enter.prevent="applyRaw"
                />
                <!-- Inside the border this field has, unlike the flat ones. -->
                <ScrollThumb :target="rawBox" class="mt-px mr-px" />
            </div>
            <Button type="button" size="sm" variant="outline" @click="applyRaw">
                {{ t("query.raw.apply") }}
            </Button>
        </div>

        <!-- `select-none` on the field, `select-text` on the input: the browser
             must not paint a selection over the block labels, because the labels
             are not the query. What a selection means here is drawn by the
             blocks themselves and read back by the clipboard. -->
        <div
            v-else
            class="relative flex min-h-9 w-full select-none flex-wrap items-center gap-1 rounded-md border bg-background px-2 py-1 text-sm focus-within:ring-3 focus-within:ring-ring/50"
            @click="onFieldClick"
            @click.capture="onFieldClickCapture"
            @mousedown="onFieldMouseDown"
            @mousemove="onFieldMouseMove"
        >
            <Search class="size-4 shrink-0 text-muted-foreground" />

            <template v-for="(item, index) in row.items" :key="index">
                <TooltipHint v-if="index > 0" :text="t('query.op.toggle')">
                    <button
                        type="button"
                        class="shrink-0 rounded px-1 text-[11px] font-semibold uppercase text-muted-foreground hover:bg-accent hover:text-foreground"
                        @click.stop="flipRowOperator"
                    >
                        {{ t(`query.op.${row.op}`) }}
                    </button>
                </TooltipHint>
                <span
                    :data-block="index"
                    class="rounded-full"
                    :class="[
                        armedIndex === index ? 'ring-2 ring-destructive/60' : '',
                        isSelected(index) ? 'bg-primary/20 ring-2 ring-primary/50' : '',
                    ]"
                >
                    <QueryBlock
                        :item="item"
                        :root="ast.root"
                        :registry="registry"
                        @update="write"
                    />
                </span>
            </template>

            <!-- A typed connective, shown while it waits for its next block.
                 Dimmed and not clickable: it is not yet one of the operator
                 elements above, it is what the next keystrokes will turn into
                 one. -->
            <TooltipHint v-if="pending" :text="t('query.op.pending')">
                <span
                    class="shrink-0 rounded px-1 text-[11px] font-semibold uppercase text-muted-foreground/70"
                >
                    {{ t(`query.op.${pending.kind}`) }}
                </span>
            </TooltipHint>

            <input
                ref="inputEl"
                v-model="draft"
                type="text"
                class="min-w-32 flex-1 select-text bg-transparent outline-none placeholder:text-muted-foreground"
                :placeholder="row.items.length ? '' : examplePlaceholder"
                autocomplete="off"
                spellcheck="false"
                @input="onInput"
                @keydown="onKeydown"
                @paste="onPaste"
                @blur="commitDraft"
            />

            <Tooltip>
                <TooltipTrigger as-child>
                    <button
                        type="button"
                        data-tour="query.raw"
                        class="shrink-0 rounded-full p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                        :aria-label="t('query.raw.open')"
                        @click.stop="openRaw"
                    >
                        <PenLine class="size-3.5" />
                    </button>
                </TooltipTrigger>
                <TooltipContent side="bottom">{{ t("query.raw.open") }}</TooltipContent>
            </Tooltip>
            <Tooltip>
                <TooltipTrigger as-child>
                    <button
                        type="button"
                        data-tour="query.help"
                        class="shrink-0 rounded-full p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                        :aria-label="t('query.help.open')"
                        @click.stop="emit('help')"
                    >
                        <CircleQuestionMark class="size-3.5" />
                    </button>
                </TooltipTrigger>
                <TooltipContent side="bottom">{{ t("query.help.open") }}</TooltipContent>
            </Tooltip>

            <!-- Suggestions: about eight rows, token + label + type (§7.5) -->
            <ul
                v-if="dropdownOpen && suggestions.length"
                class="absolute left-0 top-full z-30 mt-1 w-full overflow-hidden rounded-md border bg-popover p-1 shadow-md"
            >
                <li v-for="(suggestion, index) in suggestions" :key="suggestion.insert">
                    <button
                        type="button"
                        class="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm"
                        :class="index === activeIndex ? 'bg-accent' : 'hover:bg-accent'"
                        @mousedown.prevent="accept(index)"
                    >
                        <span class="font-mono text-xs text-muted-foreground">
                            {{ suggestion.insert }}
                        </span>
                        <span class="min-w-0 flex-1 truncate">{{ suggestion.label }}</span>
                        <span class="shrink-0 text-xs text-muted-foreground">
                            {{ suggestion.hint }}
                        </span>
                    </button>
                </li>
            </ul>
        </div>
    </div>
</template>
