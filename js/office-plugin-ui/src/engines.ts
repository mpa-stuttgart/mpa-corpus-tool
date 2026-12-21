/**
 * The three drawing engines behind one face.
 *
 * `@silurus/ooxml` draws a Word document, a presentation and a workbook with
 * three different viewers — a scrolling column of pages, a scrolling column of
 * slides, a grid with sheet tabs — and each counts, navigates and searches in
 * its own terms. The reader around them asks five questions of all three
 * (where am I, how many are there, go there, find this, what is selected), so
 * this answers them once per engine and the component never asks which one it
 * holds.
 *
 * Each engine is IMPORTED on first use. The parsers are WebAssembly and the
 * renderers are large; a person who opens a workbook should not download the
 * presentation engine to do it.
 */
import type { Format } from "./items";

export interface Surface {
    readonly format: Format;
    /** Pages, slides or sheets. For a Word document this is what the layout
     *  has produced so far, which grows while a long one is paginated. */
    count(): number;
    /** Where the reader is, zero-based. */
    position(): number;
    /** Sheet names, in order; empty for the other two. */
    names(): readonly string[];
    go(index: number): Promise<void>;
    zoomIn(): void;
    zoomOut(): void;
    fit(): void;
    /** Highlight every occurrence; the number found. */
    find(query: string): Promise<number>;
    /** Step to the next/previous occurrence and show it; where it is
     *  (zero-based page, slide or sheet), or null when there is none. */
    next(): Promise<number | null>;
    prev(): Promise<number | null>;
    clearFind(): void;
    /** The selected text and where it starts, or null. */
    selection(): { text: string; at: number } | null;
    /** The engine's scrolling column with its native bar hidden, and what
     *  makes it tall — for the reader to draw its own bar over. Null for a
     *  workbook, whose grid scrolls both ways and keeps the engine's bars. */
    scroller: Scroller | null;
    destroy(): void;
}

export interface Scroller {
    box: HTMLElement;
    content: HTMLElement | null;
}

export interface SurfaceEvents {
    /** What is on screen changed. */
    onPosition(index: number, total: number): void;
    /** A page or a slide failed to draw — reported, not thrown: one broken
     *  chart is not a reason to lose the document around it. */
    onError(error: Error): void;
}

/**
 * The highlighter. One pair for every highlight, because the library takes it
 * once, at construction: a cited passage and a search hit look alike here,
 * where the PDF reader can tell them apart. Yellow as there — a highlighter
 * over a passage of the holdings, and deliberately not the house amber, which
 * says "this left the house".
 */
const HIGHLIGHT = {
    match: "rgb(250 204 21 / 0.4)",
    active: "rgb(234 179 8 / 0.6)",
};

/** What every engine is told: no fonts from Google — the holdings are
 *  confidential and the deployment is offline; the library's default agrees,
 *  and it is said here so that no default can change it. */
const QUIET = { useGoogleFonts: false } as const;

/** The desk the pages lie on: transparent, so the host's own muted background
 *  shows, as it does behind the PDF reader's pages. */
const DESK = {
    background: "transparent",
    gap: 12,
    paddingTop: 12,
    pageShadow: "0 1px 3px rgb(0 0 0 / 0.18)",
} as const;

/**
 * Which slide or page a person is reading: the one under a line 40 % down the
 * column — the PDF reader's rule. The engines report the TOP one, and near the
 * end of a deck the scroll is clamped, so a cited slide 5 of 6 sits mid-column
 * under slide 4's lower half and would be reported as slide 4. Read off the
 * engines' own slots, which carry their index (`data-slide-index` on a slide,
 * `data-page-index` on a page's text layer); null when none is drawn yet.
 */
function readingIndex(el: HTMLElement, key: "slideIndex" | "pageIndex"): number | null {
    const selector = key === "slideIndex" ? "[data-slide-index]" : "[data-page-index]";
    const box = el.getBoundingClientRect();
    const line = box.top + box.height * 0.4;
    let best: { top: number; index: number } | null = null;
    for (const node of el.querySelectorAll<HTMLElement>(selector)) {
        const rect = node.getBoundingClientRect();
        const index = Number(node.dataset[key]);
        if (!rect.height || !Number.isInteger(index) || rect.top > line) continue;
        if (!best || rect.top > best.top) best = { top: rect.top, index };
    }
    return best?.index ?? null;
}

