<script setup lang="ts">
/**
 * The PDF reader — page navigation, zoom, in-document search, citation
 * highlighting and quoting into the chat.
 *
 * This used to be the HOST's (`components/pdf/PdfDocumentView.vue`), and that
 * was the honest answer to a fair question: what a plugin's viewer could reach
 * was not enough to build it. It could not ask for the searchable copy of a
 * scan, it could not ship the worker pdf.js decodes on, it did not know where
 * the host wanted it or whether the keyboard was its to take, and it had
 * nowhere to hand a quote. Each of those is now something the contract carries
 * (`ui_sdk 2`, `presentation.ui.assets`, `?rendition=`), so the reader lives
 * where every other viewer does: in the plugin that claims the format.
 *
 * Nothing here reaches into the application. `vue`, `vue-i18n` and the colour
 * tokens are shared; the components, stores and messages are not, which is why
 * this package carries its own small `Button`, `Input` and `ScrollThumb`. A
 * third party writing a reader for a format we have never heard of copies this
 * file and changes what it decodes.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import { onKeyStroke, useEventListener, useResizeObserver } from "@vueuse/core";
import {
    ChevronDown, ChevronUp, Download, FileX, Loader2, Maximize, Search,
    ZoomIn, ZoomOut,
} from "@lucide/vue";
import type { ViewerContext } from "@mpa/plugin-sdk";
import { usePluginHost } from "./host";
import { messages } from "./messages";
import PdfPage from "./PdfPage.vue";
import PdfSearchBar from "./PdfSearchBar.vue";
import { lastAtOrAbove, pageWatcher, type PageWatcher } from "./pageColumn";
import { pageOfNode } from "./selection";
import { useSelectionDrag } from "./selectionDrag";
import { anchorOn, pageAt, scrollDelta, type Point } from "./zoomAnchor";
import { SEARCHABLE, usePdfDocument } from "./usePdfDocument";
import Button from "./ui/Button.vue";
import Tooltip from "./ui/Tooltip.vue";
import Input from "./ui/Input.vue";
import ScrollThumb from "./ui/ScrollThumb.vue";

const props = defineProps<{
    /** Everything about this mount: the file, where the host would like the
     *  reader to be, what to paint there, whether it owns the keyboard, and
     *  whether there is anywhere to quote into. */
    view: ViewerContext;
}>();

const host = usePluginHost();
const { t } = useI18n({ useScope: "local", messages, fallbackLocale: "de" });

/**
 * The SEARCHABLE form of the file, pinned to the generation it was opened at.
 *
 * Not the original: 38 of the reports in this corpus are old scans with no text
 * layer at all, and what makes them readable — search, highlighting, quoting —
 * is the OCR'd copy a step derived. A kind nobody has produced is answered with
 * the file itself, so a scan awaiting OCR still shows, unsearchable, rather
 * than 404ing in the reader.
 *
 * The pin can be DROPPED, by a person: a citation into a since-replaced
 * generation answers 409, which is right — a pinned request must fail loudly
 * rather than quietly be something else — and the reader then offers the
 * current bytes as a choice. Opening them is not the cited generation, and
 * the person clicking knows that, because the message just said so.
 */
const unpinned = ref(false);
watch(() => props.view.file.id, () => (unpinned.value = false));
const source = computed(() => host.contentUrl(props.view.file.id, {
    rendition: SEARCHABLE,
    version: unpinned.value ? undefined : props.view.file.version,
}));

const pdf = usePdfDocument({ url: source });

const totalPages = computed(() => pdf.numPages.value || 0);
const zoomPct = computed(() => Math.round(pdf.scale.value * 100));

/** Where the host would like the reader, and what to paint while it is there.
 *  Reactive on purpose: a second citation into an already-open report changes
 *  both without this component being remounted. */
const wanted = computed(() => {
    const page = props.view.focus.value?.item?.locator?.page_no;
    return typeof page === "number" && page > 0 ? page : 1;
});
const citationTerms = computed<string[]>(() => [...(props.view.focus.value?.terms ?? [])]);
/** The sentences the clicked claim rests on (ui_sdk 2.3), painted on the cited
 *  page only: a sentence stands in a report once, and the same wording on
 *  another page is not what the answer cited. A host speaking 2.2 sends none. */
const citationPassages = computed<string[]>(() => [...(props.view.focus.value?.passages ?? [])]);
const NO_PASSAGES: string[] = [];

