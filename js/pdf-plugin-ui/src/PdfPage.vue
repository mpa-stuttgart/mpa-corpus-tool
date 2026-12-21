<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import {
    TextLayer,
    type PageViewport,
    type PDFDocumentProxy,
    type PDFPageProxy,
    type RenderTask,
} from "./pdfjs";
import { findEvidence } from "./evidence";
import { findLoose, type LooseMatch } from "./looseMatch";
import type { PageWatcher, Zone } from "./pageColumn";
import { findMatches, joinTextItems, matchItemRanges } from "./pdfSearch";
import type { PageSize } from "./usePdfDocument";

const props = defineProps<{
    doc: PDFDocumentProxy;
    pageNumber: number;
    scale: number;
    /** The document's own page box at scale 1 (page 1), for the moment before
     *  this page's proxy has arrived. Guessing A4 here instead meant every page
     *  in the document changed size once, early, and all at slightly different
     *  moments: the column reflowed page by page and the scrollbar came and
     *  went with it. A document whose pages differ still settles — it settles
     *  from something close rather than from a guess. */
    base: PageSize;
    /** Current in-document search query (empty → no highlights). */
    query: string;
    /** Citation highlight terms (from the clicked source); painted persistently. */
    citationTerms: string[];
    /** The sentences the clicked claim rests on (`PluginFocus.passages`), for
     *  the cited page only — every other page gets none. Painted instead of
     *  the terms where at least one stands on this page; where none does, the
     *  terms are painted as before, so a reading that differs from this text
     *  layer never leaves the page bare. */
    evidence: string[];
    /** Index of the active hit on this page, or -1 if none active here. */
    activeLocal: number;
    /** The column's observer (pageColumn): says when this page comes near
     *  the view, to be drawn, and when it is far enough away to give its
     *  raster back. Null until the scroller exists. */
    watcher: PageWatcher | null;
}>();

const rootEl = ref<HTMLElement | null>(null);
const canvasEl = ref<HTMLCanvasElement | null>(null);
const textLayerEl = ref<HTMLElement | null>(null);
const highlightEl = ref<HTMLElement | null>(null);

const page = shallowRef<PDFPageProxy | null>(null);
const rendered = ref(false);
const visible = ref(false);

// The scale the canvas bitmap and text layer were actually rasterised at (0 =
// nothing rendered yet). `props.scale` is the *target* the user is zooming to;
// the two diverge during a zoom gesture and reconverge once it settles.
const renderScale = ref(0);
// Viewport at `renderScale` — drives the intrinsic (pre-transform) size of the
// canvas/text-layer wrapper.
const renderViewport = shallowRef<PageViewport | null>(null);

// Cheap page geometry at the *target* scale (pure math, no raster) — sizes the
// outer page box so neighbours reflow to the target zoom immediately.
const displayViewport = computed<PageViewport | null>(() =>
    page.value ? page.value.getViewport({ scale: props.scale }) : null,
);

/** The box this page occupies in the column: its own once known, the
 *  document's until then. Never absent, so the column's height is right from
 *  the first frame and the scroll geometry does not move under the reader. */
const box = computed(() => {
    const vp = displayViewport.value;
    return vp
        ? { w: Math.floor(vp.width), h: Math.floor(vp.height) }
        : {
            w: Math.floor(props.base.width * props.scale),
            h: Math.floor(props.base.height * props.scale),
        };
});

// Bridge factor: how much to CSS-scale the already-rendered bitmap so it fills
// the target box while a crisp re-raster is still pending. Exactly 1 when
// settled — the common, transform-free case.
const bridgeScale = computed(() => (renderScale.value ? props.scale / renderScale.value : 1));

// Text layer output kept for the search painter: item strings (for matching) and
// the aligned DOM spans (for geometry). Rebuilt on every (re)render.
let textInfo: { text: string; starts: number[]; divs: HTMLElement[] } | null = null;
let renderTask: RenderTask | null = null;
let textLayer: TextLayer | null = null;
let stopWatching: (() => void) | null = null;
let unmounted = false;

// Re-raster is throttled, not per-frame: a continuous zoom (Ctrl+wheel / pinch
// fires dozens of scale changes a second) re-rasters on a fixed cadence while the
// CSS `bridgeScale` transform carries the frames in between. So the page keeps
// sharpening "from time to time" as you zoom rather than blurring until you stop,
// yet costs a handful of rasters a second instead of 60. A trailing tick always
// lands on the final resting scale, so it ends crisp.
const RENDER_INTERVAL = 150;
let renderTimer: number | null = null;
let lastRenderAt = 0;

function clearRenderTimer() {
    if (renderTimer !== null) {
        clearTimeout(renderTimer);
        renderTimer = null;
    }
}

