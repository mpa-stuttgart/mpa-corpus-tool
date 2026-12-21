<script setup lang="ts">
/**
 * The text plugin's reader: a text file with its line numbers, a Markdown
 * file drawn, and the cited section where the eye is.
 *
 * It never holds a whole file. A log of four hundred megabytes is as ordinary
 * in the holdings as a README, and a citation into its middle has to open as
 * fast as one into the README. So the reader asks the host for the file's
 * sections (their addresses, not their text), groups them into ranges of a few
 * dozen kilobytes (`items.chunksOf`) and reads only the ranges around what is
 * shown — a few at a time, more as one scrolls, the far ones let go.
 *
 * A file the pipeline has not divided yet has no sections to address; it is
 * read from the start, a range at a time, and says so.
 *
 * Shared with the host, as in every first-party plugin UI: `vue` and
 * `vue-i18n` through the import map, Tailwind over the host's tokens, nothing
 * of the host's components or stores.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Code, Download, Eye } from "@lucide/vue";
import type { ItemRef, PluginCitation, ViewerContext } from "@mpa/plugin-sdk";
import { paintFor, findTerms, lineSegments, type Segment } from "./evidence";
import { HastView } from "./hast";
import { usePluginHost } from "./host";
import {
    CHUNK_BYTES, chunkOfLine, chunkOfSection, chunksOf, cleanSelection, isMarkdown,
    itemsUrl, sectionLabel, sectionsOf, type Chunk, type Section, type SectionItem,
} from "./items";
import { renderPainted } from "./markdown";
import { loadErrorOf, messages, retries, type LoadError } from "./messages";
import { lastLineOf, sectionPieces, stretchOf, textOfPiece, type Piece } from "./pieces";
import { fetchRange, LoadFailure } from "./ranges";
import { bomOf, Decoder, SNIFF_BYTES, utf16Of } from "./text";
import Button from "./ui/Button.vue";
import ScrollThumb from "./ui/ScrollThumb.vue";
import Tooltip from "./ui/Tooltip.vue";

const props = defineProps<{
    view: ViewerContext;
    /** This plugin's section type, namespaced by the id it was registered
     *  under — never a literal `plaintext/section`. */
    sectionType: string;
}>();

const host = usePluginHost();
const { t } = useI18n({ useScope: "local", messages, fallbackLocale: "de" });

/** At most this many ranges are held; the one farthest from where one
 *  scrolls goes first. */
const WINDOW = 5;
/** How near an edge (in pixels) scrolling asks for the next range. */
const EDGE_PX = 800;

const markdown = computed(() => isMarkdown(props.view.file.mediaType, props.view.file.name));
/** Markdown is drawn unless one asks for its source. */
const showSource = ref(false);
const rendered = computed(() => markdown.value && !showSource.value);

/** A stale pin has a way forward: the file exists, only not in the cited
 *  generation. */
const unpinned = ref(false);
const fileUrl = computed(() => host.contentUrl(props.view.file.id, {
    version: unpinned.value ? undefined : props.view.file.version,
}));
const downloadUrl = computed(() => host.contentUrl(props.view.file.id, {
    version: props.view.file.version, download: true,
}));

type State = "loading" | "ready" | "empty" | "failed";
const state = ref<State>("loading");
const error = ref<LoadError>("generic");
const busy = ref(false);

const sections = shallowRef<Section[]>([]);
const chunks = shallowRef<Chunk[]>([]);
/** Divided: the held ranges, by chunk index, with their bytes — kept so that
 *  a guess of the encoding that turns out wrong can be decoded again. */
const held = shallowRef<{ index: number; bytes: Uint8Array }[]>([]);
/** Undivided: what has been read from the start, and where reading goes on. */
const loose = shallowRef<Piece[]>([]);
let next = 0;
let nextLine = 1;
let nextContinues = false;
let size: number | null = null;
let decoder = new Decoder(null);
const generation = ref(0);

