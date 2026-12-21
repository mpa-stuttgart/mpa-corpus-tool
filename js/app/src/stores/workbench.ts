import { defineStore } from "pinia";
import { computed, reactive, ref } from "vue";

export type ColumnId =
    | "sources" | "agent" | "swarm" | "document";

/** Fixed left-to-right order: the swarm right beside the chat it belongs to
 *  (2026-09-26), the document far right. */
export const COLUMN_ORDER: ColumnId[] =
    ["sources", "agent", "swarm", "document"];

interface ColumnState {
    /** Whether the column exists in the layout at all. */
    open: boolean;
    /** Whether the (open) column is collapsed to its icon rail. */
    collapsed: boolean;
}

/**
 * Layout state for the 1–3 column workbench area.
 *
 * - `sources` starts open beside the chat, and yields to its rail first when
 *   the window has no room for both. It cannot be closed, only folded to its
 *   rail (2026-10-30): it holds the holdings, and beside an answer a second
 *   tab with that answer's sources — closing it would close the holdings too.
 * - `agent` starts open; it and the others can be opened, collapsed and closed.
 * - Any column folds to its rail when dragged too small (2026-09-28).
 * - Responsive behaviour: {@link ensureFit} auto-collapses columns when the
 *   available width can no longer host all expanded ones (desktop only).
 */
/** How long a dismissed column's farewell plays (fade + slight zoom) before
 *  the state flips. Paired with `--motion-column-out` in motion.css, which is
 *  where the number is written — the column holds its last frame for exactly
 *  this long, so the two must agree. */
export const CLOSE_EXIT_MS = 150;

/** How long the surviving panels ease into the freed width after the flip.
 *  Matches the flex-grow transition under `[data-column-reflow]` in index.css
 *  (plus a little slack, so the attribute never drops mid-transition). */
const REFLOW_MS = 300;

/** Who survives when space is tight, after the just-activated column: the
 *  report first (it is what a citation click opened), then the
 *  chat, the swarm right after the chat it runs for (2026-09-26), and
 *  the sources last: their rail is one click
 *  away and collapsing them loses no conversation. The same order brings
 *  a responsively collapsed column back when room returns: what is kept
 *  first is what comes back first. */
const KEEP_PREFERENCE: ColumnId[] =
    ["document", "agent", "swarm", "sources"];

/**
 * Dismissal, the animated close: which columns play their farewell, and the
 * short reflow window after the state flips.
 */
function useColumnFarewell() {
    /** Columns currently playing their farewell: still open in the state, but
     *  animating out in the view. The flip happens when the farewell ends. */
    const closing = reactive(new Set<ColumnId>());
    const closeTimers = new Map<ColumnId, ReturnType<typeof setTimeout>>();

    /** True for a short window after a dismissal flips the state — the view
     *  binds it as `data-column-reflow`, under which the panel widths
     *  transition (index.css). Outside the window there is no transition, so
     *  dragging the splitter handles stays immediate. */
    const reflowing = ref(false);
    let reflowTimer: ReturnType<typeof setTimeout> | undefined;

    function beginReflow() {
        reflowing.value = true;
        if (reflowTimer !== undefined) clearTimeout(reflowTimer);
        reflowTimer = setTimeout(() => {
            reflowing.value = false;
        }, REFLOW_MS);
    }

    function isClosing(id: ColumnId): boolean {
        return closing.has(id);
    }

    /** The user changed their mind faster than the farewell: reopening a
     *  column that is mid-dismissal keeps it, instead of racing the timer. */
    function cancelDismiss(id: ColumnId) {
        const timer = closeTimers.get(id);
        if (timer !== undefined) clearTimeout(timer);
        closeTimers.delete(id);
        closing.delete(id);
    }

    /** Play a column's farewell, then flip the state with `flip` while the
     *  survivors ease into the freed width. */
    function playFarewell(id: ColumnId, flip: () => void) {
        closing.add(id);
        closeTimers.set(
            id,
            setTimeout(() => {
                closeTimers.delete(id);
                closing.delete(id);
                beginReflow();
                flip();
            }, CLOSE_EXIT_MS),
        );
    }

    return { reflowing, isClosing, cancelDismiss, playFarewell };
}

