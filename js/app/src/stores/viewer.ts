import { defineStore } from "pinia";
import { computed, ref, watch } from "vue";
import { type ItemAddress, opensAsFile, sameItem } from "@/lib/citations";
import { type CitedSource, fetchEvidence, highlightTerms, passageOf } from "@/lib/evidence";
import { type DocInfo, loadDocInfo } from "@/lib/reportFile";
import { useWorkbenchStore } from "./workbench";
import type { FileNode } from "./projects";

/** Which document (and optional highlight terms) the viewer should show. */
export interface ViewerTarget {
    /** What the report READS as — its filename, which is what a citation
     *  names, what a column header shows and what an answer writes. */
    file: string;
    /** WHICH file, where the caller knew. A citation carries its address and
     *  `file_id` is part of it; only a quote chip and a report attached to a
     *  prompt arrive without one. A name is not an identity here — two
     *  projects may both hold a `Bericht.pdf`. */
    file_id?: number;
    /** Terms to highlight in the delivered file — set by agent citations. */
    hl?: string[];
    /** The sentences a clicked claim rests on, verbatim from the cited item
     *  (`/api/evidence`). Arrive after the click, replace `hl` where the viewer
     *  finds them (`PluginFocus.passages`, ui_sdk 2.3). */
    passages?: string[];
    /** WHERE in it, as an ADDRESS: the item and the locator its type declared.
     *  There was a `page` beside this, a number the store read out of the
     *  locator itself and every caller passed in, and it is what made opening
     *  a citation into a spreadsheet's sheet an act of navigating to page
     *  `undefined` of a report. Which place that address is, is the viewer's
     *  question — the one that owns the type. */
    item?: ItemAddress;
}

/** The id behind the open target, from wherever it is known: set
 *  explicitly, or carried by the address of the cited item. */
function fileIdOf(t: ViewerTarget): number | undefined {
    return t.file_id ?? t.item?.file_id ?? undefined;
}

/** The search inside the open document: open, closed, toggled. Opening it
 *  makes room for the document column. */
function useViewerSearch() {
    const searchOpen = ref(false);
    function openSearch() {
        searchOpen.value = true;
        useWorkbenchStore().expandColumn("document");
    }
    function closeSearch() {
        searchOpen.value = false;
    }
    function toggleSearch() {
        if (searchOpen.value) closeSearch();
        else openSearch();
    }
    return { searchOpen, openSearch, closeSearch, toggleSearch };
}

/**
 * Target document for the PDF viewer column (step 5 renders it). Opening a
 * document also opens/expands the PDF column. Kept as a thin seam so the sources
 * list and, later, agent citations can drive the viewer uniformly.
 *
 * Also holds the small pieces of viewer state the column *header* needs to
 * share with the viewer *body*: whether the in-document search bar is open, and
 * the open document's header metadata. The header (`ColumnHost`) labels the
 * document while the body (`PdfViewer`) renders it, so both live here.
 */