const divided = computed(() => sections.value.length > 0);
const totalLines = computed(() => {
    const all = sections.value;
    return all.length ? all[all.length - 1].lastLine : null;
});
const atEnd = computed(() => !divided.value && size !== null && next >= size);

/** Divided: the sections of each held range, decoded. */
const heldPieces = computed(() => {
    void generation.value;
    return held.value.map(({ index, bytes }) => ({
        index,
        pieces: sectionPieces(bytes, chunks.value[index], sections.value, decoder),
    }));
});
/** Undivided: the stretches read so far. */
const loosePieces = computed(() => loose.value);

// --- what to paint -----------------------------------------------------------

const focus = computed(() => props.view.focus.value);
const terms = computed(() => focus.value?.terms ?? []);
const passages = computed(() => focus.value?.passages ?? []);

/** The index of the cited section, when the citation is to one of ours. */
const citedIndex = computed<number | null>(() => {
    const item = focus.value?.item;
    if (!item || item.type !== props.sectionType || !divided.value) return null;
    const byId = sections.value.findIndex((s) => s.id === item.id);
    if (byId >= 0) return byId;
    const start = Number(item.locator?.start);
    const byPlace = sections.value.findIndex((s) => s.start === start);
    return byPlace >= 0 ? byPlace : null;
});

/** The cited section gets the evidence, else the terms; every other piece
 *  the terms — unless the claim brought sentences, which stand in one place. */
function rangesFor(piece: Piece, text: string) {
    if (piece.index !== undefined && piece.index === citedIndex.value) {
        return paintFor(text, passages.value, terms.value);
    }
    return passages.value.length ? [] : findTerms(text, terms.value);
}

function segmentsOf(piece: Piece): Segment[][] {
    const text = textOfPiece(piece);
    return lineSegments(piece.lines, rangesFor(piece, text));
}

function treeOf(piece: Piece) {
    const text = textOfPiece(piece);
    if (piece.index !== undefined && piece.index === citedIndex.value) {
        return renderPainted(text, passages.value, terms.value);
    }
    return renderPainted(text, [], passages.value.length ? [] : terms.value);
}

// --- loading -------------------------------------------------------------------

const scroller = ref<HTMLElement | null>(null);
const content = ref<HTMLElement | null>(null);
let token = 0;

function fail(e: unknown) {
    error.value = e instanceof LoadFailure ? (e.status ? loadErrorOf(e.status) : "stalled")
        : "generic";
    state.value = "failed";
}

async function load() {
    const mine = ++token;
    state.value = "loading";
    sections.value = [];
    chunks.value = [];
    held.value = [];
    loose.value = [];
    try {
        const head = await fetchRange(fileUrl.value, 0, SNIFF_BYTES);
        if (mine !== token) return;
        size = head.size;
        const bom = bomOf(head.bytes);
        decoder = new Decoder(bom?.encoding ?? utf16Of(head.bytes));
        next = bom?.offset ?? 0;
        nextLine = 1;
        nextContinues = false;
        if (!head.bytes.length || size === next) {
            state.value = "empty";
            return;
        }
        const listed = await fetch(itemsUrl(props.view.file.id, props.sectionType));
        if (mine !== token) return;
        const items = listed.ok ? ((await listed.json()) as { items?: SectionItem[] }).items ?? [] : [];
        sections.value = sectionsOf(items);
        chunks.value = chunksOf(sections.value, CHUNK_BYTES);
        if (divided.value) {
            const at = citedIndex.value;
            await openAt(at === null ? 0 : chunkOfSection(chunks.value, at), mine);
        } else {
            await readOn(mine);
        }
        if (mine !== token || (state.value as State) === "empty") return;
        state.value = "ready";
        await nextTick();
        await goToFocus();
        fill();
    } catch (e) {
        if (mine === token) fail(e);
    }
}

async function readChunk(index: number): Promise<Uint8Array> {
    const chunk = chunks.value[index];
    const got = await fetchRange(fileUrl.value, chunk.start, chunk.end);
    // Decoded once whole, here and not while drawing: a range that is not
    // UTF-8 turns the guess to Windows-1252 before anything is drawn from it,
    // and what is already drawn is drawn again (`noticeGeneration`). A range
    // starts and ends where a section does, which is never inside a character.
    decoder.decode(got.bytes);
    return got.bytes;
}