/**
 * Report the reading position as the column scrolls — and as the engine draws.
 *
 * A scroll event does not bubble but it does pass ancestors on its way down,
 * so one capturing listener on the stage hears the engine's own scroll host.
 * That alone is not enough: the engine mounts a page's slot, and builds the
 * text layer that carries its index, AFTER the scroll that brought it into
 * view, so a read on the scroll still sees only the page before. Changes to
 * the stage's tree are the other signal. Both are folded into one read per
 * frame.
 */
function follow(el: HTMLElement, read: () => number, report: (index: number) => void) {
    let frame = 0;
    let last = -1;
    const update = () => {
        frame = 0;
        const index = read();
        if (index !== last) report((last = index));
    };
    const schedule = () => {
        if (!frame) frame = requestAnimationFrame(update);
    };
    el.addEventListener("scroll", schedule, { capture: true, passive: true });
    const drawn = new MutationObserver(schedule);
    drawn.observe(el, { childList: true, subtree: true });
    return () => {
        el.removeEventListener("scroll", schedule, { capture: true });
        drawn.disconnect();
        cancelAnimationFrame(frame);
    };
}

/**
 * The column a scrolling engine draws its pages or slides in, made to scroll
 * like every other box of the application: no operating-system bar (the
 * reader draws a thin one over it, `ui/ScrollThumb.vue`), and the end of the
 * document does not hand the wheel on to the page around the reader.
 *
 * The library builds it as the first box under the stage that scrolls
 * (`overflow:auto`, inside a wrapper that clips), with a spacer as its first
 * child that is as tall as the laid-out document. Found by what it does, not
 * by its place, so a wrapper more or less does not lose it.
 */
function adoptScroller(el: HTMLElement): Scroller | null {
    const queue: Element[] = [...el.children];
    for (let seen = 0; queue.length && seen < 64; seen++) {
        const node = queue.shift()!;
        if (!(node instanceof HTMLElement)) continue;
        const style = getComputedStyle(node);
        if (style.overflowY === "auto" || style.overflowY === "scroll") {
            node.classList.add("scrollbar-none");
            node.style.overscrollBehavior = "contain";
            const first = node.firstElementChild;
            return { box: node, content: first instanceof HTMLElement ? first : null };
        }
        queue.push(...node.children);
    }
    return null;
}

/** What a mount is handed beside the bytes. */
export interface MountOptions {
    /** The bytes may be an Office 97–2003 file of the format, to be read as
     *  one. */
    legacy?: boolean;
}

export async function mount(format: Format, el: HTMLElement, data: ArrayBuffer,
                            events: SurfaceEvents, options: MountOptions = {}): Promise<Surface> {
    if (format === "docx") return mountDocx(el, data, events, options);
    if (format === "pptx") return mountPptx(el, data, events, options);
    return mountXlsx(el, data, events, options);
}

/**
 * Load into a fresh engine, and leave nothing behind when it refuses: an old
 * file the legacy reader refuses is drawn again from its conversion, into the
 * same stage.
 */
async function loadOrClear(el: HTMLElement, viewer: { load(data: ArrayBuffer): Promise<void>;
                                                      destroy(): void }, data: ArrayBuffer) {
    try {
        await viewer.load(data);
    } catch (e) {
        viewer.destroy();
        el.replaceChildren();
        throw e;
    }
}

async function mountDocx(el: HTMLElement, data: ArrayBuffer, events: SurfaceEvents,
                         options: MountOptions): Promise<Surface> {
    const { DocxScrollViewer } = await import("@silurus/ooxml/docx");
    // The library's legacy readers, for an old file nothing has converted
    // yet. Each claims only its own 97–2003 bytes, and its parser loads only
    // when it does.
    const legacy = options.legacy
        ? { legacyDoc: (await import("@silurus/ooxml-legacy-office/doc")).legacyDoc }
        : {};
    // Declared first and filled in below, so an engine that reports a
    // position from inside its own constructor meets a guard, not the TDZ.
    let made: InstanceType<typeof DocxScrollViewer> | undefined;
    const read = () => readingIndex(el, "pageIndex") ?? made?.topVisiblePage ?? 0;
    const viewer = made = new DocxScrollViewer(el, {
        ...QUIET, ...DESK, ...legacy,
        enableTextSelection: true,
        // A long report shows its first pages while the rest is laid out.
        progressiveLayout: true,
        findHighlightColors: HIGHLIGHT,
        // Also when the page count grows while a long report is laid out.
        onVisiblePageChange: (_top, total) => events.onPosition(read(), total),
        onError: (e) => events.onError(e),
    });
    await loadOrClear(el, viewer, data);
    const unfollow = follow(el, read, (index) => events.onPosition(index, viewer.pageCount));
    const scroller = adoptScroller(el);
    return {
        format: "docx",
        count: () => viewer.pageCount,
        position: read,
        names: () => [],
        go: async (index) => viewer.scrollToPage(index),
        zoomIn: () => viewer.zoomIn(),
        zoomOut: () => viewer.zoomOut(),
        fit: () => viewer.fitWidth(),
        find: async (query) => (await viewer.findText(query)).length,
        next: async () => (await viewer.findNext())?.location.page ?? null,
        prev: async () => (await viewer.findPrev())?.location.page ?? null,
        clearFind: () => viewer.clearFind(),
        selection: () => {
            const context = viewer.getSelectionContext();
            return context?.kind === "text" && context.text.trim()
                ? { text: context.text, at: context.pageIndexes[0] ?? read() }
                : null;
        },
        scroller,
        destroy: () => {
            unfollow();
            viewer.destroy();
        },
    };
}