// The active hit's page/local index → the page component that owns the hit.
function activeLocalFor(pageNumber: number): number {
    const m = pdf.activeMatch.value;
    return m && m.page === pageNumber ? m.local : -1;
}

// ---- Scroll viewport plumbing (page tracking, page jump, fit) -------------
const viewportHost = ref<HTMLElement | null>(null);
const scrollRoot = ref<HTMLElement | null>(null);
/** The column of pages inside the scroller — watched by the drawn scrollbar,
 *  because this is what changes height when a page renders or the zoom moves. */
const pageColumn = ref<HTMLElement | null>(null);
const currentPage = ref(1);

function pageEl(n: number): HTMLElement | null {
    return scrollRoot.value?.querySelector<HTMLElement>(`[data-page='${n}']`) ?? null;
}

function scrollToPage(n: number, block: ScrollLogicalPosition = "start") {
    pageEl(n)?.scrollIntoView({ block, behavior: "auto" });
}

/** The column's pages, in order: page n is child n - 1. */
function pageEls(): HTMLCollection | null {
    return pageColumn.value?.children ?? null;
}

/** Index of the last page whose top is at or above `y`, by bisection
 *  (pageColumn): a dozen measurements, however long the report. */
function pageIndexAt(pages: HTMLCollection, y: number): number {
    return lastAtOrAbove(pages.length, (i) => pages[i].getBoundingClientRect().top, y);
}

let ticking = false;
function onScroll() {
    if (ticking || !scrollRoot.value) return;
    ticking = true;
    requestAnimationFrame(() => {
        ticking = false;
        const root = scrollRoot.value;
        const pages = pageEls();
        if (!root || !pages?.length) return;
        const mid = root.getBoundingClientRect().top + root.clientHeight * 0.4;
        currentPage.value = pageIndexAt(pages, mid) + 1;
    });
}
useEventListener(scrollRoot, "scroll", onScroll);

/** One observer for the whole column, made once the scroller exists. */
const watcher = shallowRef<PageWatcher | null>(null);
watch(scrollRoot, (root) => {
    watcher.value?.disconnect();
    watcher.value = root ? pageWatcher(root) : null;
});
onBeforeUnmount(() => watcher.value?.disconnect());

/**
 * Tell the host which page is on screen.
 *
 * The column header names the open place and the composer offers "quote what I
 * am looking at" — both questions only the viewer can answer. Reported on
 * change and not per frame, which is what the scroll tracker above already
 * throttles it to.
 */
watch([currentPage, () => props.view.file.id], () => {
    props.view.showing({ label: t("quote.page", {
        doc: props.view.file.name, page: currentPage.value,
    }) });
});

/** The page column's padding, plus a little breathing room. */
const GUTTER = 28;

/** Whether the page is at the width of its column, as opposed to a zoom
 *  somebody chose. Fitted is the state a reader opens in, and the state a
 *  column that changes width should keep: every one of these columns has a
 *  drag handle beside it and the whole workbench re-divides itself whenever a
 *  chat opens or closes, and a page fitted to the old width is then either cut
 *  off at the right or floating in a strip of white — until somebody finds
 *  the fit button. A zoom somebody chose is left alone, whatever the column
 *  does. */
let fitted = true;
let fittedTo = 0;

function fitWidth() {
    const base = pdf.baseSize.value;
    if (!base || !scrollRoot.value) return;
    fittedTo = scrollRoot.value.clientWidth;
    pdf.setScale((fittedTo - GUTTER) / base.width);
    fitted = true;
}

/**
 * Change the scale and keep the spot under `point` where it is (zoomAnchor):
 * the page under the pointer for a pinch or Ctrl+wheel, the middle of the
 * view for the buttons. The page boxes take their new size in the same flush
 * as the scale (PdfPage `box`), so after `nextTick` the anchor page is
 * measured at its new size and the scroller moves before the frame is drawn.
 */