/** Hold only the range at `index` (and the one after, for a short one). */
async function openAt(index: number, mine = token) {
    const bytes = await readChunk(index);
    if (mine !== token) return;
    held.value = [{ index, bytes }];
    noticeGeneration();
}

/** One more range above or below what is held, keeping the place on screen
 *  where it was. */
async function extend(direction: -1 | 1) {
    if (busy.value || !held.value.length) return;
    const first = held.value[0].index;
    const last = held.value[held.value.length - 1].index;
    const index = direction < 0 ? first - 1 : last + 1;
    if (index < 0 || index >= chunks.value.length) return;
    busy.value = true;
    const mine = token;
    try {
        const bytes = await readChunk(index);
        if (mine !== token) return;
        const el = scroller.value;
        const before = el?.scrollHeight ?? 0;
        let list = direction < 0 ? [{ index, bytes }, ...held.value] : [...held.value, { index, bytes }];
        // Let go of the far end — measured before it goes, so the text under
        // the eye does not jump by its height.
        let dropped = 0;
        if (list.length > WINDOW) {
            const far = direction < 0 ? list[list.length - 1] : list[0];
            // Only a range well out of view goes: ranges short enough that
            // all of them fit the view would otherwise be dropped at one end
            // and read again at the other, for ever.
            if (el && outOfView(el, far.index)) {
                if (direction > 0) dropped = heightOfChunk(far.index);
                list = direction < 0 ? list.slice(0, -1) : list.slice(1);
            }
        }
        held.value = list;
        noticeGeneration();
        await nextTick();
        if (el) {
            if (direction < 0) el.scrollTop += el.scrollHeight - before;
            else el.scrollTop -= dropped;
        }
    } catch (e) {
        fail(e);
    } finally {
        busy.value = false;
    }
    if (state.value === "ready") fill();
}

function outOfView(el: HTMLElement, index: number): boolean {
    const chunk = el.querySelector<HTMLElement>(`[data-chunk="${index}"]`);
    if (!chunk) return true;
    const top = chunk.offsetTop;
    const bottom = top + chunk.offsetHeight;
    return bottom < el.scrollTop - 2 * EDGE_PX
        || top > el.scrollTop + el.clientHeight + 2 * EDGE_PX;
}

function heightOfChunk(index: number): number {
    const el = scroller.value?.querySelector<HTMLElement>(`[data-chunk="${index}"]`);
    return el?.offsetHeight ?? 0;
}

/** Undivided: the next stretch from where reading stopped. */
async function readOn(mine = token) {
    if (size !== null && next >= size) return;
    const got = await fetchRange(fileUrl.value, next, next + CHUNK_BYTES);
    if (mine !== token) return;
    if (got.size !== null) size = got.size;
    const ends = got.bytes.length < CHUNK_BYTES || (size !== null && next + got.bytes.length >= size);
    const stretch = stretchOf(got.bytes, next, nextLine, nextContinues, decoder, rendered.value, ends);
    loose.value = [...loose.value, stretch.piece];
    next = stretch.next;
    nextLine = stretch.nextLine;
    nextContinues = stretch.nextContinues;
    if (ends && size === null) size = next;
    if (!got.bytes.length) size = next;
    if (!loose.value.some((piece) => piece.lines.some((line) => line.trim()))
        && size !== null && next >= size) {
        state.value = "empty";
    }
}

/** The read in flight, shared — a scroll and a jump to a line may both ask. */
let reading: Promise<void> | null = null;
function readMore(): Promise<void> {
    if (reading) return reading;
    if (atEnd.value) return Promise.resolve();
    busy.value = true;
    reading = readOn().catch(fail).finally(() => {
        busy.value = false;
        reading = null;
    });
    return reading;
}

