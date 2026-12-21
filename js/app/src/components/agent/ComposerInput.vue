<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useElementBounding, useResizeObserver, watchDebounced } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { FileText } from "@lucide/vue";
import { ScrollArea, ScrollThumb } from "@/components/ui/scroll-area";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useDocSearch } from "@/composables/useDocSearch";
import { factLine } from "@/lib/facts";
import { useSourcesStore } from "@/stores/sources";
import {
    activeMentionAt,
    baseLabel,
    highlightSegments,
    insertReference,
    uniqueLabel,
    type DocRef,
} from "@/lib/references";

/**
 * The agent composer's prompt field: a growing <textarea> (Enter submits,
 * Shift+Enter for a newline) with two additions over a plain field —
 *
 * 1. an inline reference overlay: a mirror layer behind the transparent
 *    textarea shades every `#label` token of a live reference, so accepted
 *    document mentions are marked right in the text (a <textarea> cannot style
 *    a substring itself);
 * 2. a `#` mention menu: typing `#` opens a caret-anchored list of documents —
 *    the chat's cited sources first, the whole corpus as fallback, and a
 *    throttled `/api/search` as the query is typed. Arrow keys move, Enter/Tab
 *    accept, Esc closes; text entry stays in the textarea throughout.
 *
 * A reka-ui Listbox/Popover was not used for the menu on purpose: the textarea
 * must keep focus while the list is navigated, which a focus-trapping popover
 * fights — so the menu is a light floating list styled like the popover
 * content, driven by the textarea's own keydown.
 */
const props = withDefaults(
    defineProps<{
        modelValue: string;
        placeholder?: string;
        disabled?: boolean;
        /** Live references — used to shade their tokens and to reuse a label
         *  when the same document is picked again. */
        references?: DocRef[];
    }>(),
    { placeholder: "", disabled: false, references: () => [] },
);

const emit = defineEmits<{
    "update:modelValue": [value: string];
    submit: [];
    /** A reference the menu just inserted — the composer records it. */
    "register-reference": [ref: DocRef];
}>();

const { t } = useI18n();
const { search } = useDocSearch();
const sourcesStore = useSourcesStore();

const value = computed({
    get: () => props.modelValue,
    set: (v) => emit("update:modelValue", v),
});

const textareaEl = ref<HTMLTextAreaElement | null>(null);

