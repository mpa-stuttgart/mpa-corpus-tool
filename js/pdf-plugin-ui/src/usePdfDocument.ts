import { computed, ref, shallowRef, toValue, watch, type MaybeRefOrGetter, type Ref } from "vue";
import { getDocument, wasmUrl, type PDFDocumentProxy } from "./pdfjs";
import { findMatches, joinTextItems } from "./pdfSearch";
import { watchStall } from "./stall";

/** A page's box at scale 1 — the document's own geometry. */
export interface PageSize {
    width: number;
    height: number;
}

/** A single in-document search hit, located to a page and its order on it. */
export interface FlatMatch {
    /** 1-based page number. */
    page: number;
    /** Index of this hit among the page's hits (0-based). */
    local: number;
}

type LoadError = "notfound" | "unavailable" | "auth" | "stale" | "stalled" | "generic";

/** The rendition a reader wants: the file said again, searchably. The one kind
 *  the platform itself produces, and a bare word rather than a registry — the
 *  host does not interpret it, it serves what was asked for by name. */
export const SEARCHABLE = "searchable";

const MIN_SCALE = 0.4;
const MAX_SCALE = 4;
const SCALE_STEP = 1.2;

/**
 * Loads and owns one PDF via **pdf.js** — our own rendering rather than the
 * browser's built-in viewer, because page jumps, zoom, highlighting and
 * in-document search all need to be ours. Reacts to `url`: changing it reloads.
 *
 * What that URL should be is the caller's decision and a deliberate one: the
 * *searchable* rendition (`contentUrl(id, { rendition: "searchable" })`) — the
 * original where it already carries a text layer, an OCR'd copy for the old
 * scans, and the original again where nobody has made one. Citation highlights
 * are painted client-side over the text layer (PdfPage), sharing the
 * in-document search painter — one consistent style, and no round trip when
 * only the highlighted terms change.
 *
 * Beyond the document itself it owns:
 * - `hasTextLayer` — derived from the document's own extracted text, the reliable
 *   signal for whether search/highlighting can find anything (correct for both the
 *   text-layer PDFs and the OCR'd scans). Extracted on `wantText()`, not on load.
 * - the in-document search index: per-page match counts and a flat, ordered hit
 *   list driving the counter and next/previous navigation.
 * - `scale` (zoom) for the rendered pages.
 */
export function usePdfDocument(source: {
    /** Where the bytes are. Composed by the caller from `host.contentUrl`,
     *  because a plugin never writes a content address of its own: the one
     *  door is the one place where access to a confidential corpus is
     *  decided, and a second spelling of it would be a second place. */
    url: MaybeRefOrGetter<string | null>;
}) {
    const doc = shallowRef<PDFDocumentProxy | null>(null);
    const numPages = ref(0);
    // Page 1 at scale 1, and known BEFORE `doc` is published — see load().
    const baseSize = shallowRef<PageSize | null>(null);
    const loading = ref(false);
    const error = ref<LoadError | null>(null);
    /** Share of the file arrived while loading, 0..1, or null while the size
     *  is not known yet — so "loading" can say whether anything is arriving. */
    const progress = ref<number | null>(null);

    // Per-page plain text (joined text items), the basis for both the text-layer
    // notice and the search counter. `null` until extraction finishes.
    const pageTexts = shallowRef<string[] | null>(null);
    const hasTextLayer = ref<boolean | null>(null);

    const scale = ref(1);

    // In-document search query. Declared here (not in the search section below)
    // because the initial `immediate` load watch resets it during setup.
    const query = ref("");

    // Bumped on every (re)load so stale async results (doc load, metadata, text
    // extraction) can detect they were superseded and bail out.
    let loadSeq = 0;
    // The loading task owns teardown in pdf.js v6 (PDFDocumentProxy has no
    // `destroy`); destroying it also tears down the document and worker port.
    let loadingTask: ReturnType<typeof getDocument> | null = null;

    async function destroyDoc() {
        const task = loadingTask;
        loadingTask = null;
        doc.value = null;
        if (task) await task.destroy().catch(() => {});
    }

    /**
     * Every page's text, for the search counter. Read only when somebody
     * searches (`wantText`): read on load, a 2000-page report kept pdf.js's
     * one worker busy for the first minute with text nobody had asked for,
     * and the pages in view waited behind it to be drawn. Each page lets go
     * of what pdf.js kept for it once its text is read.
     */
    async function extractText(d: PDFDocumentProxy, seq: number) {
        const texts: string[] = new Array(d.numPages).fill("");
        for (let p = 1; p <= d.numPages; p++) {
            if (seq !== loadSeq) return;
            const page = await d.getPage(p);
            const content = await page.getTextContent();
            page.cleanup();
            const strs: string[] = [];
            for (const it of content.items) {
                // Marked-content markers carry no `str`; only real text items do.
                if ("str" in it) strs.push(it.str);
            }
            texts[p - 1] = joinTextItems(strs).text;
        }
        if (seq !== loadSeq) return;
        pageTexts.value = texts;
        hasTextLayer.value = texts.some((t) => t.trim().length > 0);
    }

    /**
     * Load `url`. `attempt` counts the tries after a stall: a load that goes
     * silent (see ./stall) is torn down and tried ONCE more on its own — the
     * usual cause is a connection that broke mid-body and will not break the
     * same way twice — and after that the reader says so and offers the retry
     * instead of spinning.
     */
    async function load(url: string, attempt = 0) {
        const seq = ++loadSeq;
        loading.value = true;
        error.value = null;
        progress.value = null;
        pageTexts.value = null;
        hasTextLayer.value = null;
        query.value = "";
        scale.value = 1;
        baseSize.value = null;
        await destroyDoc();

        const task = getDocument({ url, wasmUrl });
        loadingTask = task;
        const stall = watchStall(() => {
            if (seq !== loadSeq) return;
            if (attempt === 0) {
                void load(url, 1);
                return;
            }
            loadSeq++;
            void destroyDoc();
            numPages.value = 0;
            error.value = "stalled";
            loading.value = false;
        });
        task.onProgress = ({ loaded, total }: { loaded: number; total?: number }) => {
            stall.progress();
            if (seq === loadSeq && total) progress.value = Math.min(1, loaded / total);
        };
        try {
            const loaded = await task.promise;
            stall.progress();
            // Superseded by a newer load — that load's destroyDoc() already tore
            // this task down (its promise would otherwise have rejected).
            if (seq !== loadSeq) return;

            // Page 1 before the reader is told it has a document, and that
            // order is the point. Everything that lays the document out is a
            // function of this box: the fit to the column's width, and the
            // space each page reserves before its own proxy arrives. A reader
            // that learns it afterwards lays the document out twice — once at
            // a guessed A4, once for real — and the second pass is what a
            // scrollbar appearing and vanishing again is made of.
            const first = await loaded.getPage(1);
            if (seq !== loadSeq) return;
            const box = first.getViewport({ scale: 1 });
            baseSize.value = { width: box.width, height: box.height };

            doc.value = loaded;
            numPages.value = loaded.numPages;
            loading.value = false;
        } catch (err: unknown) {
            if (seq !== loadSeq) return;
            error.value = classifyError(err);
            numPages.value = 0;
            loading.value = false;
        } finally {
            stall.stop();
        }
    }

    /** The document whose text is read or being read, so asking twice reads once. */
    let textOf: PDFDocumentProxy | null = null;

    /** Read the text of every page, once per document — for the search. */
    function wantText() {
        const d = doc.value;
        if (!d || textOf === d) return;
        textOf = d;
        // A document closed while it was being read rejects; the next open
        // of the search asks again.
        extractText(d, loadSeq).catch(() => {
            if (textOf === d) textOf = null;
        });
    }

    /** Try the current file again — the way out of a stalled load. */
    function reload() {
        const url = toValue(source.url);
        if (url) void load(url);
    }

    watch(
        () => toValue(source.url),
        (url) => {
            if (!url) {
                loadSeq++;
                void destroyDoc();
                numPages.value = 0;
                baseSize.value = null;
                error.value = null;
                loading.value = false;
                return;
            }
            void load(url);
        },
        { immediate: true },
    );

    const zoom = useZoom(scale);
    const search = useDocSearch(pageTexts, query);

    return {
        doc,
        numPages,
        baseSize,
        loading,
        error,
        progress,
        reload,
        hasTextLayer,
        wantText,
        scale,
        ...zoom,
        // search
        query,
        ...search,
    };
}