/** A guess of the encoding that turned out wrong redraws what is held. */
function noticeGeneration() {
    if (decoder.generation !== generation.value) generation.value = decoder.generation;
}

// --- going places --------------------------------------------------------------

function sectionElement(index: number): HTMLElement | null {
    return scroller.value?.querySelector<HTMLElement>(`[data-section-index="${index}"]`) ?? null;
}

async function showSection(index: number, line?: number) {
    const chunk = chunkOfSection(chunks.value, index);
    if (!held.value.some((h) => h.index === chunk)) await openAt(chunk);
    await nextTick();
    const target = (line !== undefined && !rendered.value
        ? scroller.value?.querySelector<HTMLElement>(`[data-line="${line}"]`) : null)
        ?? sectionElement(index)?.querySelector<HTMLElement>("mark")
        ?? sectionElement(index);
    target?.scrollIntoView({ block: "start" });
    fill();
}

async function goToFocus() {
    if (citedIndex.value !== null) await showSection(citedIndex.value);
}

watch(() => [citedIndex.value, focus.value], () => {
    if (state.value === "ready") void goToFocus();
});

const lineInput = ref("");
async function goToLine() {
    const n = Number.parseInt(lineInput.value, 10);
    if (!Number.isInteger(n) || n < 1) return;
    if (divided.value) {
        const chunk = chunkOfLine(chunks.value, sections.value, n);
        let index = chunks.value[chunk].from;
        while (index < chunks.value[chunk].to && sections.value[index + 1].firstLine <= n) index++;
        await showSection(index, n);
        return;
    }
    while (nextLine <= n && !atEnd.value && state.value === "ready") {
        const before = next;
        await readMore();
        if (next === before) break;
    }
    await nextTick();
    scroller.value?.querySelector<HTMLElement>(`[data-line="${Math.min(n, nextLine)}"]`)
        ?.scrollIntoView({ block: "start" });
}

// --- what is on screen ---------------------------------------------------------

const topLine = ref<number | null>(null);
let lastShown: number | undefined;
let frame = 0;

/** Read on at an edge that is near, and say what is on screen. Called on
 *  every scroll, and after a jump: a short range does not fill the view, and a
 *  view that does not scroll would never ask for the next one. */
function fill() {
    if (frame) return;
    frame = requestAnimationFrame(() => {
        frame = 0;
        const el = scroller.value;
        if (!el) return;
        if (el.scrollTop < EDGE_PX && divided.value) void extend(-1);
        if (el.scrollHeight - el.scrollTop - el.clientHeight < EDGE_PX) {
            if (divided.value) void extend(1);
            else void readMore().then(fill);
        }
        report();
    });
}
const onScroll = fill;

/** Tell the host which section is at the top of the view — and nothing while
 *  nothing is, which is a real answer too. */
function report() {
    const el = scroller.value;
    if (!el) return;
    const top = el.getBoundingClientRect().top;
    let found: HTMLElement | null = null;
    for (const node of el.querySelectorAll<HTMLElement>("[data-first-line]")) {
        if (node.getBoundingClientRect().bottom > top + 1) {
            found = node;
            break;
        }
    }
    // The first line still in view, inside the piece at the top.
    let line: number | null = found ? Number(found.dataset.firstLine) : null;
    for (const node of found?.querySelectorAll<HTMLElement>("[data-line]") ?? []) {
        if (node.getBoundingClientRect().bottom > top + 1) {
            line = Number(node.dataset.line);
            break;
        }
    }
    topLine.value = line;
    const index = found?.dataset.sectionIndex;
    const shown = index === undefined ? undefined : Number(index);
    if (shown === lastShown) return;
    lastShown = shown;
    const section = shown === undefined ? undefined : sections.value[shown];
    props.view.showing(section ? {
        item: refOf(section),
        label: sectionLabel(section.locator, host.locale.value),
    } : undefined);
}

function refOf(section: Section): ItemRef {
    return {
        fileId: props.view.file.id,
        fileVersion: props.view.file.version,
        type: section.type ?? props.sectionType,
        id: section.id ?? 0,
        locator: section.locator,
    };
}