/**
 * Ask for a raster at the current target scale. `immediate` (first appearance,
 * or nothing rendered yet) renders now; during a zoom the raster is throttled to
 * one per {@link RENDER_INTERVAL}, and `renderPage` reads the *live* scale when it
 * fires, so the pending tick always captures wherever the zoom has reached.
 */
function scheduleRender(immediate = false) {
    if (!visible.value || !page.value) return;
    if (immediate || renderScale.value === 0) {
        clearRenderTimer();
        lastRenderAt = Date.now();
        void renderPage();
        return;
    }
    if (renderTimer !== null) return; // one already queued within this interval
    const wait = Math.max(0, RENDER_INTERVAL - (Date.now() - lastRenderAt));
    renderTimer = window.setTimeout(() => {
        renderTimer = null;
        lastRenderAt = Date.now();
        void renderPage();
    }, wait);
}

async function renderPage() {
    const p = page.value;
    const canvas = canvasEl.value;
    const textDiv = textLayerEl.value;
    if (!p || !canvas || !textDiv) return;

    const scaleAtRender = props.scale;
    const vp = p.getViewport({ scale: scaleAtRender });

    cancelRender();

    const dpr = window.devicePixelRatio || 1;
    const cw = Math.floor(vp.width * dpr);
    const ch = Math.floor(vp.height * dpr);

    // Raster into a detached buffer, then blit in one synchronous step. The
    // visible canvas is never cleared to blank between zoom settles (which
    // resizing `canvas.width` would do), so there is no flash — the equivalent
    // of pdf.js keeping the previous canvas on screen until the new one is ready.
    const buffer = document.createElement("canvas");
    buffer.width = cw;
    buffer.height = ch;
    const task = p.render({
        canvas: buffer,
        viewport: vp,
        transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : undefined,
    });
    renderTask = task;
    try {
        await task.promise;
    } catch {
        return; // cancelled (re-render / unmount) — a newer render owns the page
    }
    if (renderTask !== task) return;

    canvas.width = cw;
    canvas.height = ch;
    canvas.style.width = `${Math.floor(vp.width)}px`;
    canvas.style.height = `${Math.floor(vp.height)}px`;
    canvas.getContext("2d")?.drawImage(buffer, 0, 0);

    // Publish the new raster geometry — `bridgeScale` snaps back to 1, dropping
    // the transient CSS transform now that the bitmap is crisp at the target.
    renderViewport.value = vp;
    renderScale.value = scaleAtRender;

    // Text layer for selection + search geometry. Positioned over the canvas.
    textDiv.replaceChildren();
    textDiv.style.setProperty("--total-scale-factor", String(scaleAtRender));
    textDiv.style.width = `${Math.floor(vp.width)}px`;
    textDiv.style.height = `${Math.floor(vp.height)}px`;
    const tl = new TextLayer({ textContentSource: p.streamTextContent(), container: textDiv, viewport: vp });
    textLayer = tl;
    try {
        await tl.render();
    } catch {
        return; // cancelled, like the raster above
    }
    if (textLayer !== tl) return;

    const itemsStr = tl.textContentItemsStr;
    textInfo = { ...joinTextItems(itemsStr), divs: tl.textDivs };
    rendered.value = true;
    paintHighlights();
}

function cancelRender() {
    renderTask?.cancel();
    renderTask = null;
    textLayer?.cancel();
    textLayer = null;
}

/**
 * Rebuild the highlight overlay from the rendered text-layer geometry. Two kinds,
 * painted into one layer for a consistent look:
 * - citation marks (`props.citationTerms`) — persistent yellow, underneath;
 * - in-document search hits (`props.query`) — amber, the active one emphasised,
 *   painted on top and scrolled into view.
 *
 * The typed query is matched literally: the user sees a hit count and must be
 * able to trust it. Citation terms and quoted passages come from elsewhere and
 * were never typed against this text layer, so they are matched loosely — the
 * layer glues its items together without spaces and hyphenates across lines,
 * which no exact needle survives (see lib/looseMatch).
 */
/** The evidence the page last scrolled to, so a repaint does not scroll again. */
let scrolledFor = "";
/** The search hit the page last scrolled to (query and hit), likewise. */
let scrolledForHit = "";