// --- Autosize (same behavior as the shared SearchInput) -------------------
const MAX_TEXTAREA_PX = 320;
/** The drawn scrollbar (see {@link ScrollThumb}). */
const thumb = ref<InstanceType<typeof ScrollThumb> | null>(null);
function autosize() {
    const el = textareaEl.value;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_TEXTAREA_PX)}px`;
    // Text inserted by the mention menu is no keystroke and, at the height cap,
    // no resize either — the thumb would keep the length of the shorter text.
    thumb.value?.measure();
}
watch(() => props.modelValue, () => void nextTick(autosize));
onMounted(autosize);
useResizeObserver(textareaEl, () => autosize());

// --- Highlight overlay ----------------------------------------------------
const segments = computed(() => highlightSegments(props.modelValue, props.references));
// Offset the mirror layer with the textarea when its content scrolls past the
// height cap, so the shaded tokens track their text.
const scrollTop = ref(0);
function onScroll() {
    scrollTop.value = textareaEl.value?.scrollTop ?? 0;
}

// --- Mention menu ---------------------------------------------------------
const menuOpen = ref(false);
const query = ref("");
const mentionStart = ref(0);
const items = ref<DocRef[]>([]);
const activeIndex = ref(0);
const loading = ref(false);
let searchSeq = 0;

// The menu is teleported to <body> so it escapes the composer's overflow/stacking
// context (it was clipped behind the composer tile when the field sat high up).
// It is placed by the textarea's viewport rect and flips below when there is not
// enough room above — the composer lives at the column bottom, so above is the
// default. useElementBounding tracks scroll/resize.
const rect = useElementBounding(textareaEl);
const menuStyle = computed<Record<string, string>>(() => {
    const gap = 6;
    const maxH = 264;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const spaceAbove = rect.top.value - gap;
    const spaceBelow = vh - rect.bottom.value - gap;
    const above = spaceAbove >= Math.min(maxH, 176) || spaceAbove >= spaceBelow;
    const width = Math.min(360, vw - 16);
    const left = Math.max(8, Math.min(rect.left.value, vw - width - 8));
    const style: Record<string, string> = {
        position: "fixed",
        left: `${left}px`,
        width: `${width}px`,
        maxHeight: `${Math.max(120, Math.min(maxH, above ? spaceAbove : spaceBelow))}px`,
    };
    if (above) style.bottom = `${vh - rect.top.value + gap}px`;
    else style.top = `${rect.bottom.value + gap}px`;
    return style;
});

/** Secondary line under a menu entry / in its tooltip: what identifies the
 *  report, in the corpus's own words, and the file it is stored as. It was
 *  `doc_type` and `MPA ${mpa_no}` — two of this archive's columns, one of them
 *  with its label written into the string. */
function itemMeta(item: DocRef): string {
    return [factLine(item.facts), item.file].filter(Boolean).join(" · ");
}

/** The chat's cited sources as reference candidates (one per document). */
function citedSourceRefs(): DocRef[] {
    const seen = new Set<string>();
    const out: DocRef[] = [];
    for (const s of sourcesStore.agentSources) {
        if (seen.has(s.file)) continue;
        seen.add(s.file);
        out.push({
            file: s.file,
            label: baseLabel({ file: s.file, title: s.title }),
            title: s.title ?? null,
            facts: s.facts ?? undefined,
        });
        if (out.length >= 8) break;
    }
    return out;
}

/** Whether the current list is the cited-sources set (vs. a corpus search). */
const showingSources = ref(false);

async function runSearch(q: string) {
    const seq = ++searchSeq;
    loading.value = true;
    let results: DocRef[];
    if (q.trim() === "") {
        // Empty query: prefer the chat's cited sources; only fall back to the
        // whole corpus when nothing has been cited yet (per spec).
        const cited = citedSourceRefs();
        showingSources.value = cited.length > 0;
        results = cited.length ? cited : await search("", 8);
    } else {
        showingSources.value = false;
        results = await search(q, 8);
    }
    if (seq !== searchSeq) return;
    items.value = results;
    activeIndex.value = 0;
    loading.value = false;
}

// Throttle the network search while typing; the empty-query (cited) case is
// resolved immediately in updateMention so opening the menu feels instant.
watchDebounced(
    query,
    (q) => {
        if (menuOpen.value && q.trim() !== "") void runSearch(q);
    },
    { debounce: 200 },
);

function closeMenu() {
    menuOpen.value = false;
    items.value = [];
    loading.value = false;
    searchSeq++; // discard any in-flight search
}

/** Recompute the mention state from the caret; opens/updates/closes the menu. */
function updateMention() {
    const el = textareaEl.value;
    if (!el || props.disabled) return closeMenu();
    // A selection (not a plain caret) is not a mention.
    if (el.selectionStart !== el.selectionEnd) return closeMenu();
    const mention = activeMentionAt(props.modelValue, el.selectionEnd);
    if (!mention) return closeMenu();
    // A caret parked just after a completed single-word token is not a new
    // mention — do not reopen the menu on it.
    if (props.references.some((r) => r.label === mention.query)) return closeMenu();
    // Unchanged mention (e.g. a keyup right after arrow navigation, where the
    // caret did not move): keep the menu and the active selection as they are.
    if (menuOpen.value && mention.query === query.value && mention.start === mentionStart.value) {
        return;
    }
    mentionStart.value = mention.start;
    const opening = !menuOpen.value;
    menuOpen.value = true;
    query.value = mention.query;
    // Empty query resolves instantly (cited sources / global); a fresh open with
    // a query also searches at once rather than waiting a debounce tick. Further
    // query edits while open go through the throttled watcher.
    if (mention.query.trim() === "" || opening) void runSearch(mention.query);
}

function move(delta: number) {
    if (!items.value.length) return;
    activeIndex.value = (activeIndex.value + delta + items.value.length) % items.value.length;
}

function accept(item: DocRef) {
    const el = textareaEl.value;
    if (!el) return;
    // Reuse the label already assigned to this document, else mint a unique one.
    const existing = props.references.find((r) => r.file === item.file);
    const label = existing
        ? existing.label
        : uniqueLabel(
              item.label,
              props.references.map((r) => r.label),
          );
    const ref: DocRef = existing ?? { ...item, label };
    const next = insertReference(props.modelValue, mentionStart.value, el.selectionEnd, ref);
    emit("register-reference", ref);
    emit("update:modelValue", next.text);
    closeMenu();
    nextTick(() => {
        const t = textareaEl.value;
        if (!t) return;
        t.focus();
        t.setSelectionRange(next.caret, next.caret);
        autosize();
    });
}

function onKeydown(event: KeyboardEvent) {
    if (menuOpen.value) {
        if (event.key === "ArrowDown") {
            event.preventDefault();
            return move(1);
        }
        if (event.key === "ArrowUp") {
            event.preventDefault();
            return move(-1);
        }
        const accepts =
            (event.key === "Enter" || event.key === "Tab") &&
            !event.shiftKey &&
            !event.isComposing;
        if (accepts) {
            if (items.value.length) {
                event.preventDefault();
                return accept(items.value[activeIndex.value]);
            }
            // No candidate to accept: close and let Enter fall through to submit.
            closeMenu();
            if (event.key === "Tab") return;
        } else if (event.key === "Escape") {
            event.preventDefault();
            return closeMenu();
        }
    }
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        emit("submit");
    }
}

function onInput(event: Event) {
    value.value = (event.target as HTMLTextAreaElement).value;
    updateMention();
}

/** Insert a `#` at the caret and open the menu (the filter "+" reference entry). */
function insertTrigger() {
    const el = textareaEl.value;
    el?.focus();
    nextTick(() => {
        const t = textareaEl.value;
        if (!t) return;
        const caret = t.selectionEnd;
        const before = props.modelValue.slice(0, caret);
        const sep = before === "" || /\s$/.test(before) ? "" : " ";
        const insert = `${sep}#`;
        emit("update:modelValue", before + insert + props.modelValue.slice(caret));
        nextTick(() => {
            const pos = caret + insert.length;
            t.setSelectionRange(pos, pos);
            updateMention();
        });
    });
}