async function mountPptx(el: HTMLElement, data: ArrayBuffer, events: SurfaceEvents,
                         options: MountOptions): Promise<Surface> {
    const { PptxScrollViewer } = await import("@silurus/ooxml/pptx");
    const legacy = options.legacy
        ? { legacyPpt: (await import("@silurus/ooxml-legacy-office/ppt")).legacyPpt }
        : {};
    // Declared first and filled in below, so an engine that reports a
    // position from inside its own constructor meets a guard, not the TDZ.
    let made: InstanceType<typeof PptxScrollViewer> | undefined;
    const read = () => readingIndex(el, "slideIndex") ?? made?.topVisibleSlide ?? 0;
    const viewer = made = new PptxScrollViewer(el, {
        ...QUIET, ...DESK, ...legacy,
        enableTextSelection: true,
        findHighlightColors: HIGHLIGHT,
        onVisibleSlideChange: (_top, total) => events.onPosition(read(), total),
        onError: (e) => events.onError(e),
    });
    await loadOrClear(el, viewer, data);
    const unfollow = follow(el, read, (index) => events.onPosition(index, viewer.slideCount));
    const scroller = adoptScroller(el);
    return {
        format: "pptx",
        count: () => viewer.slideCount,
        position: read,
        names: () => [],
        go: async (index) => viewer.scrollToSlide(index),
        zoomIn: () => viewer.zoomIn(),
        zoomOut: () => viewer.zoomOut(),
        fit: () => viewer.fitWidth(),
        find: async (query) => (await viewer.findText(query)).length,
        next: async () => (await viewer.findNext())?.location.slide ?? null,
        prev: async () => (await viewer.findPrev())?.location.slide ?? null,
        clearFind: () => viewer.clearFind(),
        selection: () => {
            const context = viewer.getSelectionContext();
            return context?.kind === "text" && context.text.trim()
                ? { text: context.text, at: context.slideIndexes[0] ?? read() }
                : null;
        },
        scroller,
        destroy: () => {
            unfollow();
            viewer.destroy();
        },
    };
}

async function mountXlsx(el: HTMLElement, data: ArrayBuffer, events: SurfaceEvents,
                         options: MountOptions): Promise<Surface> {
    const { XlsxViewer } = await import("@silurus/ooxml/xlsx");
    const legacy = options.legacy
        ? { legacyXls: (await import("@silurus/ooxml-legacy-office/xls")).legacyXls }
        : {};
    let viewer: InstanceType<typeof XlsxViewer> | null = null;
    viewer = new XlsxViewer(el, {
        ...QUIET, ...legacy,
        // The reader's toolbar has the zoom; a second one under the grid
        // would be two controls for one setting.
        showZoomSlider: false,
        findHighlightColors: HIGHLIGHT,
        onSheetChange: (index, total) => events.onPosition(index, total),
        onError: (e) => events.onError(e),
    });
    await loadOrClear(el, viewer, data);
    const v = viewer;
    return {
        format: "xlsx",
        count: () => v.sheetCount,
        position: () => v.sheetIndex,
        names: () => v.sheetNames,
        go: (index) => v.goToSheet(index),
        zoomIn: () => v.zoomIn(),
        zoomOut: () => v.zoomOut(),
        fit: () => v.fitWidth(),
        find: async (query) => (await v.findText(query)).length,
        next: async () => (await v.findNext())?.location.sheet ?? null,
        prev: async () => (await v.findPrev())?.location.sheet ?? null,
        clearFind: () => v.clearFind(),
        // A range of cells is not a passage of text, and a quote is one.
        selection: () => null,
        scroller: null,
        destroy: () => v.destroy(),
    };
}
