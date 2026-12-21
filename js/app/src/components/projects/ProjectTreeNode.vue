<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref } from "vue";
import { useI18n } from "vue-i18n";
import {
    ChevronDown,
    ChevronRight,
    Download,
    FolderPlus,
    Pencil,
    Star,
    Trash2,
    Upload,
} from "@lucide/vue";
import FileTypeIcon from "@/components/plugins/FileTypeIcon.vue";
import TreeNameInput from "./TreeNameInput.vue";
import { fileTreeKey, type DropZone } from "./treeContext";
import { carriesFiles } from "./dropImport";
import {
    ContextMenu,
    ContextMenuContent,
    ContextMenuItem,
    ContextMenuLabel,
    ContextMenuSeparator,
    ContextMenuShortcut,
    ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { indent as indentAt } from "@/lib/tree";
import type { FileNode } from "@/stores/projects";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * One row of a project's file tree. A folder is a node like any other — it
 * holds children instead of bytes — so this component branches on `is_folder`
 * and nothing else knows the difference. Its children are not in here: the
 * tree draws a flat, virtual list of rows, and the guide lines beside them
 * belong to that list ({@link ProjectFileTree}).
 *
 * Everything that is about the TREE and not about this row — which row has the
 * keyboard, which folders are closed, what is being dragged, what may be
 * dropped where — belongs to {@link ProjectFileTree} and arrives by injection.
 * This renders one row and reports what was done to it.
 *
 * The row is ONE element: the focus target, the drag source, the drop target
 * and the context menu's trigger are the same `div`, because to a person they
 * are the same thing. Only the triangle is its own control, and it is out of
 * the tab order — a tree is one tab stop, and the arrow keys are the way
 * through it.
 *
 * The row is the rail's row: ONE column at the left (a triangle for a folder,
 * the file's own icon for a file), 16px per level, a guide down the left of
 * every open folder — all of it out of `lib/tree`. The folder used to carry a
 * second icon of its own beside the triangle, which is what made this tree
 * look wider-stepped than the other one although both stepped by 16: an extra
 * column reads as indentation.
 *
 * The two trees stay separate components — this one is an editing surface,
 * with drop targets and a selection — but they may not look like two different
 * trees. Measuring by eye is how they drifted apart the first time.
 */
const props = defineProps<{
    node: FileNode;
    depth: number;
}>();

const { t } = useI18n();
const tree = inject(fileTreeKey)!;

const zone = ref<DropZone | null>(null);
let spring: ReturnType<typeof setTimeout> | undefined;

/** The admin tree has no row above it to line up with — the first level is
 *  simply the inset of the panel it sits in. */
const ROOT = 4;

const indent = computed(() => indentAt(ROOT, props.depth));
const isPrimary = computed(() => props.node.id === tree.primaryId.value);
const isMarked = computed(() => tree.marked.value.has(props.node.id));
const isCurrent = computed(() => props.node.id === tree.selectedId.value);
const open = computed(() => tree.expanded.has(props.node.id));
const renaming = computed(() => tree.renamingId.value === props.node.id);

/** Whether the holder of these files, rather than this platform, decides what
 *  they are called and whether they exist. Both flags come from the server —
 *  see `FileNode` — and they are read together here only to decide whether the
 *  menu owes an explanation. */
// Only where the asker may write at all: for a reader both flags are off
// because of who is asking (`permitted`), and "held elsewhere" would be the
// wrong reason.
const heldElsewhere = computed(() => tree.writable.value
    && !props.node.can_rename && !props.node.can_delete);

/** The names this row may not take. */
const taken = computed(() => tree.group(props.node)
    .filter((other) => other.id !== props.node.id)
    .map((other) => other.name));

function setOpen(value: boolean) {
    if (value) tree.expanded.add(props.node.id);
    else tree.expanded.delete(props.node.id);
}

/** Opening the menu selects the row. Otherwise the menu acts on one file while
 *  the panel beside it still shows another, and "delete" would be read as
 *  being about what is on screen. */
function onMenu(isOpen: boolean) {
    // Only when this row is not already part of what is picked out: a
    // right-click on one of four marked rows is a right-click on the four,
    // and collapsing that to one is how a bulk delete deletes one file.
    if (isOpen && !isMarked.value) tree.select(props.node);
}

// --- dragging ------------------------------------------------------------------

/**
 * What this row offers, from where the pointer is inside it.
 *
 * An UPLOAD only ever means "into", so only a folder answers one and a file
 * row stays transparent — see {@link onDragOver}. A node being MOVED can mean
 * three things, and which one is a matter of a few pixels: the middle half of
 * a folder is inside it, its edges are above and below it, and a file has no
 * inside, so its two halves are its two sides.
 *
 * A row never offers a place beside ITSELF — that is where the node already
 * is, and a line drawn there promises a move that is not one.
 */
function zoneAt(event: DragEvent, el: HTMLElement): DropZone | null {
    if (carriesFiles(event)) return props.node.is_folder && tree.writable.value ? "into" : null;

    const dragged = tree.dragging.value;
    if (!dragged) return null;

    const box = el.getBoundingClientRect();
    const at = (event.clientY - box.top) / (box.height || 1);

    if (props.node.is_folder && tree.canMoveInto(props.node)
            && at > 0.25 && at < 0.75) {
        return "into";
    }
    if (dragged.id === props.node.id) return null;
    if (!tree.canMoveInto(tree.parentOf(props.node))) return null;
    return at < 0.5 ? "before" : "after";
}

function onDragStart(event: DragEvent) {
    // A row whose name is not ours to change is not ours to move either: what
    // a move writes is the path.
    if (!props.node.can_rename || renaming.value) {
        event.preventDefault();
        return;
    }
    tree.dragging.value = props.node;
    // Something has to be in the payload or Firefox starts no drag at all.
    // The path, because that is what a drop anywhere else would mean.
    event.dataTransfer?.setData("text/plain", props.node.path);
    if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
}

function onDragEnd() {
    tree.dragging.value = null;
    leave();
}

/** A folder held over for a moment opens itself, so a drop three levels down
 *  needs no second trip. Only when the pointer means INSIDE it: hovering the
 *  edge of a folder means beside it, and opening it there would move the row
 *  a person is aiming at out from under the pointer. */
function onDragEnter() {
    if (!props.node.is_folder) return;
    clearTimeout(spring);
    spring = setTimeout(() => {
        if (zone.value === "into") setOpen(true);
    }, 700);
}

/**
 * Whether this row answers the drag at all, and with what.
 *
 * A row that offers something stops the event: without that, pointing at a
 * folder that refuses the drop — its own child — would fall through to the
 * background, which accepts everything as "to the project root". Releasing
 * over "Rohdaten" would then move the file to the root, which is neither what
 * was pointed at nor what was wanted. A FOLDER therefore stops the event even
 * when it says no.
 *
 * A file row during an UPLOAD is transparent instead, so the background
 * answers and lights up while it does: a drop there says "to the root" and
 * does that. Silence would be the alternative, and for an upload silence
 * means the files a person dropped are simply gone.
 */
function onDragOver(event: DragEvent) {
    const el = event.currentTarget as HTMLElement;
    const offered = zoneAt(event, el);
    if (offered === null && !props.node.is_folder) return;
    event.stopPropagation();
    zone.value = offered;
    if (offered === null) return;
    event.preventDefault();
    if (event.dataTransfer) {
        event.dataTransfer.dropEffect = carriesFiles(event) ? "copy" : "move";
    }
}

function leave() {
    zone.value = null;
    clearTimeout(spring);
    spring = undefined;
}

/** Where the offered zone becomes a request.
 *
 *  `after` is expressed as "before the next one": the server takes a single
 *  anchor, because two ways of naming the same gap are two ways of getting it
 *  wrong. The last row of a group has no next one, and `null` is exactly what
 *  "at the end" means there. */
function onDrop(event: DragEvent) {
    const offered = zone.value;
    if (offered === null && !props.node.is_folder) return;
    event.stopPropagation();
    leave();
    if (offered === null) return;
    event.preventDefault();

    const files = Array.from(event.dataTransfer?.files ?? []);
    if (files.length) {
        if (offered === "into") tree.dropFiles(files, props.node);
        return;
    }
    const dragged = tree.dragging.value;
    if (!dragged) return;
    if (offered === "into") {
        tree.moveTo(dragged, props.node, null);
        return;
    }
    const among = tree.group(props.node);
    const at = among.findIndex((other) => other.id === props.node.id);
    const before = offered === "before" ? props.node : among[at + 1] ?? null;
    // The node being dragged is not an anchor for itself — it is about to
    // leave the place it is anchoring.
    tree.moveTo(dragged, tree.parentOf(props.node),
                before && before.id === dragged.id ? among[at + 2] ?? null : before);
}

onBeforeUnmount(() => clearTimeout(spring));
</script>

<template>
        <!-- The row IS the trigger (`as-child`): a right-click anywhere on it
             opens the menu, including on the name and on the triangle, which
             is what a person expects of a tree. -->
        <ContextMenu @update:open="onMenu">
        <ContextMenuTrigger as-child>
        <div
            role="treeitem"
            data-tree="row"
            :data-node-id="node.id"
            :aria-level="depth + 1"
            :aria-selected="isMarked"
            :aria-expanded="node.is_folder ? open : undefined"
            :tabindex="node.id === tree.focusId.value ? 0 : -1"
            :draggable="node.can_rename && !renaming"
            class="group relative flex cursor-pointer items-center gap-2 rounded-md py-1.5
                   pr-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
            :class="[
                isMarked ? 'bg-accent text-accent-foreground' : 'hover:bg-muted/60',
                zone === 'into' ? 'ring-1 ring-primary' : '',
                tree.dragging.value?.id === node.id ? 'opacity-50' : '',
            ]"
            :style="{ paddingLeft: `${indent}px` }"
            @click="tree.press(node, $event)"
            @focus="tree.focusId.value = node.id"
            @dragstart="onDragStart"
            @dragend="onDragEnd"
            @dragenter="onDragEnter"
            @dragover="onDragOver"
            @dragleave="leave"
            @drop="onDrop"
        >
            <!-- Which of several marked rows the column beside the tree is
                 about. Only when there ARE several: with one, the highlight
                 already says it, and a second mark on the same row is noise. -->
            <span
                v-if="isCurrent && tree.marked.value.size > 1"
                class="bg-primary pointer-events-none absolute inset-y-1 left-0 w-0.5 rounded-full"
                aria-hidden="true"
            />

            <!-- Where the row would land: a line in the gap it would take,
                 inset to the level it would sit at — a line drawn across the
                 whole width would say "somewhere here" and the level is half
                 of what a person is choosing. `into` needs none: the ring
                 around the folder is the answer. -->
            <span
                v-if="zone === 'before' || zone === 'after'"
                class="bg-primary pointer-events-none absolute right-2 h-0.5 rounded-full"
                :class="zone === 'before' ? '-top-px' : '-bottom-px'"
                :style="{ left: `${indent}px` }"
                aria-hidden="true"
            />

            <!-- The one column: on a folder the triangle, which says that
                 the row opens — the whole row does (`opensOnPress`); the
                 triangle stops its click only so that one click is one
                 toggle and not two. -->
            <button
                v-if="node.is_folder"
                type="button"
                tabindex="-1"
                class="text-muted-foreground shrink-0"
                :aria-label="open ? t('projects.tree.collapse') : t('projects.tree.expand')"
                @click.stop="setOpen(!open)"
            >
                <component :is="open ? ChevronDown : ChevronRight" class="size-4" />
            </button>
            <FileTypeIcon
                v-else
                :content-type="node.content_type"
                :name="node.name"
                class="size-4 shrink-0 text-muted-foreground"
            />

            <TreeNameInput
                v-if="renaming"
                :name="node.name"
                :taken="taken"
                @submit="tree.rename(node, $event)"
                @cancel="tree.rename(node)"
            />
            <template v-else>
                <TooltipHint :text="node.name" overflow>
                    <span
                        class="truncate"
                        :class="node.is_folder ? 'font-medium' : ''"
                    >
                        {{ node.name }}
                    </span>
                </TooltipHint>
                <Star
                    v-if="isPrimary"
                    class="size-3.5 shrink-0 fill-current text-amber-500"
                    :aria-label="t('projects.primary')"
                />
                <span v-if="node.state === 'missing'" class="text-muted-foreground shrink-0 text-xs">
                    {{ t("projects.tree.noBytes") }}
                </span>
            </template>
        </div>
        </ContextMenuTrigger>

        <!--
            The menu of this node. Two things are worth reading:

            Rename and delete are DISABLED rather than absent when the holder
            owns them, and the reason stands under them. Absent would be the
            usual choice here — a control that cannot be used invites the
            question how to enable it — but these two existed on this page
            before, so their disappearance would be read as a bug rather than
            as an answer. The label turns the disabled row into the answer.

            "Move to the project root" only exists for a node that is not
            already there. It is a move to ONE known place, which is what can
            be offered without a target picker; a general move is a drag.
        -->
        <!--
            `close-auto-focus` is prevented because two of these entries put a
            TEXT FIELD in the row — "rename" here, "new folder" below it — and
            reka-ui hands the focus back to the trigger as it closes, which is
            this row. The field then appeared without ever having the keyboard:
            it could not be typed into and, having no focus, could never lose
            it, so clicking elsewhere left it standing. A box that ignores
            every click is a worse bug than the wrong thing being focused.
        -->
        <ContextMenuContent @close-auto-focus="(event: Event) => event.preventDefault()">
            <ContextMenuItem
                v-if="!node.is_folder && tree.manages.value"
                :disabled="isPrimary"
                @select="tree.act('primary', node)"
            >
                <Star class="size-4" />
                {{ t("projects.primary") }}
            </ContextMenuItem>
            <template v-if="node.is_folder && tree.writable.value">
                <ContextMenuItem @select="tree.act('newFolder', node)">
                    <FolderPlus class="size-4" />
                    {{ t("projects.folder.add") }}
                </ContextMenuItem>
                <ContextMenuItem @select="tree.act('upload', node)">
                    <Upload class="size-4" />
                    {{ t("projects.upload.button") }}
                </ContextMenuItem>
            </template>
            <!-- A folder downloads as a zip of what is under it, a file as
                 itself. Not gated on the two flags above, nor on managing the
                 project: reading is not changing, whoever reads the files may
                 take them as a zip, and a mirrored file is as readable as any
                 other. -->
            <ContextMenuItem
                :disabled="node.state === 'missing'"
                @select="tree.act('download', node)"
            >
                <Download class="size-4" />
                {{ node.is_folder ? t("projects.file.downloadZip") : t("projects.file.download") }}
            </ContextMenuItem>
            <ContextMenuSeparator />
            <ContextMenuItem
                :disabled="!node.can_rename"
                @select="tree.act('rename', node)"
            >
                <Pencil class="size-4" />
                {{ t("projects.file.rename") }}
                <ContextMenuShortcut>F2</ContextMenuShortcut>
            </ContextMenuItem>
            <ContextMenuItem
                variant="destructive"
                :disabled="!node.can_delete"
                @select="tree.act('delete', node)"
            >
                <Trash2 class="size-4" />
                {{ t("projects.file.delete") }}
                <ContextMenuShortcut>{{ t("projects.tree.deleteKey") }}</ContextMenuShortcut>
            </ContextMenuItem>
            <ContextMenuLabel v-if="heldElsewhere" class="max-w-56 whitespace-normal">
                {{ t("projects.file.heldElsewhere") }}
            </ContextMenuLabel>
            <ContextMenuLabel v-else-if="!tree.writable.value" class="max-w-56 whitespace-normal">
                {{ t("projects.permissions.readOnlyHint") }}
            </ContextMenuLabel>
        </ContextMenuContent>
        </ContextMenu>
</template>
