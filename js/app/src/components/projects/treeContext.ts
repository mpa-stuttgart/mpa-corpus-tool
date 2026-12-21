import type { InjectionKey, Ref } from "vue";
import type { FileNode } from "@/stores/projects";

/**
 * What a row of the admin file tree needs to know about the tree it is in.
 *
 * Handed down by `provide`/`inject` rather than by props, because the rows are
 * recursive: a value that has to reach the fourth level would be relayed by
 * every level above it, and every one of those would have to be touched again
 * the next time something is added. The row emits nothing any more either —
 * an event from depth four is the same relay in the other direction.
 *
 * All of it belongs to {@link ProjectFileTree}, which owns the keyboard, the
 * open folders, the drag in flight and the row being renamed. A row reads.
 */

/** What a row can ask the page for — from its context menu, its keys, or a
 *  button beside the tree, which is why {@link ProjectFileTree} passes these
 *  on rather than doing them: they need the store, the dialogs and the upload
 *  input, and those belong to {@link ProjectsView}. */
export type NodeAction =
    | "rename" | "delete" | "primary" | "newFolder" | "upload"
    | "download";

export interface FileTreeContext {
    /** The node the pane beside the tree is showing. */
    selectedId: Ref<number | null>;
    /** Every node that is picked out, the selected one among them. A row is
     *  highlighted because it is in here, not because it is the selected one:
     *  with a single selection the two are the same set, and with several the
     *  highlight is what a person is looking at. */
    marked: Ref<ReadonlySet<number>>;
    /** The project's primary file, the one it opens on. */
    primaryId: Ref<number | null>;
    /** Whether the asker may add to the tree: upload, new folders
     *  (`permissions.write`, 2026-10-14). */
    writable: Ref<boolean>;
    /** Whether the asker manages the project: the primary, a folder's
     *  archive (`permissions.manage`). */
    manages: Ref<boolean>;
    /** The row that carries the tab stop. A tree is ONE stop, not one per
     *  file — a person tabbing through the page should not have to pass
     *  through two hundred reports to reach the panel behind them. */
    focusId: Ref<number | null>;
    /** The row being renamed in place, if any. */
    renamingId: Ref<number | null>;
    /** The folder a new one is being named in — `parentId: null` being the
     *  project root — or `null` while nobody is creating anything. Not a
     *  boolean plus an id: "creating, somewhere" is not a state this can be
     *  in, and two refs that must agree eventually disagree. */
    creating: Ref<{ parentId: number | null } | null>;
    /** Folders the person has OPENED. A folder is closed until it is opened:
     *  a project of thousands of files that loaded with every folder open was
     *  a list nobody could find anything in. What has to be seen is opened on
     *  purpose instead — the path to a selected row, the folder a new one is
     *  named in, the folder something was dropped or moved into. */
    expanded: Set<number>;
    /** The node being dragged inside the tree, if any. `null` during an
     *  operating-system file drop — that is an upload and a different
     *  gesture. */
    dragging: Ref<FileNode | null>;
    /** Whether what is being dragged may end up as a child of this folder,
     *  `null` being the project root. Refuses what a person could not mean (a
     *  folder into itself) and what the server refuses anyway (into its own
     *  subtree). The folder it ALREADY sits in is allowed: that is a
     *  reordering, and reordering is the point. */
    canMoveInto(parent: FileNode | null): boolean;
    /** The folder a node sits in, `null` for the project root. */
    parentOf(node: FileNode): FileNode | null;
    /** A node's whole sibling group, in the order it is drawn, the node
     *  included — what "the row below this one" means, and what a new name
     *  must not collide with. */
    group(node: FileNode): FileNode[];
    /** A row was chosen. The event decides what that means — plain replaces
     *  the selection, Ctrl adds to it, Shift extends to it — which is why it
     *  is passed rather than read here. */
    select(node: FileNode, event?: MouseEvent | KeyboardEvent): void;
    /** A row was clicked, or Enter was pressed on it: a folder opens or
     *  closes, anything else is chosen ({@link opensOnPress}). */
    press(node: FileNode, event?: MouseEvent | KeyboardEvent): void;
    act(action: NodeAction, node: FileNode): void;
    /** Done typing in a row: with a name, that is what it should be called;
     *  without one, the rename was given up. An unchanged name is not a
     *  write either way. */
    rename(node: FileNode, name?: string): void;
    /** Done typing in the new row: with a name, make the folder; without one,
     *  the creation was given up. */
    create(name?: string): void;
    /** Take a drop: `node` becomes a child of `parent` (`null` = the project
     *  root), sitting directly above `before` — or last, when that is null. */
    moveTo(node: FileNode, parent: FileNode | null, before: FileNode | null): void;
    dropFiles(files: File[], folder: FileNode | null): void;
}