defineExpose({
    focus: () => textareaEl.value?.focus(),
    insertTrigger,
});
</script>

<template>
    <!-- A flex column so the field can be shrunk below its autosized height by
         a parent that is out of room (the centered empty-state composer) — it
         then scrolls internally instead of overflowing the column. The named
         group is what fades the drawn scrollbar in. -->
    <div class="group/scroll relative flex min-h-0 flex-col">
        <!-- Mirror layer: shades reference tokens behind the transparent
             textarea. Metrics must match the textarea exactly. -->
        <div
            aria-hidden="true"
            class="pointer-events-none absolute inset-0 overflow-hidden px-3 pt-2.5 pb-1.5 text-sm"
        >
            <div
                class="whitespace-pre-wrap break-words text-transparent"
                :style="{ transform: `translateY(${-scrollTop}px)` }"
            >
                <template v-for="(seg, i) in segments" :key="i">
                    <!-- Pill: fully rounded with horizontal breathing room. The
                         negative margin cancels the padding for layout so the
                         shaded box stays aligned with the real textarea text
                         (which has no padding around the token). -->
                    <span
                        v-if="seg.mark"
                        class="-mx-1 rounded-full bg-primary/20 px-1 ring-1 ring-inset ring-primary/30 [box-decoration-break:clone]"
                        >{{ seg.text }}</span
                    >
                    <template v-else>{{ seg.text }}</template>
                </template>
                <!-- Preserve a trailing newline's height so the offset is exact. -->
                <span>&#8203;</span>
            </div>
        </div>

        <textarea
            ref="textareaEl"
            :value="value"
            rows="1"
            :placeholder="placeholder"
            :disabled="disabled"
            autocomplete="off"
            spellcheck="false"
            class="relative block max-h-80 min-h-9 w-full resize-none break-words bg-transparent px-3 pt-2.5 pb-1.5 text-sm outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-50"
            @input="onInput"
            @keydown="onKeydown"
            @keyup="updateMention"
            @click="updateMention"
            @scroll="onScroll"
            @blur="closeMenu"
        />

        <ScrollThumb ref="thumb" :target="textareaEl" />

        <!-- Mention menu: teleported to <body> to escape the composer's overflow
             and stacking context; placed above the field (below when there is no
             room). Flips via menuStyle; mousedown is prevented so picking an entry
             does not blur the textarea. -->
        <Teleport to="body">
            <Transition name="motion-anchored">
            <div
                v-if="menuOpen"
                :style="menuStyle"
                class="z-50 flex flex-col overflow-hidden rounded-md border bg-popover text-popover-foreground shadow-md"
                @mousedown.prevent
            >
                <p class="shrink-0 px-2 py-1 text-xs font-medium text-muted-foreground">
                    {{ showingSources ? t("composer.mention.sources") : t("composer.mention.all") }}
                </p>
                <p
                    v-if="loading && !items.length"
                    class="px-2 py-1.5 text-sm text-muted-foreground"
                >
                    {{ t("composer.mention.loading") }}
                </p>
                <p
                    v-else-if="!items.length"
                    class="px-2 py-1.5 text-sm text-muted-foreground"
                >
                    {{ t("composer.mention.empty") }}
                </p>
                <ScrollArea v-else class="min-h-0 flex-1">
                    <div class="p-1">
                        <Tooltip v-for="(item, i) in items" :key="item.file">
                            <TooltipTrigger as-child>
                                <button
                                    type="button"
                                    class="flex w-full items-start gap-2 rounded-sm px-2 py-1.5 text-left"
                                    :class="
                                        i === activeIndex
                                            ? 'bg-accent text-accent-foreground'
                                            : 'hover:bg-accent/60'
                                    "
                                    @mouseenter="activeIndex = i"
                                    @click="accept(item)"
                                >
                                    <FileText
                                        class="mt-0.5 size-4 shrink-0 text-muted-foreground"
                                    />
                                    <span class="min-w-0 flex-1">
                                        <span class="block truncate text-sm">{{ item.label }}</span>
                                        <span
                                            class="block truncate text-xs text-muted-foreground"
                                            >{{ itemMeta(item) }}</span
                                        >
                                    </span>
                                </button>
                            </TooltipTrigger>
                            <TooltipContent side="right" :side-offset="8" class="max-w-sm">
                                <p class="font-medium">{{ item.title || item.label }}</p>
                                <p class="text-xs opacity-80">{{ itemMeta(item) }}</p>
                            </TooltipContent>
                        </Tooltip>
                    </div>
                </ScrollArea>
            </div>
            </Transition>
        </Teleport>
    </div>
</template>