/** Zoom for the rendered pages, clamped to the reader's range. */
function useZoom(scale: Ref<number>) {
    function clampScale(v: number) {
        return Math.min(MAX_SCALE, Math.max(MIN_SCALE, v));
    }
    function zoomIn() {
        scale.value = clampScale(scale.value * SCALE_STEP);
    }
    function zoomOut() {
        scale.value = clampScale(scale.value / SCALE_STEP);
    }
    function setScale(v: number) {
        scale.value = clampScale(v);
    }
    return { zoomIn, zoomOut, setScale };
}

/** The in-document search index: per-page match counts and a flat, ordered
 *  hit list driving the counter and next/previous navigation. */
function useDocSearch(pageTexts: Ref<string[] | null>, query: Ref<string>) {
    const matches = computed<FlatMatch[]>(() => {
        const texts = pageTexts.value;
        const q = query.value.trim();
        if (!texts || !q) return [];
        const out: FlatMatch[] = [];
        for (let i = 0; i < texts.length; i++) {
            const count = findMatches(texts[i], q).length;
            for (let local = 0; local < count; local++) out.push({ page: i + 1, local });
        }
        return out;
    });

    const activeIndex = ref(0);
    watch(matches, () => {
        activeIndex.value = 0;
    });

    const matchCount = computed(() => matches.value.length);
    const activeMatch = computed<FlatMatch | null>(() => matches.value[activeIndex.value] ?? null);

    /** page (1-based) → number of hits on it, for the per-page painter. */
    const matchesByPage = computed<Map<number, number>>(() => {
        const map = new Map<number, number>();
        for (const m of matches.value) map.set(m.page, (map.get(m.page) ?? 0) + 1);
        return map;
    });

    function nextMatch() {
        if (!matchCount.value) return;
        activeIndex.value = (activeIndex.value + 1) % matchCount.value;
    }
    function prevMatch() {
        if (!matchCount.value) return;
        activeIndex.value = (activeIndex.value - 1 + matchCount.value) % matchCount.value;
    }

    return { matches, matchCount, activeIndex, activeMatch, matchesByPage, nextMatch, prevMatch };
}

function classifyError(err: unknown): LoadError {
    const e = err as { name?: string; status?: number };
    if (e?.name === "MissingPDFException" || e?.status === 404) return "notfound";
    if (e?.status === 503) return "unavailable";
    // The host refused. WHY is not a plugin's to know — this one stopped
    // requiring a session for content on 2026-09-01, another may require one,
    // and a proxy in front of either may have its own opinion. What the reader
    // needs is that the refusal came from the host and that signing in is the
    // thing to try, rather than a viewer that shrugs.
    if (e?.status === 401 || e?.status === 403) return "auth";
    // A version-pinned request into a replaced generation — the file is
    // there, the cited bytes are not (see /api/content's 409). The reader
    // offers the current generation as a deliberate step.
    if (e?.status === 409) return "stale";
    return "generic";
}