function paintHighlights() {
    const layer = highlightEl.value;
    const container = rootEl.value;
    if (!layer || !container) return;
    layer.replaceChildren();
    // The hit moved off this page: coming back to it is a new arrival.
    if (props.activeLocal < 0) scrolledForHit = "";
    if (!textInfo) return;

    const base = container.getBoundingClientRect();
    // The highlight layer lives inside the wrapper, so if a bridge transform is
    // active (repaint mid-zoom) client rects come back scaled — divide back into
    // the wrapper's own coordinate space, where the boxes are placed.
    const s = bridgeScale.value || 1;

    /** Paint every match of `needle`; `activeLocal` (search only) emphasises one. */
    function paint(needle: string, cls: string, activeLocal: number, loose = false) {
        const q = needle.trim();
        if (!q) return;
        const matches = loose ? findLoose(textInfo!.text, q) : findMatches(textInfo!.text, q);
        paintRanges(matches, cls, activeLocal);
    }

    /** Paint character ranges of the page text; returns the first box drawn. */
    function paintRanges(matches: LooseMatch[], cls: string, activeLocal: number): HTMLElement | null {
        let first: HTMLElement | null = null;
        matches.forEach((match, local) => {
            const active = local === activeLocal;
            let firstRect: HTMLElement | null = null;
            for (const part of matchItemRanges(match, textInfo!.starts)) {
                const node = textInfo!.divs[part.itemIndex]?.firstChild;
                if (!node || node.nodeType !== Node.TEXT_NODE) continue;
                const range = document.createRange();
                const len = node.textContent?.length ?? 0;
                range.setStart(node, Math.min(part.from, len));
                range.setEnd(node, Math.min(part.to, len));
                for (const r of range.getClientRects()) {
                    const box = document.createElement("div");
                    box.className = active ? `${cls} pdf-hit-active` : cls;
                    box.style.left = `${(r.left - base.left) / s}px`;
                    box.style.top = `${(r.top - base.top) / s}px`;
                    box.style.width = `${r.width / s}px`;
                    box.style.height = `${r.height / s}px`;
                    layer!.appendChild(box);
                    firstRect ??= box;
                }
            }
            // Once per hit, like the evidence below: a zoom repaints this
            // page every RENDER_INTERVAL, and scrolling back to the hit each
            // time pulled the page away from where the reader zoomed.
            const hitKey = `${props.query}\u0000${activeLocal}`;
            if (active && firstRect && hitKey !== scrolledForHit) {
                scrolledForHit = hitKey;
                firstRect.scrollIntoView({ block: "center", behavior: "smooth" });
            }
            first ??= firstRect;
        });
        return first;
    }

    // The sentences the claim rests on, where they stand on this page. Found,
    // they are the highlight and the terms stay off: the search words would
    // light every other mention of the same property and bury the one sentence
    // the answer cites. Brought into view once per click, not on every repaint
    // (a zoom repaints, and must not yank the page back).
    const evidence = props.evidence.length ? findEvidence(textInfo.text, props.evidence) : [];
    if (evidence.length) {
        const first = paintRanges(evidence, "pdf-cite pdf-evidence", -1);
        const key = props.evidence.join("\u0000");
        if (first && key !== scrolledFor) {
            scrolledFor = key;
            first.scrollIntoView({ block: "center", behavior: "smooth" });
        }
        paint(props.query, "pdf-hit", props.activeLocal);
        return;
    }

    // De-duplicate citation terms case-insensitively (distinct terms, never active).
    const seen = new Set<string>();
    for (const term of props.citationTerms) {
        const key = term.trim().toLowerCase();
        if (!key || seen.has(key)) continue;
        seen.add(key);
        paint(term, "pdf-cite", -1, true);
    }
    paint(props.query, "pdf-hit", props.activeLocal);
}

/**
 * Give the raster back: a page far from the view keeps its box and nothing
 * else. Its canvas held the page at full resolution (some 10 MB on a fitted
 * high-density screen) and its text layer thousands of spans, and both stayed
 * until the report closed, so reading through a long report piled up every
 * page it passed. pdf.js drops what it kept for drawing the page too; coming
 * back draws it again. The proxy stays: it is small, and its box is what
 * keeps the column's height right.
 */
function release() {
    const drawn = renderScale.value !== 0 || renderTask !== null || textLayer !== null;
    clearRenderTimer();
    cancelRender();
    if (!drawn) return;
    const canvas = canvasEl.value;
    if (canvas) {
        canvas.width = 0;
        canvas.height = 0;
    }
    textLayerEl.value?.replaceChildren();
    highlightEl.value?.replaceChildren();
    textInfo = null;
    rendered.value = false;
    renderScale.value = 0;
    renderViewport.value = null;
    page.value?.cleanup();
}

function onZone(zone: Zone, inside: boolean) {
    if (zone === "near") visible.value = inside;
    else if (!inside) release();
}

function watchZones() {
    stopWatching?.();
    stopWatching = props.watcher && rootEl.value ? props.watcher.observe(rootEl.value, onZone) : null;
}

/** The page's proxy, asked for when the page first comes near the view.
 *  Asked for by every page on mount, a long report sent pdf.js one request
 *  per page before anybody had scrolled; until it arrives the page holds the
 *  document's box (`base`). */