function zoomHeld(change: () => void, point?: Point) {
    const root = scrollRoot.value;
    const column = pageColumn.value;
    const before = pdf.scale.value;
    if (!root || !column) {
        change();
        return;
    }
    const view = root.getBoundingClientRect();
    const at = point ?? { x: view.left + view.width / 2, y: view.top + view.height / 2 };
    const hit = pageAt(pagesAround(at), at);
    change();
    if (!hit || pdf.scale.value === before) return;
    const anchor = anchorOn(hit.page, hit.box, at);
    void nextTick(() => {
        const el = column.querySelector<HTMLElement>(`[data-page="${anchor.page}"]`);
        if (!el) return;
        const delta = scrollDelta(anchor, el.getBoundingClientRect());
        root.scrollLeft += delta.x;
        root.scrollTop += delta.y;
    });
}

/** The two pages the point can be nearest to: the last one starting above
 *  it and the one after. Measuring every page of the column on each zoom
 *  frame cost a long report its pinch. */
function pagesAround(at: Point): { page: number; box: DOMRect }[] {
    const pages = pageEls();
    if (!pages?.length) return [];
    const i = pageIndexAt(pages, at.y);
    return [i, i + 1]
        .filter((j) => j < pages.length)
        .map((j) => ({ page: j + 1, box: pages[j].getBoundingClientRect() }));
}

function zoomIn() {
    fitted = false;
    zoomHeld(() => pdf.zoomIn());
}

function zoomOut() {
    fitted = false;
    zoomHeld(() => pdf.zoomOut());
}

// Refitted only when the column's width really moved: the scale change of a
// fit reflows the page column, and an observer that refitted on every
// notification would chase its own tail.
useResizeObserver(scrollRoot, () => {
    const root = scrollRoot.value;
    if (!fitted || !root || root.clientWidth === fittedTo) return;
    fitWidth();
});

// ---- Zoom via pointer: Ctrl+wheel and trackpad/touch pinch -----------------
// Browsers deliver trackpad pinch as a wheel event with ctrlKey set, so the
// same handler covers Ctrl+scroll and two-finger trackpad pinch; both must
// preventDefault (non-passive listener) to suppress the browser's own zoom.
// Coalesce to one scale update per frame: a trackpad pinch can deliver several
// wheel events within a single frame, and each applied scale change reflows the
// page column — so accumulate the delta and commit once per rAF, held at the
// pointer of the latest event (zoomHeld).
let pendingScale = 0;
let pendingAt: Point | undefined;
let wheelRaf = 0;
function zoomNextFrame(scale: number, at: Point) {
    fitted = false;
    pendingScale = scale;
    pendingAt = at;
    if (wheelRaf) return;
    wheelRaf = requestAnimationFrame(() => {
        wheelRaf = 0;
        const next = pendingScale;
        zoomHeld(() => pdf.setScale(next), pendingAt);
        pendingScale = 0;
    });
}
function onWheel(e: WheelEvent) {
    if (!e.ctrlKey) return;
    e.preventDefault();
    // A mouse wheel notch is ~100 px, a pinch a few px per event; clamped, a
    // notch is about one button step (x1.2) rather than a jump to a third.
    const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
    const step = Math.max(-20, Math.min(20, dy));
    zoomNextFrame((pendingScale || pdf.scale.value) * Math.exp(-step * 0.01), { x: e.clientX, y: e.clientY });
}
useEventListener(viewportHost, "wheel", onWheel, { passive: false });

// Safari (macOS) delivers a trackpad pinch as gesture events, not as a
// Ctrl+wheel: `scale` is relative to where the gesture started.
type GestureLike = Event & { scale: number; clientX: number; clientY: number };
let gestureScale = 0;
function onGestureStart(e: Event) {
    e.preventDefault();
    gestureScale = pdf.scale.value;
}
function onGestureChange(e: Event) {
    const g = e as GestureLike;
    e.preventDefault();
    if (!gestureScale) return;
    zoomNextFrame(gestureScale * g.scale, { x: g.clientX, y: g.clientY });
}
function onGestureEnd(e: Event) {
    e.preventDefault();
    gestureScale = 0;
}
useEventListener(viewportHost, "gesturestart", onGestureStart, { passive: false });
useEventListener(viewportHost, "gesturechange", onGestureChange, { passive: false });
useEventListener(viewportHost, "gestureend", onGestureEnd, { passive: false });

