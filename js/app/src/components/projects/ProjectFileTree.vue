<script setup lang="ts">
import { computed, nextTick, onMounted, provide, reactive, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import { defaultRangeExtractor, useVirtualizer, type Range } from "@tanstack/vue-virtual";
import { ScrollArea } from "@/components/ui/scroll-area";
import ProjectTreeNode from "./ProjectTreeNode.vue";
import TreeNewRow from "./TreeNewRow.vue";
import {
    fileTreeKey,
    opensOnPress,
    visibleRows,
    within,
    type FileTreeContext,
    type NodeAction,
} from "./treeContext";
import { carriesFiles } from "./dropImport";
import { GUIDE, indent } from "@/lib/tree";
import { walk, type FileNode } from "@/stores/projects";

/**
 * The file tree of the open project. Everything that is about the TREE rather
 * than about one row lives here — the keyboard, which folders are closed, what
 * is picked out, what is being dragged, the row being renamed, the folder
 * being named — and the rows read it through {@link fileTreeKey}.
 *
 * There is a container at all because a tree is ONE widget and not a hundred.
 * Which row the arrows move to depends on which rows are on screen, and no row
 * knows that; the row above a child is its parent's last descendant, three
 * components away. So the order is the tree flattened as it is drawn
 * ({@link visibleRows}, folded folders left out), and every question about
 * neighbours is asked of it: which row is next, which rows lie between two
 * others, what Ctrl+A means.
 *
 * Only the rows in view are in the document. A project mirrored from a file
 * server holds thousands of files, and a component per row — each with its own
 * context menu — took seconds to mount. That is why the order is not read off
 * the document any more, and why the rows something is holding on to stay
 * mounted when they scroll out ({@link pinned}): without that the focus falls
 * to the page, a rename loses its field and a drag loses its source.
 *
 * Selection does NOT follow the focus. Arrows move a highlight, Enter chooses
 * a file (and opens or closes a folder, as a click does — `opensOnPress`),
 * and the column beside the tree only changes then. Following focus reads well
 * on a list of names and badly here: every arrow press would ask a plugin to
 * load a document, and holding the key down would ask it forty times. F2 and
 * Delete are the exception and choose as well — see {@link onKeydown}.
 *
 * What may be done to a row is the SERVER's answer per node (`can_rename`,
 * `can_delete`); this refuses the gesture, the routes refuse the request. In a
 * mirrored project both are false, and F2, Delete and dragging do nothing —
 * the menu is where the reason is written down.
 */
const props = withDefaults(defineProps<{
    nodes: FileNode[];
    /** The node the column beside the tree is showing — one, always, because
     *  that column shows one file. */
    selectedId: number | null;
    /** Every node that is picked out, the selected one included. Usually only
     *  that one; more when somebody held Ctrl or Shift. An ARRAY and not a
     *  Set because it is a prop: a Set handed back and forth is one nobody can
     *  tell has changed. */
    marked: number[];
    primaryId: number | null;
    /** Whether the asker may add to this tree — upload, new folders
     *  (`permissions.write`). Renaming, moving and deleting are already
     *  folded into each node's flags (`permitted` in the store). */
    writable?: boolean;
    /** Whether the asker manages the project: which file is its primary
     *  (`permissions.manage`). A folder's archive is every reader's. */
    manages?: boolean;
}>(), { writable: true, manages: true });

const emit = defineEmits<{
    select: [node: FileNode];
    action: [action: NodeAction, node: FileNode];
    /** A node dropped: into `folder` (`null` = the project root), directly
     *  above `before` — or last in that folder, when that is null too. */
    move: [node: FileNode, folder: FileNode | null, before: FileNode | null];
    rename: [node: FileNode, name: string];
    /** A folder that was named. `parentId` is `null` for the project root. */
    create: [name: string, parentId: number | null];
    dropFiles: [files: File[], folder: FileNode | null];
    /** An opened folder whose level has not been read (no `children`): the
     *  page reads it. Asked again whenever the tree changes, so the page has
     *  to ask only once per folder. */
    load: [folderId: number];
    "update:marked": [ids: number[]];
}>();

const { t } = useI18n();

/** The admin tree has no row above it to line up with — the same inset
 *  {@link ProjectTreeNode} and {@link TreeNewRow} start their first level at. */
const ROOT = 4;

/** A row's height: `py-1.5` around a `text-sm` line. Only an estimate — rows
 *  are measured — but a right one keeps the scrollbar from jumping. */
const ROW_HEIGHT = 32;

const scrollArea = ref<InstanceType<typeof ScrollArea> | null>(null);
const viewport = shallowRef<HTMLElement | null>(null);
const root = ref<HTMLElement | null>(null);
const focusId = ref<number | null>(null);
const renamingId = ref<number | null>(null);
const creating = ref<{ parentId: number | null } | null>(null);
const dragging = ref<FileNode | null>(null);
const rootOver = ref(false);
/** Folders opened by hand or on purpose — closed is where every folder starts
 *  (`FileTreeContext.expanded`). */
const expanded = reactive(new Set<number>());

const byId = computed(() => new Map(walk(props.nodes).map((n) => [n.id, n])));

/** Where a Shift-range is measured FROM. Not the same as the selection: after
 *  Shift-clicking three rows down and then two rows up, the range is still
 *  measured from the row that was clicked first, which is what makes a
 *  Shift-selection correctable instead of merely growing. */
const anchorId = ref<number | null>(null);

const markedSet = computed(() => new Set(props.marked));

/** The tab stop follows the selection while there is one, and otherwise sits
 *  on the first row: a tree nobody has touched still has to be enterable. */
watch(
    [() => props.selectedId, () => props.nodes],
    () => {
        if (props.selectedId !== null && byId.value.has(props.selectedId)) {
            focusId.value = props.selectedId;
        } else if (focusId.value === null || !byId.value.has(focusId.value)) {
            focusId.value = props.nodes[0]?.id ?? null;
        }
    },
    { immediate: true },
);

/** A mark on a row that is gone is a mark on nothing — and it would come back
 *  to life the day an id is reused. */
watch(() => props.nodes, () => {
    const alive = props.marked.filter((id) => byId.value.has(id));
    if (alive.length !== props.marked.length) emit("update:marked", alive);
    if (anchorId.value !== null && !byId.value.has(anchorId.value)) anchorId.value = null;
});

/** A rename cannot outlive its row — a tree that reloads while somebody is
 *  typing would otherwise leave a field over whatever took the row's place. */
watch(() => props.nodes, () => {
    if (renamingId.value !== null && !byId.value.has(renamingId.value)) {
        renamingId.value = null;
    }
});

/** Every way a folder opens — a click, the arrows, the way to a selected row,
 *  a drop, a new folder in it — ends in `expanded`, so the level is asked for
 *  here and nowhere else (2026-11-02: the tree is read a level at a time). */
watch([() => [...expanded], byId], () => {
    for (const id of expanded) {
        const node = byId.value.get(id);
        if (node?.is_folder && node.children === undefined) emit("load", id);
    }
}, { immediate: true });

// --- the rows, as they are drawn ---------------------------------------------

const rows = computed(() => visibleRows(
    props.nodes, expanded, creating.value ? creating.value.parentId : undefined));

const rowIndex = computed(() => new Map(rows.value.map((row, i) => [row.key, i])));

/** The nodes on screen, top to bottom — the new-folder row is not one. */
const order = computed(() =>
    rows.value.flatMap((row) => (row.kind === "node" ? [row.node.id] : [])));

const position = computed(() => new Map(order.value.map((id, i) => [id, i])));

/** The rows that stay mounted wherever the list is scrolled: the one with the
 *  tab stop, the one being renamed, the one being dragged and the field of a
 *  folder being named. Positioned absolutely, so a row far off screen costs a
 *  component and nothing else. */
const pinned = computed(() => {
    const keys = [focusId.value, renamingId.value, dragging.value?.id ?? null]
        .filter((id): id is number => id !== null)
        .map((id) => `n${id}`);
    keys.push("new");
    return keys
        .map((key) => rowIndex.value.get(key))
        .filter((i): i is number => i !== undefined);
});

onMounted(() => {
    const el = scrollArea.value?.$el as HTMLElement | undefined;
    viewport.value =
        el?.querySelector<HTMLElement>('[data-slot="scroll-area-viewport"]') ?? null;
});

const virtualizer = useVirtualizer(
    computed(() => {
        const el = viewport.value;
        const list = rows.value;
        const keep = pinned.value;
        return {
            count: list.length,
            getScrollElement: () => el,
            estimateSize: () => ROW_HEIGHT,
            overscan: 12,
            getItemKey: (index: number) => list[index]?.key ?? index,
            rangeExtractor: (range: Range) => {
                const drawn = defaultRangeExtractor(range);
                const extra = keep.filter((i) => i < range.count && !drawn.includes(i));
                return extra.length ? [...drawn, ...extra].sort((a, b) => a - b) : drawn;
            },
        };
    }),
);

const drawn = computed(() => virtualizer.value.getVirtualItems()
    .map((item) => ({ item, row: rows.value[item.index] }))
    .filter((entry) => entry.row !== undefined));

const totalSize = computed(() => virtualizer.value.getTotalSize());

function measure(el: Element | null) {
    if (el) virtualizer.value.measureElement(el);
}

function scrollToRow(key: string) {
    const index = rowIndex.value.get(key);
    if (index !== undefined) virtualizer.value.scrollToIndex(index, { align: "auto" });
}

/** The row the keys are about: the one that actually has the focus, or — when
 *  the container itself was focused, which is what clicking its background
 *  does — the one carrying the tab stop. */
function currentId(): number | null {
    const active = document.activeElement as HTMLElement | null;
    if (active && active.dataset.tree === "row" && root.value?.contains(active)) {
        const id = Number(active.dataset.nodeId);
        if (position.value.has(id)) return id;
    }
    if (focusId.value !== null && position.value.has(focusId.value)) return focusId.value;
    return order.value[0] ?? null;
}

/** Give a row the keyboard. It may be far out of view, so the tab stop moves
 *  first — which pins it into the list — and the element is focused once it
 *  has been drawn. */
function focusRow(id: number | null) {
    if (id === null || !position.value.has(id)) return;
    focusId.value = id;
    scrollToRow(`n${id}`);
    void nextTick(() => {
        root.value
            ?.querySelector<HTMLElement>(`[data-tree="row"][data-node-id="${id}"]`)
            ?.focus({ preventScroll: true });
    });
}

/** Move the focus one row, and with Shift held, take everything on the way.
 *
 *  Shift+arrow is the keyboard's answer to Shift+click and works off the same
 *  anchor, which is why holding Shift and reversing direction SHRINKS the
 *  range rather than growing it in the other direction. */
function step(delta: number, extend = false) {
    const ids = order.value;
    if (!ids.length) return;
    const here = currentId();
    const at = here === null ? -1 : position.value.get(here) ?? -1;
    // Clamped, not wrapped: the end of a list of files is the end of it, and
    // a jump back to the top reads as having lost one's place.
    const next = ids[Math.min(ids.length - 1, Math.max(0, at < 0 ? 0 : at + delta))];
    focusRow(next);
    const node = byId.value.get(next);
    if (extend && node) {
        if (anchorId.value === null) anchorId.value = at < 0 ? node.id : ids[at];
        emit("update:marked", between(anchorId.value, node.id));
        emit("select", node);
    }
}

function goTo(index: number) {
    const ids = order.value;
    if (ids.length) focusRow(ids[Math.min(ids.length - 1, Math.max(0, index))]);
}

// --- picking rows -------------------------------------------------------------

/**
 * A row was chosen, with whatever was being held down at the time.
 *
 * Three gestures, and they are the three every file manager has: plain picks
 * one, Ctrl adds or removes one, Shift takes everything between the anchor and
 * here. What "between" means is the order on SCREEN — {@link order} again,
 * because a range across a folder boundary is a range a person drew with the
 * pointer, not one that has to make sense in the parent chain.
 *
 * The chosen row always becomes the selected one, even when Ctrl removed it
 * from the set: the column beside the tree shows what was last pointed at, and
 * a click that changes nothing over there reads as a click that missed.
 */
function pick(node: FileNode, event?: MouseEvent | KeyboardEvent) {
    const additive = !!event && (event.ctrlKey || event.metaKey);
    const ranged = !!event && event.shiftKey;

    if (ranged && anchorId.value !== null) {
        emit("update:marked", between(anchorId.value, node.id));
    } else if (additive) {
        const next = new Set(props.marked);
        if (next.has(node.id)) next.delete(node.id);
        else next.add(node.id);
        anchorId.value = node.id;
        emit("update:marked", [...next]);
    } else {
        anchorId.value = node.id;
        emit("update:marked", [node.id]);
    }
    emit("select", node);
}

/** Every row from one to the other, as they are drawn. */
function between(fromId: number, toId: number): number[] {
    const from = position.value.get(fromId);
    const to = position.value.get(toId);
    if (from === undefined || to === undefined) return [toId];
    const [lo, hi] = from <= to ? [from, to] : [to, from];
    return order.value.slice(lo, hi + 1);
}

// --- opening and closing ------------------------------------------------------

function setOpen(node: FileNode, open: boolean) {
    if (open) expanded.add(node.id);
    else expanded.delete(node.id);
}

/** A click on a row, or Enter on it: a folder opens or closes and stays out of
 *  the selection, anything else is chosen. See {@link opensOnPress}. */
function press(node: FileNode, event?: MouseEvent | KeyboardEvent) {
    if (!opensOnPress(node, event)) return pick(node, event);
    focusId.value = node.id;
    setOpen(node, !expanded.has(node.id));
}

/** Everything a node hangs under, opened — so a row that is asked for can be
 *  seen. The pencil beside the viewer renames the SELECTED file, and nothing
 *  stops somebody from folding its folder away first. */
function reveal(node: FileNode) {
    let parent = node.parent_id === null ? null : byId.value.get(node.parent_id) ?? null;
    while (parent) {
        expanded.add(parent.id);
        parent = parent.parent_id === null ? null : byId.value.get(parent.parent_id) ?? null;
    }
}

/** The selected row is brought into view. It is usually on screen already —
 *  it was clicked — but not when it was picked from elsewhere (an address, a
 *  search result), and then it may sit in folders that are closed: those are
 *  opened first, or there is no row to scroll to.
 *
 *  Once per selected row, and as soon as that row EXISTS: a page opened at a
 *  file's address selects it before the tree has arrived, and a tree that is
 *  reloaded after every write must not keep reopening and scrolling to a row a
 *  person has since folded away. */
let revealedId: number | null = null;
watch([() => props.selectedId, byId], ([id]) => {
    if (id === null) {
        revealedId = null;
        return;
    }
    const node = byId.value.get(id);
    if (!node || id === revealedId) return;
    revealedId = id;
    reveal(node);
    void nextTick(() => scrollToRow(`n${id}`));
}, { immediate: true });

// --- the keyboard --------------------------------------------------------------

/** What a key does to the tree; true when it acted (the key is then consumed),
 *  false when it leaves the key alone. `node` is the row with the focus. */
type TreeKey = (node: FileNode | null, event: KeyboardEvent) => boolean;

/** Open, and on the second press go in — the two halves of "show me what is
 *  in here" in the order a person presses them. */
function keyRight(node: FileNode | null): boolean {
    if (!node?.is_folder) return false;
    if (!expanded.has(node.id)) setOpen(node, true);
    else if (node.children?.length) void nextTick(() => step(1));
    return true;
}

/** Close, and from an already closed row (or a file) go out to the folder it
 *  is in — which is where the next left press closes. */
function keyLeft(node: FileNode | null): boolean {
    if (node?.is_folder && expanded.has(node.id)) setOpen(node, false);
    else if (node?.parent_id != null) focusRow(node.parent_id);
    else return false;
    return true;
}

function keySpace(node: FileNode | null, event: KeyboardEvent): boolean {
    if (!node) return false;
    if (node.is_folder && !event.ctrlKey && !event.metaKey) {
        setOpen(node, !expanded.has(node.id));
    } else {
        pick(node, event);
    }
    return true;
}

/** Ctrl+A takes the whole tree as it is DRAWN — a folded folder is not on
 *  screen, and what somebody cannot see they did not select. A plain `a` is
 *  type-ahead. */
function keyA(_node: FileNode | null, event: KeyboardEvent): boolean {
    if (!event.ctrlKey && !event.metaKey) {
        onTypeAhead(event);
        return false;
    }
    emit("update:marked", [...order.value]);
    return true;
}

function keyEscape(): boolean {
    if (props.marked.length <= 1) return false;
    emit("update:marked", props.selectedId === null ? [] : [props.selectedId]);
    return true;
}

/** One at a time, and deliberately: a rename gives ONE name, and giving one
 *  name to four files is not an operation. */
function keyRename(node: FileNode | null): boolean {
    if (!node?.can_rename) return false;
    // Both of these SELECT first, and the arrows do not. A person who
    // walks the tree with the arrows is looking for something; a
    // person who presses F2 or Delete has found it — and the column
    // beside the tree has to be showing what is about to be renamed
    // or deleted, or the answer to "which one?" is on the wrong row.
    emit("select", node);
    startRename(node.id);
    return true;
}

function keyDelete(node: FileNode | null): boolean {
    if (!node?.can_delete) return false;
    if (!markedSet.value.has(node.id)) pick(node);
    else emit("select", node);
    emit("action", "delete", node);
    return true;
}

function keyEnter(node: FileNode | null, event: KeyboardEvent): boolean {
    if (!node) return false;
    press(node, event);
    return true;
}

/** Walk one row down or up; Shift extends the marking as it goes. */
function keyStep(delta: number): TreeKey {
    return (_node, event) => {
        step(delta, event.shiftKey);
        return true;
    };
}

/** Jump to the first or the last row drawn. */
function keyEdge(last: boolean): TreeKey {
    return () => {
        goTo(last ? order.value.length - 1 : 0);
        return true;
    };
}

const TREE_KEYS = new Map<string, TreeKey>([
    ["ArrowDown", keyStep(1)],
    ["ArrowUp", keyStep(-1)],
    ["Home", keyEdge(false)],
    ["End", keyEdge(true)],
    ["ArrowRight", keyRight],
    ["ArrowLeft", keyLeft],
    ["Enter", keyEnter],
    [" ", keySpace],
    ["a", keyA],
    ["Escape", keyEscape],
    ["F2", keyRename],
    ["Delete", keyDelete],
    ["Backspace", keyDelete],
]);

function onKeydown(event: KeyboardEvent) {
    // While a name is being typed every one of these is an ordinary key. The
    // field stops them itself; this is the second lock on the same door.
    if (renamingId.value !== null || creating.value !== null) return;

    const id = currentId();
    const node = id === null ? null : byId.value.get(id) ?? null;
    const handle = TREE_KEYS.get(event.key);
    if (!handle) return onTypeAhead(event);
    if (handle(node, event)) event.preventDefault();
}

// --- type-ahead ----------------------------------------------------------------
// Typing letters jumps to the next row that starts with them. The oldest tree
// gesture there is, and the only one that scales to a folder somebody cannot
// see the bottom of.

/** How long a typed prefix stands before the next keystroke starts a new one.
 *  Long enough to type "beri" without hurrying, short enough that coming back
 *  to the keyboard a minute later does not continue an old word. */
const TYPE_GAP = 900;

let typed = "";
let typedAt = 0;

function onTypeAhead(event: KeyboardEvent) {
    // One printable character and no modifier: everything else is a command,
    // and a browser shortcut that a tree swallows is a browser somebody
    // believes is broken.
    if (event.key.length !== 1 || event.ctrlKey || event.metaKey || event.altKey) return;

    const now = Date.now();
    typed = now - typedAt > TYPE_GAP ? event.key : typed + event.key;
    typedAt = now;

    const ids = order.value;
    const current = currentId();
    const here = current === null ? -1 : position.value.get(current) ?? -1;
    // A single repeated letter walks through the rows that start with it; a
    // longer prefix stays put and narrows, so "b", "be", "ber" is one search
    // rather than three jumps.
    const from = typed.length > 1 ? Math.max(here, 0) : here + 1;
    const prefix = typed.toLowerCase();

    for (let i = 0; i < ids.length; i++) {
        const id = ids[(from + i + ids.length) % ids.length];
        const name = byId.value.get(id)?.name.toLowerCase() ?? "";
        if (name.startsWith(prefix)) {
            focusRow(id);
            event.preventDefault();
            return;
        }
    }
}

// --- renaming -------------------------------------------------------------------

function startRename(id: number) {
    const node = byId.value.get(id);
    if (!node?.can_rename) return;
    reveal(node);
    renamingId.value = id;
    void nextTick(() => scrollToRow(`n${id}`));
}

/** Begin naming a folder inside `parentId` (`null` = the project root).
 *
 *  Called from the toolbar, from a folder's menu, and from the page — all
 *  three mean the same thing, and the row is where it happens. The folder is
 *  opened first: a field inside something folded shut is a field nobody can
 *  see typing into. */
function startCreate(parentId: number | null) {
    if (!props.writable) return;
    renamingId.value = null;
    if (parentId !== null) {
        const parent = byId.value.get(parentId);
        if (parent) {
            reveal(parent);
            expanded.add(parent.id);
        }
    }
    creating.value = { parentId };
    void nextTick(() => scrollToRow("new"));
}

function endCreate(name?: string) {
    const where = creating.value;
    creating.value = null;
    if (where && name) emit("create", name, where.parentId);
}

function endRename(node: FileNode, name?: string) {
    renamingId.value = null;
    // The focus came from the field that is about to disappear; without this
    // it lands on the document and the next arrow press goes nowhere.
    void nextTick(() => focusRow(node.id));
    if (name !== undefined && name !== node.name) emit("rename", node, name);
}

// --- dragging ---------------------------------------------------------------------

function canMoveInto(parent: FileNode | null): boolean {
    const node = dragging.value;
    if (!node || !node.can_rename) return false;
    if (parent === null) return true;
    if (!parent.is_folder) return false;
    // Into itself or into its own subtree: the server refuses it (`tree.move`),
    // and a target that lights up and then errors is worse than one that does
    // not light up. The folder it already sits in is fine — that is a
    // reordering, and it is why `before` exists.
    return !within(node, parent);
}

function parentOf(node: FileNode): FileNode | null {
    return node.parent_id === null ? null : byId.value.get(node.parent_id) ?? null;
}

function group(node: FileNode): FileNode[] {
    const parent = parentOf(node);
    return parent ? parent.children ?? [] : props.nodes;
}

function onRootDragOver(event: DragEvent) {
    if (carriesFiles(event) ? !props.writable : !canMoveInto(null)) return;
    event.preventDefault();
    rootOver.value = true;
}

/** The background of the tree is the project root, and the end of it: there is
 *  no row below the last one to be dropped above. */
function onRootDrop(event: DragEvent) {
    rootOver.value = false;
    const files = Array.from(event.dataTransfer?.files ?? []);
    if (files.length) {
        if (props.writable) emit("dropFiles", files, null);
        return;
    }
    const node = dragging.value;
    if (node && canMoveInto(null)) emit("move", node, null, null);
    dragging.value = null;
}

// --- what a row sees ----------------------------------------------------------------

const context: FileTreeContext = {
    selectedId: computed(() => props.selectedId),
    primaryId: computed(() => props.primaryId),
    writable: computed(() => props.writable),
    manages: computed(() => props.manages),
    focusId,
    renamingId,
    creating,
    expanded,
    dragging,
    canMoveInto,
    parentOf,
    group,
    marked: markedSet,
    select: pick,
    press,
    act: (action, node) => {
        if (action === "rename") startRename(node.id);
        // A folder's menu creates INSIDE it; a file's, beside it — which is
        // the folder it sits in, and for a file at the root that is the root.
        else if (action === "newFolder") {
            startCreate(node.is_folder ? node.id : node.parent_id);
        } else emit("action", action, node);
    },
    rename: endRename,
    create: endCreate,
    // Whatever lands in a folder opens it: with folders closed by default, a
    // row moved or uploaded into one would otherwise vanish from view.
    moveTo: (node, parent, before) => {
        dragging.value = null;
        if (parent) expanded.add(parent.id);
        emit("move", node, parent, before);
    },
    dropFiles: (files, folder) => {
        if (!props.writable) return;
        if (folder) expanded.add(folder.id);
        emit("dropFiles", files, folder);
    },
};

provide(fileTreeKey, context);

defineExpose({ startRename, startCreate, focus: () => focusRow(focusId.value) });
</script>

<template>
    <ScrollArea ref="scrollArea">
        <div
            ref="root"
            class="min-h-full p-2 outline-none"
            :class="rootOver ? 'ring-1 ring-primary ring-inset' : ''"
            role="tree"
            :aria-label="t('projects.tree.label')"
            @keydown="onKeydown"
            @dragover="onRootDragOver"
            @dragleave="rootOver = false"
            @drop.prevent="onRootDrop"
        >
            <p
                v-if="!nodes.length && !creating"
                class="text-muted-foreground p-4 text-sm"
            >
                {{ t("projects.tree.empty") }}
            </p>
            <div v-else class="relative w-full" :style="{ height: `${totalSize}px` }">
                <div
                    v-for="{ item, row } in drawn"
                    :key="row.key"
                    :ref="(el) => measure(el as Element | null)"
                    :data-index="item.index"
                    role="none"
                    class="absolute top-0 left-0 w-full"
                    :style="{ transform: `translateY(${item.start}px)` }"
                >
                    <!-- The guides of the folders this row hangs in, one per
                         level, centred on each folder's chevron. Drawn per row
                         because there is no element around a folder's children
                         any more; stacked, they read as the one line they were.
                         Before the row, so a highlighted row paints over them. -->
                    <span
                        v-for="level in row.depth"
                        :key="level"
                        class="pointer-events-none absolute inset-y-0 w-px -translate-x-1/2 bg-border"
                        :style="{ left: `${indent(ROOT, level - 1) + GUIDE}px` }"
                        aria-hidden="true"
                    />
                    <ProjectTreeNode
                        v-if="row.kind === 'node'"
                        :node="row.node"
                        :depth="row.depth"
                    />
                    <TreeNewRow
                        v-else-if="row.kind === 'new'"
                        :depth="row.depth"
                        :taken="row.taken"
                    />
                    <p
                        v-else
                        class="text-muted-foreground py-1.5 pr-2 text-xs"
                        :style="{ paddingLeft: `${indent(ROOT, row.depth)}px` }"
                    >
                        {{ t("projects.tree.loading") }}
                    </p>
                </div>
            </div>
        </div>
    </ScrollArea>
</template>