async function fetchPage() {
    if (page.value) return;
    try {
        const p = await props.doc.getPage(props.pageNumber);
        if (!unmounted) page.value = p;
    } catch {
        // The document was closed under it; the reader is loading another.
    }
}

watch(() => props.watcher, watchZones);
onMounted(watchZones);

onBeforeUnmount(() => {
    unmounted = true;
    stopWatching?.();
    clearRenderTimer();
    cancelRender();
    page.value?.cleanup();
});

watch(visible, (near) => {
    if (near) void fetchPage();
});

// First appearance (scrolled into range): raster immediately at the current scale.
watch([visible, page], () => scheduleRender(true));

// Zoom: raster is debounced — the CSS bridge transform carries the intervening
// frames, so we don't re-raster every wheel/pinch tick.
watch(() => props.scale, () => scheduleRender());

// Repaint highlights when the query, the active hit, or the citation terms change.
watch([() => props.query, () => props.activeLocal, () => props.citationTerms.join(""),
       () => props.evidence.join("\u0000")], () => {
    if (rendered.value) paintHighlights();
});
</script>

<template>
    <div
        ref="rootEl"
        class="pdf-page relative mx-auto overflow-hidden bg-white shadow-sm"
        :style="{
            width: `${box.w}px`,
            height: `${box.h}px`,
            // Let the browser skip layout/paint of off-screen pages: on a long
            // document a zoom would otherwise reflow every page's box each tick.
            // The explicit height above keeps scroll geometry correct while skipped.
            contentVisibility: 'auto',
            containIntrinsicSize: `${box.w}px ${box.h}px`,
        }"
        :data-page="pageNumber"
    >
        <!-- Bitmap + text layer live at `renderScale`; the wrapper is CSS-scaled
             by `bridgeScale` (1 when settled) to bridge to the target zoom
             without a re-raster. -->
        <div
            class="absolute left-0 top-0 origin-top-left"
            :style="{
                width: renderViewport ? `${Math.floor(renderViewport.width)}px` : undefined,
                height: renderViewport ? `${Math.floor(renderViewport.height)}px` : undefined,
                transform: bridgeScale === 1 ? undefined : `scale(${bridgeScale})`,
            }"
        >
            <canvas ref="canvasEl" class="block" />
            <div ref="textLayerEl" class="pdf-text-layer" />
            <div ref="highlightEl" class="pointer-events-none absolute inset-0" />
        </div>
    </div>
</template>

<!-- Unscoped: pdf.js creates the text-layer spans imperatively, so scoped
     styles (which key off compile-time data attributes) would never match them.
     Rules are namespaced under .pdf-text-layer / .pdf-hit to avoid collisions.
     Minimal port of pdf.js's text-layer CSS (the full pdf_viewer.css pulls in
     editor-only image assets we don't ship). -->
<style>
.pdf-text-layer {
    position: absolute;
    inset: 0;
    overflow: clip;
    opacity: 1;
    line-height: 1;
    text-size-adjust: none;
    forced-color-adjust: none;
    transform-origin: 0 0;
    z-index: 1;
    --min-font-size: 1;
    --text-scale-factor: calc(var(--total-scale-factor) * var(--min-font-size));
    --min-font-size-inv: calc(1 / var(--min-font-size));
}
.pdf-text-layer :is(span, br) {
    color: transparent;
    position: absolute;
    white-space: pre;
    cursor: text;
    transform-origin: 0% 0%;
}
.pdf-text-layer > :not(.markedContent) {
    z-index: 1;
    --font-height: 0;
    font-size: calc(var(--text-scale-factor) * var(--font-height));
    --scale-x: 1;
    --rotate: 0deg;
    transform: rotate(var(--rotate)) scaleX(var(--scale-x)) scale(var(--min-font-size-inv));
}
.pdf-text-layer ::selection {
    background: color-mix(in srgb, var(--color-primary) 35%, transparent);
}
.pdf-cite {
    position: absolute;
    /* yellow-400 — a highlighter over the cited passage, and deliberately not
       the house amber: that colour says "this left the house", and a report of
       the holdings never did. */
    background: rgb(250 204 21 / 0.4);
    border-radius: 2px;
    z-index: 2;
}
/* The sentence a claim rests on: the same highlighter, a shade stronger and
   underlined, so it reads as THE passage and not as one more matched word. */
.pdf-evidence {
    background: rgb(250 204 21 / 0.55);
    box-shadow: inset 0 -2px 0 rgb(202 138 4 / 0.9);
}
.pdf-hit {
    position: absolute;
    background: rgb(56 189 248 / 0.4); /* sky-400 — in-document search hits */
    border-radius: 2px;
    z-index: 3;
}
.pdf-hit-active {
    background: rgb(14 165 233 / 0.55); /* sky-500 — the current hit */
    outline: 1px solid rgb(2 132 199);
}
</style>