// Touchscreen pinch (two fingers): scale from the distance between them, held
// at the point between them.
let pinchDist = 0;
let pinchScale = 1;
function touchDist(t: TouchList): number {
    return Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
}
function onTouchStart(e: TouchEvent) {
    if (e.touches.length === 2) {
        pinchDist = touchDist(e.touches);
        pinchScale = pdf.scale.value;
    }
}
function onTouchMove(e: TouchEvent) {
    if (e.touches.length !== 2 || !pinchDist) return;
    e.preventDefault();
    const t = e.touches;
    zoomNextFrame((pinchScale * touchDist(t)) / pinchDist, {
        x: (t[0].clientX + t[1].clientX) / 2,
        y: (t[0].clientY + t[1].clientY) / 2,
    });
}
function onTouchEnd(e: TouchEvent) {
    if (e.touches.length < 2) pinchDist = 0;
}
useEventListener(viewportHost, "touchstart", onTouchStart, { passive: false });
useEventListener(viewportHost, "touchmove", onTouchMove, { passive: false });
useEventListener(viewportHost, "touchend", onTouchEnd);

/**
 * A new document: fit it to the column BEFORE its pages are laid out.
 *
 * `baseSize` arrives in the same tick as `loading` goes false and this runs
 * before the re-render, so the first frame of the page column is already at the
 * scale it will keep. Fitting afterwards meant a frame at 100 % — wider than
 * the column on most reports — with a horizontal scrollbar that vanished again
 * a moment later, which is what this looked like from the outside.
 */
watch(
    () => pdf.baseSize.value,
    async (base) => {
        if (!base) return;
        fitWidth();
        await nextTick();
        goToWantedPage();
    },
);

// Re-jump when only the wanted page changes (same document, e.g. a second
// citation into an already-open report).
watch(wanted, () => goToWantedPage());

function goToWantedPage() {
    const page = wanted.value;
    currentPage.value = page;
    scrollToPage(page);
    // A document whose pages are not all page 1's size still settles a little
    // after this — every page reserves the document's box until its own proxy
    // arrives. Re-align once it has.
    window.setTimeout(() => scrollToPage(page), 200);
}

// Search navigation: make the active hit's page visible so it renders and the
// PdfPage can centre the exact hit.
watch(
    () => pdf.activeMatch.value,
    (m) => {
        if (m) scrollToPage(m.page, "nearest");
    },
);

// ---- In-document search ---------------------------------------------------
const searchOpen = ref(false);
const searchBar = ref<InstanceType<typeof PdfSearchBar> | null>(null);
watch(searchOpen, (open) => {
    if (open) nextTick(() => searchBar.value?.focus());
});
// The search counts over every page's text, which is read only from here on
// (usePdfDocument `wantText`) — and again for a document loaded while open.
watch([searchOpen, () => pdf.doc.value], ([open]) => {
    if (open) pdf.wantText();
});
function toggleSearch() {
    searchOpen.value = !searchOpen.value;
}
function closeSearch() {
    searchOpen.value = false;
    pdf.query.value = "";
}

// Ctrl/Cmd+F opens in-document search, overriding the browser find — but only
// while this mount is the one keyboard input belongs to. Grabbing it from a
// column where somebody is actually typing would be worse than not offering it.
onKeyStroke("f", (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey) return;
    if (!props.view.active.value) return;
    e.preventDefault();
    searchOpen.value = true;
    nextTick(() => searchBar.value?.focus());
});

// ---- Quoting a passage into the chat --------------------------------------
/** Where a selection sits. The pages carry their number in `data-page`, which
 *  is the whole value of quoting out of a report: the agent gets the passage
 *  AND the page it has to cite. */
function resolveQuote(range: Range) {
    const from = pageOfNode(range.startContainer) ?? currentPage.value;
    const to = pageOfNode(range.endContainer) ?? from;
    const doc = props.view.file.name;
    return {
        page: from,
        label: to > from
            ? t("quote.pages", { doc, from, to })
            : t("quote.page", { doc, page: from }),
    };
}

function citation(passage: { page: number; text: string }) {
    return {
        fileId: props.view.file.id,
        file: props.view.file.name,
        page: passage.page,
        text: passage.text,
    };
}

/** A selection dragged out of the page column: the host puts it on the drag,
 *  so a drop on a composer arrives as the quote `view.cite` would make — with
 *  the report and the page, which is all a bare text drag loses. The reader
 *  draws no button for this (the pill over a selection went on 2026-09-26);
 *  the drag is the one way a passage leaves it. */