export const fileTreeKey = Symbol("mpa.fileTree") as InjectionKey<FileTreeContext>;

/**
 * Whether pressing a row opens or closes it rather than choosing it.
 *
 * A plain click on a folder opens it, and nothing else happens: the column
 * beside the tree keeps the file it was showing. Choosing a folder used to
 * replace that file with a pane saying "a folder" — a click that took the
 * reader away to show nothing, while the one thing a person clicks a folder
 * for, seeing what is in it, needed the small triangle. The holdings tree on
 * the workbench has always opened a folder on a click; the two trees now agree.
 *
 * Ctrl and Shift still pick a folder: they are selection gestures, and marking
 * a folder among files is how several things are deleted at once. And the
 * context menu still chooses the row it was opened on, which is where a
 * folder's own actions and its analysis scope are.
 */
export function opensOnPress(node: Pick<FileNode, "is_folder">,
                             event?: Pick<MouseEvent, "ctrlKey" | "metaKey" | "shiftKey">,
): boolean {
    return node.is_folder && !(event?.ctrlKey || event?.metaKey || event?.shiftKey);
}

/**
 * What a row offers the thing being dragged over it.
 *
 * `into` makes the node a child of the row; `before` and `after` make it a
 * SIBLING of the row, above or below it. The distinction is the whole reason
 * an order can be arranged at all — without it a drop can only ever mean
 * "somewhere in this folder", and where in it stays the computer's decision.
 *
 * Which one a row offers comes from where the pointer is inside it: over a
 * folder the middle half means `into` and the edges mean beside it, over a
 * file the top half means above and the bottom half below. `null` is a row
 * that offers nothing, and a row that offers nothing lets the drag through to
 * the background.
 */
export type DropZone = "before" | "after" | "into";

/**
 * One line of the tree as it is drawn: a node at its depth, or the row in which
 * a new folder is being named. `key` is what the virtual list keys by, so a row
 * keeps its component when rows above it open or close.
 */
export type TreeRow =
    | { kind: "node"; key: string; node: FileNode; depth: number }
    | { kind: "new"; key: string; depth: number; taken: string[] }
    | { kind: "loading"; key: string; depth: number };

/**
 * The tree flattened to the rows on screen, top to bottom — what "the row below
 * this one", a Shift-range and Ctrl+A are all measured against.
 *
 * The children of a folder not in `expanded` are left out — folders start
 * closed. An opened folder whose level has not arrived yet (no `children`)
 * holds one row saying so. `creatingIn` is where a folder
 * is being named: `undefined` for nowhere, `null` for the project root. That
 * row is the last one of its group, and a folder with nothing in it still shows
 * it, or the field would have nowhere to stand.
 */
export function visibleRows(nodes: FileNode[], expanded: ReadonlySet<number>,
                            creatingIn?: number | null): TreeRow[] {
    const out: TreeRow[] = [];
    const visit = (group: FileNode[], depth: number) => {
        for (const node of group) {
            out.push({ kind: "node", key: `n${node.id}`, node, depth });
            if (!node.is_folder || !expanded.has(node.id)) continue;
            if (node.children === undefined) {
                out.push({ kind: "loading", key: `l${node.id}`, depth: depth + 1 });
                continue;
            }
            if (node.children.length) visit(node.children, depth + 1);
            if (creatingIn === node.id) {
                out.push({ kind: "new", key: "new", depth: depth + 1,
                           taken: (node.children ?? []).map((c) => c.name) });
            }
        }
    };
    visit(nodes, 0);
    if (creatingIn === null) {
        out.push({ kind: "new", key: "new", depth: 0, taken: nodes.map((n) => n.name) });
    }
    return out;
}

/** Whether `node` is `ancestor` or sits somewhere below it. The one question
 *  a drop target cannot answer by itself: a row knows its parent, not its
 *  descendants. */
export function within(ancestor: FileNode, node: FileNode): boolean {
    if (ancestor.id === node.id) return true;
    return (ancestor.children ?? []).some((child) => within(child, node));
}

/** Characters a name may not contain, as the server reads it
 *  (`_BAD_NAME` in `api/routes/projects/_common.py`). Checked here as well so a
 *  slash is refused while it is being typed rather than after a round trip —
 *  the server stays the one that decides. */
// eslint-disable-next-line no-control-regex
const BAD_NAME = /[/\\:*?"<>|\x00-\x1f]/;

/** The longest name the server takes. */
const NAME_MAX = 200;

/** Whether a typed name can be a file name at all — the shape of it, not
 *  whether it is free. */
export function wellFormed(name: string): boolean {
    const trimmed = name.trim();
    return trimmed.length > 0
        && trimmed.length <= NAME_MAX
        && trimmed !== "."
        && trimmed !== ".."
        && !BAD_NAME.test(trimmed);
}