// --- quoting by dragging -------------------------------------------------------

function onDragStart(event: DragEvent) {
    const root = scroller.value;
    if (!root || !props.view.quotable) return;
    if ((event.target as Element | null)?.closest?.("[draggable='true']")) return;
    const live = window.getSelection();
    if (!live || live.isCollapsed || live.rangeCount === 0) return;
    const range = live.getRangeAt(0);
    if (!root.contains(range.commonAncestorContainer)) return;
    const text = cleanSelection(live.toString());
    if (!text) return;
    const start = range.startContainer instanceof Element ? range.startContainer
        : range.startContainer.parentElement;
    const index = start?.closest<HTMLElement>("[data-section-index]")?.dataset.sectionIndex;
    const section = index === undefined ? undefined : sections.value[Number(index)];
    const citation: PluginCitation = {
        fileId: props.view.file.id,
        file: props.view.file.name,
        text,
        ...(section ? { itemType: section.type, itemId: section.id, locator: section.locator } : {}),
    };
    // Optional on purpose: `dragQuote` arrived in ui_sdk 2.2.
    props.view.dragQuote?.(event, citation);
}

onMounted(() => {
    document.addEventListener("dragstart", onDragStart);
    void load();
});
onBeforeUnmount(() => {
    document.removeEventListener("dragstart", onDragStart);
    if (frame) cancelAnimationFrame(frame);
    token++;
});
watch(() => [props.view.file.id, props.view.file.version], () => {
    unpinned.value = false;
    lastShown = undefined;
    void load();
});
watch(unpinned, (now) => {
    if (now) void load();
});
// The source of an undivided Markdown file is cut at other places than its
// drawing; reading again from the start keeps both whole.
watch(rendered, () => {
    if (!divided.value && state.value === "ready") void load();
});

const position = computed(() => topLine.value === null ? "–" : t("line", { n: topLine.value }));

function blankLines(piece: Piece): number[] {
    return Array.from({ length: piece.gapBefore }, (_, k) => piece.firstLine - piece.gapBefore + k);
}
</script>