export const useWorkbenchStore = defineStore("workbench", () => {
    /* The first screen is the question AND the holdings (2026-09-28): the
     * chat and the list side by side, the list the narrow one
     * (`defaultSize`). Where the window has no room for both, the responsive
     * rule folds the holdings to their rail (they are last in
     * KEEP_PREFERENCE) and brings them back when it grows. Until 2026-09-28
     * they started folded on every window, which hid the holdings from a
     * first visit on a screen that had room for them. */
    const columns = reactive<Record<ColumnId, ColumnState>>({
        sources: { open: true, collapsed: false },
        agent: { open: true, collapsed: false },
        swarm: { open: false, collapsed: false },
        document: { open: false, collapsed: false },
    });

    /** The column most recently opened/expanded — kept visible when space is tight. */
    const lastActivated = ref<ColumnId>("agent");

    /**
     * Columns collapsed by the responsive rule (not by the user). Tracked so the
     * collapse can be reversed automatically when the window grows again — a user
     * collapse/expand/close clears the flag, making it a manual choice.
     */
    const autoCollapsed = reactive(new Set<ColumnId>());
    const { reflowing, isClosing, cancelDismiss, playFarewell } = useColumnFarewell();

    /** The column the user is currently working in (last focused / clicked into).
     *  Drives column-scoped shortcuts like Ctrl/Cmd+F. Starts on `agent` —
     *  the column the first screen shows — so the shortcuts have a target
     *  before the first click. */
    const activeColumn = ref<ColumnId>("agent");
    function setActiveColumn(id: ColumnId) {
        activeColumn.value = id;
    }

    /**
     * The column an opening came FROM — kept beside the opened one when
     * space is tight, until the next activation.
     *
     * A find clicked in the swarm column opens the document, and the document
     * claims `lastActivated`. With room for two columns the rule then filled
     * the second place by preference — the chat — and folded the SWARM: the
     * column the click came from, and the one a person clicks through find
     * by find. {@link revealColumn} solved the mirror image (a reveal must not
     * take the slot); this is the other half: an opening may name where it
     * came from, and that column survives with it. Set by the surface that
     * opens ({@link keepBeside}), cleared by the next open, expand, collapse
     * or close, since each of those is a newer statement of what matters.
     */
    const companion = ref<ColumnId | null>(null);
    function keepBeside(id: ColumnId) {
        companion.value = columns[id].open && !columns[id].collapsed ? id : null;
    }

    const openColumns = computed(() => COLUMN_ORDER.filter((id) => columns[id].open));
    const expandedColumns = computed(() =>
        openColumns.value.filter((id) => !columns[id].collapsed),
    );

    /**
     * Every column can fold to its rail — the document too, since a column
     * dragged too small folds (2026-09-28) and the report is then one click
     * away instead of closed. Only the last expanded column cannot: folding
     * it would leave the workbench with no visible content.
     */
    function canCollapse(id: ColumnId): boolean {
        return columns[id].open && !columns[id].collapsed && expandedColumns.value.length > 1;
    }

    /**
     * The holdings cannot be closed: nothing else brings them back. Since
     * 2026-10-30 that holds beside an answer too — its sources are a tab of
     * the same column, not a column of their own, so the column only folds.
     */
    function canClose(id: ColumnId): boolean {
        return id !== "sources";
    }

    function openColumn(id: ColumnId) {
        cancelDismiss(id);
        columns[id].open = true;
        columns[id].collapsed = false;
        autoCollapsed.delete(id);
        lastActivated.value = id;
        activeColumn.value = id;
        companion.value = null;
    }

    /**
     * Close a column the way the user sees it: the column says goodbye first
     * (fade + slight zoom, {@link CLOSE_EXIT_MS}), then the state flips and
     * the survivors ease into the freed width ({@link beginReflow}) instead of
     * snapping. With reduced motion — or outside a browser — it is the plain
     * flip. {@link closeColumn} stays the immediate, synchronous close for the
     * responsive rule and anyone else who needs the state now.
     */
    function dismissColumn(id: ColumnId) {
        if (!canClose(id) || isClosing(id)) return;
        const still =
            typeof matchMedia === "undefined" ||
            matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (still) {
            closeColumn(id);
            return;
        }
        playFarewell(id, () => closeColumn(id));
    }

    function closeColumn(id: ColumnId) {
        if (!canClose(id)) return;
        cancelDismiss(id);
        columns[id].open = false;
        columns[id].collapsed = false;
        autoCollapsed.delete(id);
        if (companion.value === id) companion.value = null;
        // Closing may leave every remaining column collapsed to a rail. Keep the
        // workbench usable by auto-expanding the right-most open column.
        if (expandedColumns.value.length === 0) {
            const open = openColumns.value;
            const rightmost = open[open.length - 1];
            if (rightmost) expandColumn(rightmost);
        }
    }

    function expandColumn(id: ColumnId) {
        cancelDismiss(id);
        if (!columns[id].open) columns[id].open = true;
        columns[id].collapsed = false;
        autoCollapsed.delete(id);
        lastActivated.value = id;
        companion.value = null;
    }

    /**
     * Show a column as a side effect of something else — without making it
     * the column the person is working in.
     *
     * {@link expandColumn} claims `lastActivated`, which is the one column
     * {@link ensureFit} never gives up. A citation click did exactly that for
     * the holdings: it opened the report (which claimed the slot) and then
     * revealed the cited source (which claimed it back). On a window with room
     * for two columns the rule then kept the holdings and the report and
     * folded the CHAT — the column the click came from — to its rail; with
     * room for one it even CLOSED the report the click had just opened and
     * showed the source list instead (measured 2026-09-25 at 1280/1100 and
     * 900 px). Revealed, the column expands where there is room and yields
     * first where there is not, and it is remembered as a responsive collapse,
     * so it comes back by itself once the report is closed again.
     */
    function revealColumn(id: ColumnId) {
        cancelDismiss(id);
        if (!columns[id].open) columns[id].open = true;
        if (columns[id].collapsed) {
            columns[id].collapsed = false;
            autoCollapsed.delete(id);
        }
    }

    /** Fold a column to its rail — from the holdings' X, or a column dragged
     *  too small. */
    function collapseColumn(id: ColumnId) {
        if (!canCollapse(id)) return;
        columns[id].collapsed = true;
        // A deliberate collapse — not a responsive one, so it must not be
        // auto-reversed when the window grows.
        autoCollapsed.delete(id);
        if (companion.value === id) companion.value = null;
    }

    function toggleCollapse(id: ColumnId) {
        if (columns[id].collapsed) {
            expandColumn(id);
        } else {
            collapseColumn(id);
        }
    }

    /**
     * Rail affordance: closed → open & expand; open → toggle collapse.
     * (Closing is done via the column header, not the rail.)
     */
    function railToggle(id: ColumnId) {
        if (!columns[id].open) {
            openColumn(id);
        } else {
            toggleCollapse(id);
        }
    }

    /**
     * Keep the number of expanded columns matched to the available width.
     *
     * Above capacity, reduce to the limit: always keep the last-activated column
     * (the one just opened / expanded), then fill the remaining slots by
     * KEEP_PREFERENCE. Each surplus column then yields to its rail
     * (remembered, to restore on grow). Since every column has a rail
     * (2026-09-28) none is closed for want of room — the report the rule once
     * had to close now waits on its rail too.
     *
     * Below capacity, restore the columns the rule collapsed — so growing the
     * window undoes a responsive collapse and shrinking re-applies it (symmetric).
     * Closed columns are not re-opened: closing is the stronger, deliberate step.
     */
    function ensureFit(max: number) {
        const limit = Math.max(1, max);

        // Room returned: re-expand responsively-collapsed columns, by
        // preference, until the limit is reached again. Layout order did this
        // before, and it brought the sources back before the chat a find
        // click had folded — the column the person had been reading.
        if (autoCollapsed.size && expandedColumns.value.length < limit) {
            for (const id of KEEP_PREFERENCE) {
                if (expandedColumns.value.length >= limit) break;
                if (autoCollapsed.has(id) && columns[id].open) {
                    columns[id].collapsed = false;
                    autoCollapsed.delete(id);
                }
            }
        }

        // Over capacity: choose the survivors, then collapse or close the rest.
        const expanded = expandedColumns.value;
        if (expanded.length > limit) {
            const keep = new Set<ColumnId>([lastActivated.value]);
            // The column the opening came from stays beside it (keepBeside)
            // — where there is a place beside it at all.
            if (companion.value && expanded.includes(companion.value) && keep.size < limit) {
                keep.add(companion.value);
            }
            // Fill remaining slots by KEEP_PREFERENCE, not by layout order:
            // the order on screen says nothing about which column matters.
            const byPreference = [...expanded].sort(
                (a, b) => KEEP_PREFERENCE.indexOf(a) - KEEP_PREFERENCE.indexOf(b));
            for (const id of byPreference) {
                if (keep.size >= limit) break;
                keep.add(id);
            }
            // `expanded` is a snapshot; iterating it while columns mutate is safe.
            // The close below is the fallback for a column that could not
            // collapse — which, with a rail for every column, only the last
            // expanded one is, and that one is always kept.
            for (const id of expanded) {
                if (keep.has(id)) continue;
                if (canCollapse(id)) {
                    columns[id].collapsed = true;
                    autoCollapsed.add(id);
                } else {
                    closeColumn(id);
                }
            }
        }
    }

    return {
        columns, lastActivated, activeColumn, setActiveColumn, companion, keepBeside,
        openColumns, expandedColumns, canClose, canCollapse,
        openColumn, closeColumn, dismissColumn, isClosing, reflowing,
        expandColumn, revealColumn, collapseColumn, toggleCollapse, railToggle, ensureFit,
    };
});