export const useViewerStore = defineStore("viewer", () => {
    const target = ref<ViewerTarget | null>(null);
    /** A tree file the viewer shows instead of a report — the two are
     *  exclusive, so opening either clears the other. The node itself, as the
     *  tree served it: the viewer hands it to whichever plugin claims its
     *  media type, and inventing a smaller shape here would mean two of them. */
    const fileTarget = ref<FileNode | null>(null);
    const { searchOpen, openSearch, closeSearch, toggleSearch } = useViewerSearch();

    // Header metadata for the open document (`GET /api/doc`), cached per file.
    // Keyed purely on the filename and independent of pdf.js, so the column
    // header can label the document the moment a target is set.
    const docInfo = ref<DocInfo | null>(null);
    let metaSeq = 0;
    /**
     * How the lookup of the open target went — what the column can say while
     * it has nothing to draw. `unknown` is the index's answer (no such file);
     * `unreachable` is no answer at all (the gateway had no backend behind it,
     * the connection dropped), which used to look exactly like "nothing was
     * opened": the empty state, on a click that plainly opened something
     * (2026-09-26, five citations clicked during a rollout).
     */
    const docLookup = ref<"idle" | "loading" | "ready" | "unknown" | "unreachable">("idle");

    watch(
        () => {
            const t = target.value;
            return t ? `${t.file_id ?? ""}\u0000${t.file}` : null;
        },
        () => {
            docInfo.value = null;
            docLookup.value = "idle";
            const t = target.value;
            if (t) void loadMeta(t.file, fileIdOf(t));
        },
        { immediate: true },
    );

    async function loadMeta(file: string, fileId?: number) {
        const seq = ++metaSeq;
        docLookup.value = "loading";
        let info: DocInfo | null;
        try {
            info = await loadDocInfo(file, fileId);
        } catch {
            if (seq === metaSeq) docLookup.value = "unreachable";
            return;
        }
        // A slower answer for a document that is no longer the open one must
        // not overwrite the newer one — a report is a click away and two of
        // these are ordinary.
        if (seq !== metaSeq) return;
        if (info) {
            docInfo.value = info;
            docLookup.value = "ready";
        } else {
            docLookup.value = "unknown";
        }
    }

    /**
     * Ask again for the open target's file. The watcher above speaks only
     * when the target CHANGES; a person who clicks the same citation again
     * after a failed lookup has asked a second time, and the button in the
     * column's failure state asks too. Nothing to do while the file is known.
     */
    function retryMeta() {
        const t = target.value;
        if (!t || docInfo.value) return;
        void loadMeta(t.file, fileIdOf(t));
    }

    /** Open a report with no place inside it named — a filename match, a
     *  document-level citation, a report somebody attached to a prompt.
     *
     *  `fileId` where the caller has one, which is every citation and every
     *  hit: they carry the address they point at. Without it the report is
     *  found by name, which is what every caller used to do and what cannot
     *  distinguish two reports of one name in two projects. */
    function openDocument(file: string, hl?: string[], fileId?: number | null) {
        showing.value = undefined;
        fileTarget.value = null;
        target.value = { file, hl, file_id: fileId ?? undefined };
        useWorkbenchStore().openColumn("document");
        retryMeta();
    }

    /**
     * Open a FILE of a project's tree — a measurement series, a picture, a
     * manuscript.
     *
     * The third door, beside a report page and a cited item, and the one a
     * corpus of projects needs: what the source list offers is no longer only
     * reports. Which plugin renders it is decided by the viewer as always
     * (`PluginViewer` asks the registry for the media type); a type nothing
     * claims gets that component's honest empty state, which is a true
     * statement about the deployment rather than a blank column.
     */
    function openFile(file: FileNode) {
        target.value = null;
        fileTarget.value = file;
        useWorkbenchStore().openColumn("document");
    }

    /**
     * Open what a citation points at.
     *
     * One door for every kind of cited thing: a page of a report opens the
     * built-in reader exactly as it always has, and a part of a kind a plugin
     * contributed opens that plugin's viewer in the same column. The decision
     * is made HERE rather than in the sources list, so a second list (the
     * evidence view, a dossier) cannot make it differently.
     */
    function openItem(file: string, address: ItemAddress, hl?: string[]) {
        showing.value = undefined;
        fileTarget.value = null;
        // The id comes off the address; a cited item always knows its file.
        target.value = { file, hl, item: address, file_id: address.file_id };
        useWorkbenchStore().openColumn("document");
        retryMeta();
    }

    /**
     * The sentences a claim rests on, for the item that is open.
     *
     * They arrive AFTER the click — the lookup ranks the cited item's text
     * against the claim, which is quick but not free — so the item opens at
     * once with its search words, and this swaps in the sentences when they
     * come. Only while the same item is still open: a second click that
     * overtook the first must not be painted with the first one's evidence.
     */
    function showEvidence(address: ItemAddress, passages: string[]) {
        const open = target.value;
        if (!open?.item || !sameItem(open.item, address) || !passages.length) return;
        target.value = { ...open, passages };
    }

    /**
     * Open a source where it points, painting what it stands for — the one
     * door for every list that offers a source (2026-09-26): the number in an
     * answer, the sources list beside it, the gallery, a row under a tool
     * step, a swarm worker's find, the comparison. Each of them decided this
     * on its own before, and each decided a little differently: the sources
     * list opened a citation without even its words.
     *
     * `claim` is the sentence of the answer the source stands behind. With
     * it, the cited item's sentences that carry the claim are looked up
     * (`/api/evidence`) and painted when they come. Without one — a find
     * that nobody has cited yet — the passage the source carried is painted
     * at once: the snippet of a find IS the place the retrieval found. Failing
     * both, the matched words, as always.
     *
     * Returns whether it opened anything (a source without a file opens
     * nothing).
     */
    function openCited(source: CitedSource, claim?: string): boolean {
        if (!source.file) return false;
        const terms = highlightTerms(source);
        if (!source.item_type || source.item_id == null) {
            // A document-level source (`document_info`, a report attached to a
            // prompt) opens the report at its start, by id where it has one.
            openDocument(source.file, terms, source.file_id ?? undefined);
            return true;
        }
        // The address alone, not the whole row: what the viewer hands to the
        // plugin that owns the type, and what the lists compare (`sameItem`).
        const address: ItemAddress = {
            file_id: source.file_id ?? undefined,
            file_version: source.file_version ?? undefined,
            item_type: source.item_type,
            item_id: source.item_id,
            locator: source.locator ?? undefined,
        };
        openItem(source.file, address, terms);
        const passage = passageOf(source);
        const sentence = (claim ?? "").trim();
        if (sentence) {
            void fetchEvidence(address, sentence).then((found) => {
                if (found?.sentences.length) showEvidence(address, found.sentences);
                else if (passage) showEvidence(address, [passage]);
            });
        } else if (passage) {
            showEvidence(address, [passage]);
        }
        return true;
    }

    /** The cited ITEM behind the open target, where the citation named a part
     *  somebody drew.
     *
     *  Every kind of part now, not only a plugin's: the built-in reader that
     *  used to answer for `mpa/page` is the PDF plugin's, and a citation into a
     *  page opens it exactly as a citation into a spreadsheet's sheet opens
     *  that plugin's.
     *
     *  What is NOT a part opens as a file — see {@link opensAsFile}. The
     *  decision is made HERE, once, rather than in each of the four lists that
     *  can open a citation. */
    const pluginTarget = computed(() => {
        const item = target.value?.item;
        return item && !opensAsFile(item) ? item : null;
    });

    /**
     * What a PLUGIN's viewer is showing — the same report the built-in reader
     * makes by tracking its scroll position, from a viewer whose parts are not
     * pages and whose positions the host cannot compute.
     *
     * Undefined is a real answer and not a missing one: a viewer scrolled
     * between two parts is honestly at neither, and a header that guessed
     * would put a wrong place into a citation.
     */
    const showing = ref<{ item?: ItemAddress; label?: string }>();

    /** Show nothing: the open document was read in a group the page has left. */
    function clear(): void {
        target.value = null;
        fileTarget.value = null;
        showing.value = undefined;
        searchOpen.value = false;
    }
    function reportShowing(item?: ItemAddress, label?: string) {
        showing.value = item || label ? { item, label } : undefined;
    }

    /** Which citation or find a list should mark as the open one.
     *
     *  What the viewer REPORTS where it names an item, and what it was OPENED
     *  at otherwise. It was a page number the lists compared themselves — the
     *  nearest cited page to `currentPage` — and `currentPage` had not moved
     *  since a reader last set it, which was before the reader became the PDF
     *  plugin's. So the list marked the place the report was opened at and
     *  said in a comment that it followed the scroll. It marks the place it was
     *  opened at, by address, and will follow the scroll the day a viewer
     *  reports an item and not only a label. */
    const at = computed<ItemAddress | null>(
        () => showing.value?.item ?? target.value?.item ?? null);

    /** Is this address the one the viewer is showing? */
    function showingItem(address: ItemAddress | null | undefined): boolean {
        return !!address && sameItem(at.value, address);
    }

    return {
        target,
        fileTarget,
        searchOpen,
        at,
        showingItem,
        docInfo,
        docLookup,
        retryMeta,
        pluginTarget,
        showing,
        reportShowing,
        openDocument,
        openItem,
        showEvidence,
        openCited,
        openFile,
        openSearch,
        closeSearch,
        toggleSearch,
        clear,
    };
});