<template>
    <div class="flex h-full min-w-0 flex-col">
        <div
            class="flex shrink-0 flex-wrap items-center justify-center gap-x-3 gap-y-1
                   border-b border-border px-2 py-1.5"
        >
            <span class="whitespace-nowrap text-xs tabular-nums">
                {{ position }}
                <template v-if="totalLines !== null">
                    <span class="text-muted-foreground">{{ t("of", { total: totalLines }) }}</span>
                </template>
            </span>
            <form class="flex items-center" @submit.prevent="goToLine">
                <Tooltip :text="t('goToLine')">
                    <input
                        v-model="lineInput"
                        class="h-7 w-20 rounded-md border border-border bg-background px-2
                               text-xs tabular-nums outline-none focus:ring-2 focus:ring-ring"
                        inputmode="numeric"
                        :aria-label="t('goToLine')"
                        :placeholder="t('goToLinePlaceholder')"
                    />
                </Tooltip>
            </form>
            <Button
                v-if="markdown"
                size="icon"
                :tooltip="showSource ? t('rendered') : t('source')"
                @click="showSource = !showSource"
            >
                <Eye v-if="showSource" class="size-3.5" />
                <Code v-else class="size-3.5" />
            </Button>
            <Tooltip :text="t('download')">
                <a
                    class="inline-flex size-7 items-center justify-center rounded-md
                           text-foreground hover:bg-accent"
                    :href="downloadUrl"
                    :aria-label="t('download')"
                    download
                >
                    <Download class="size-3.5" />
                </a>
            </Tooltip>
        </div>

        <p v-if="state === 'loading'" class="p-3 text-xs text-muted-foreground">
            {{ t("loading") }}
        </p>
        <p v-else-if="state === 'empty'" class="p-3 text-xs text-muted-foreground">
            {{ t("empty") }}
        </p>
        <div v-else-if="state === 'failed'" class="flex flex-col items-start gap-2 p-3 text-xs">
            <p class="text-destructive">{{ t(`errors.${error}`) }}</p>
            <Button v-if="error === 'stale'" size="sm" @click="unpinned = true">
                {{ t("errors.openCurrent") }}
            </Button>
            <Button v-else-if="retries(error)" size="sm" @click="load">
                {{ t("errors.retry") }}
            </Button>
        </div>
        <!-- Scrolls without the operating system's bar; the thumb is drawn. -->
        <div v-else class="group/scroll relative min-h-0 flex-1">
            <div
                ref="scroller"
                class="mpa-plaintext-scroll scrollbar-none absolute inset-0 overflow-auto"
                @scroll.passive="onScroll"
            >
                <div ref="content">
                    <p v-if="!divided" class="border-b border-border px-3 py-1.5 text-xs text-muted-foreground">
                        {{ t("notDivided") }}
                    </p>
                    <template v-if="divided">
                        <div v-for="h in heldPieces" :key="h.index" :data-chunk="h.index">
                            <template v-for="piece in h.pieces" :key="piece.key">
                                <section
                                    :data-section-index="piece.index"
                                    :data-first-line="piece.firstLine"
                                    :class="piece.index === citedIndex ? 'mpa-plaintext-cited' : ''"
                                >
                                    <template v-if="rendered">
                                        <div class="px-3 pt-2 text-[10px] text-muted-foreground tabular-nums">
                                            {{ t("lines", { first: piece.firstLine, last: lastLineOf(piece) }) }}
                                        </div>
                                        <HastView class="px-3 pb-2" :tree="treeOf(piece)" />
                                    </template>
                                    <template v-else>
                                        <div v-for="n in blankLines(piece)" :key="`b${n}`" class="mpa-plaintext-line" :data-line="n">
                                            <span class="mpa-plaintext-gutter">{{ n }}</span><span />
                                        </div>
                                        <div
                                            v-for="(segments, k) in segmentsOf(piece)"
                                            :key="k"
                                            class="mpa-plaintext-line"
                                            :data-line="k === 0 && piece.continued ? undefined : piece.firstLine + k"
                                        >
                                            <span class="mpa-plaintext-gutter">
                                                <Tooltip v-if="k === 0 && piece.continued" :text="t('continued')">
                                                    <span>↳</span>
                                                </Tooltip>
                                                <template v-else>{{ piece.firstLine + k }}</template>
                                            </span>
                                            <span class="mpa-plaintext-code"><template
                                                v-for="(segment, s) in segments"
                                                :key="s"
                                            ><mark v-if="segment.mark">{{ segment.text }}</mark><template
                                                v-else
                                            >{{ segment.text }}</template></template></span>
                                        </div>
                                    </template>
                                </section>
                            </template>
                        </div>
                    </template>
                    <template v-else>
                        <section v-for="piece in loosePieces" :key="piece.key" :data-first-line="piece.firstLine">
                            <HastView v-if="rendered" class="px-3 py-2" :tree="treeOf(piece)" />
                            <template v-else>
                                <div
                                    v-for="(segments, k) in segmentsOf(piece)"
                                    :key="k"
                                    class="mpa-plaintext-line"
                                    :data-line="k === 0 && piece.continued ? undefined : piece.firstLine + k"
                                >
                                    <span class="mpa-plaintext-gutter">{{ k === 0 && piece.continued ? "↳" : piece.firstLine + k }}</span>
                                    <span class="mpa-plaintext-code"><template
                                        v-for="(segment, s) in segments"
                                        :key="s"
                                    ><mark v-if="segment.mark">{{ segment.text }}</mark><template
                                        v-else
                                    >{{ segment.text }}</template></template></span>
                                </div>
                            </template>
                        </section>
                    </template>
                    <p v-if="busy" class="px-3 py-2 text-xs text-muted-foreground">{{ t("loadingMore") }}</p>
                </div>
            </div>
            <ScrollThumb :target="scroller" :content="content" />
        </div>
    </div>
</template>