useSelectionDrag(viewportHost, resolveQuote, (event, passage) => {
    // Only where a quote has somewhere to go: on a surface with no composer
    // (the file preview under Projekte) the drag stays the browser's own.
    if (!props.view.quotable) return;
    // Optional on purpose: `dragQuote` arrived in ui_sdk 2.2, and only a MAJOR
    // mismatch stops a host from loading this module. On a 2.x host that
    // predates it the drag stays the browser's own — less, not broken.
    props.view.dragQuote?.(event, citation(passage));
});

function goPage(n: number) {
    const clamped = Math.min(Math.max(1, n), totalPages.value || 1);
    currentPage.value = clamped;
    scrollToPage(clamped);
}

onMounted(() => {
    props.view.showing({ label: t("quote.page", {
        doc: props.view.file.name, page: 1,
    }) });
});
</script>

<template>
    <div class="flex h-full min-w-0 flex-col">
        <!-- Page / zoom / search / download controls.

             Three groups on one row where there is room and on two where there
             is not. The column this reads in is resizable down to a width that
             does not hold them, and without the wrap the last group went off
             the right edge and was clipped — the download and the search, on
             the narrow column somebody chose because they were reading rather
             than searching.

             Each GROUP stays whole (`shrink-0`) and moves as a unit: a page
             number pushed away from its two arrows is worse than a second row.

             What the groups do NOT carry any more is a rule between them. A
             `border-l` is the one piece of separation that cannot survive a
             line break — the group that starts the second row wears it at the
             left edge, in front of nothing, and it reads as a mistake. The gap
             does the same work at every width: `gap-x-3` between the groups
             against `gap-0.5` inside them is a six-fold difference, which is
             what made the grouping legible before the rules were there to
             confirm it. -->
        <div
            class="flex shrink-0 flex-wrap items-center justify-center gap-x-3 gap-y-1
                   border-b border-border px-2 py-1.5"
        >
            <div class="flex shrink-0 items-center gap-0.5">
                <Button
                    size="icon"
                    :disabled="currentPage <= 1"
                    :tooltip="t('prevPage')"
                    @click="goPage(currentPage - 1)"
                >
                    <ChevronUp class="size-4" />
                </Button>
                <Input
                    class="w-11 text-center tabular-nums"
                    :model-value="currentPage"
                    :aria-label="t('pageInput')"
                    @change="(e: Event) => goPage(Number((e.target as HTMLInputElement).value))"
                    @keydown.enter="(e: Event) => goPage(Number((e.target as HTMLInputElement).value))"
                />
                <span class="whitespace-nowrap text-xs text-muted-foreground">
                    {{ t("pageOf", { total: totalPages }) }}
                </span>
                <Button
                    size="icon"
                    :disabled="currentPage >= totalPages"
                    :tooltip="t('nextPage')"
                    @click="goPage(currentPage + 1)"
                >
                    <ChevronDown class="size-4" />
                </Button>
            </div>

            <div class="flex shrink-0 items-center gap-0.5">
                <Button size="icon" :tooltip="t('zoomOut')" @click="zoomOut()">
                    <ZoomOut class="size-4" />
                </Button>
                <span class="w-10 text-center text-xs tabular-nums text-muted-foreground">
                    {{ zoomPct }}%
                </span>
                <Button size="icon" :tooltip="t('zoomIn')" @click="zoomIn()">
                    <ZoomIn class="size-4" />
                </Button>
                <Button size="icon" :tooltip="t('fitWidth')" @click="fitWidth()">
                    <Maximize class="size-4" />
                </Button>
            </div>

            <div class="flex shrink-0 items-center gap-0.5">
                <Button
                    size="icon"
                    :variant="searchOpen ? 'outline' : 'ghost'"
                    :tooltip="t('openSearch')"
                    @click="toggleSearch()"
                >
                    <Search class="size-4" />
                </Button>
                <!-- The ORIGINAL, not the searchable copy: a download is the
                     document as it is filed, and an OCR'd derivative under the
                     same name would be a different file in somebody's mail. -->
                <Tooltip :text="t('download')">
                    <a
                        class="inline-flex size-7 items-center justify-center rounded-md
                               text-muted-foreground hover:bg-accent hover:text-accent-foreground"
                        :href="host.contentUrl(view.file.id, { version: view.file.version, download: true })"
                        :download="view.file.name"
                        :aria-label="t('download')"
                    >
                        <Download class="size-4" />
                    </a>
                </Tooltip>
            </div>
        </div>

        <!-- In-document search bar (toggled from the control bar above) -->
        <PdfSearchBar
            v-if="searchOpen"
            ref="searchBar"
            v-model="pdf.query.value"
            :count="pdf.matchCount.value"
            :current="pdf.matchCount.value ? pdf.activeIndex.value + 1 : 0"
            :no-text-layer="pdf.hasTextLayer.value === false"
            :reading="pdf.hasTextLayer.value === null"
            @next="pdf.nextMatch()"
            @prev="pdf.prevMatch()"
            @close="closeSearch"
        />

        <!-- Rendered pages.

             The scroller is here in every state of the document, at its full
             size, and the two other states are drawn OVER it. It used to be the
             third branch of a v-if, which meant the box that scrolls came into
             existence together with the pages — and brought its scrollbar with
             it, at the same moment the pages were still finding their size. -->
        <div class="relative min-h-0 flex-1 bg-muted/40">
            <div ref="viewportHost" class="group/scroll h-full w-full">
                <!-- No OS bar: the application hides it everywhere and draws a
                     thin one of its own, so the native one reads as a piece of
                     another program (see ui/ScrollThumb.vue). Sideways there is
                     no bar at all, which is what the app does elsewhere too —
                     you only get there by zooming in, and the wheel and the
                     drag still work. The end of the report keeps the wheel:
                     it does not scroll the page around the reader. -->
                <div ref="scrollRoot" class="scrollbar-none h-full w-full overflow-auto overscroll-contain">
                    <!-- As wide as its widest page (w-max), never narrower
                         than the view: a page zoomed wider than the column
                         keeps its padding on the right too, so the zoom can
                         hold a point near the right edge (zoomAnchor). -->
                    <div ref="pageColumn" class="flex w-max min-w-full flex-col items-center gap-3 p-3">
                        <template v-if="pdf.doc.value">
                            <!-- v-memo: the toolbar re-renders this component on
                                 every page the scroll passes, and without it each
                                 time compared every page of the report again. -->
                            <PdfPage
                                v-for="n in pdf.numPages.value"
                                :key="`${view.file.id}-${n}`"
                                v-memo="[pdf.doc.value, pdf.baseSize.value, pdf.scale.value, pdf.query.value,
                                         citationTerms, n === wanted ? citationPassages : NO_PASSAGES,
                                         activeLocalFor(n), watcher]"
                                :doc="pdf.doc.value"
                                :page-number="n"
                                :base="pdf.baseSize.value!"
                                :scale="pdf.scale.value"
                                :query="pdf.query.value"
                                :citation-terms="citationTerms"
                                :evidence="n === wanted ? citationPassages : NO_PASSAGES"
                                :active-local="activeLocalFor(n)"
                                :watcher="watcher"
                            />
                        </template>
                    </div>
                </div>
                <ScrollThumb :target="scrollRoot" :content="pageColumn" />
            </div>

            <p
                v-if="pdf.loading.value"
                class="absolute inset-0 flex items-center justify-center gap-2
                       text-sm text-muted-foreground"
            >
                <Loader2 class="size-4 animate-spin" />
                {{ pdf.progress.value === null
                    ? t("loading")
                    : t("loadingShare", { pct: Math.round(pdf.progress.value * 100) }) }}
            </p>
            <div
                v-else-if="pdf.error.value"
                class="absolute inset-0 flex flex-col items-center justify-center gap-2
                       p-6 text-center text-sm text-muted-foreground"
            >
                <FileX class="size-6" />
                <p>{{ t(`errors.${pdf.error.value}`) }}</p>
                <!-- A stale pin has a way forward: the file exists, only the
                     cited generation is gone. Nothing else here does — a
                     missing file or a signed-out session is not this
                     component's to repair. -->
                <!-- A stalled load is worth one more try by hand: the bytes are
                     there, the connection that carried them broke. -->
                <Button
                    v-if="pdf.error.value === 'stalled'"
                    variant="outline"
                    size="sm"
                    @click="pdf.reload()"
                >
                    {{ t("errors.retry") }}
                </Button>
                <Button
                    v-if="pdf.error.value === 'stale'"
                    variant="outline"
                    size="sm"
                    @click="unpinned = true"
                >
                    {{ t("errors.openCurrent") }}
                </Button>
            </div>
        </div>
    </div>
</template>
