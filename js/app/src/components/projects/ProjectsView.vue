<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
    Download,
    Eye,
    FolderPlus,
    FolderTree,
    Loader2,
    Lock,
    LockOpen,
    Pencil,
    Plus,
    Pause,
    RefreshCw,
    Server,
    Shapes,
    Share2,
    Star,
    Trash2,
    Upload,
    X,
    Zap,
} from "@lucide/vue";
import ProjectFileTree from "./ProjectFileTree.vue";
import type { NodeAction } from "./treeContext";
import { useListDrop } from "./useListDrop";
import { useFileSteps } from "./useFileSteps";
import { useAddressedReveal } from "./useAddressedReveal";
import NewProjectDialog from "./NewProjectDialog.vue";
import NewProjectFromFiles from "./NewProjectFromFiles.vue";
import AspectScopeButton from "./AspectScopeButton.vue";
import { inheritedNames } from "./aspectStates";
import DemandDialog from "./DemandDialog.vue";
import ShareDialog from "./ShareDialog.vue";
import ProjectGroupButton from "./ProjectGroupButton.vue";
import { AspectLevelsDialog, FileItemsView } from "@mpa/corpus-pipeline-editor";
import AnalysisStatusBar from "@/components/analysis/AnalysisStatusBar.vue";
import PageHeader from "@/components/shell/PageHeader.vue";
import TourHelpButton from "@/components/tour/TourHelpButton.vue";
import { apiUrl } from "@/lib/apiBase";
import FileView from "@/components/plugins/FileView.vue";
import SearchInput from "@/components/search/SearchInput.vue";
import FileTypeIcon from "@/components/plugins/FileTypeIcon.vue";
import { Badge } from "@/components/ui/badge";
import { Button, TooltipButton } from "@/components/ui/button";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { TooltipHint } from "@/components/ui/tooltip";
import { useAdminStore } from "@/stores/admin";
import { administersCurrentGroup, currentGroupOf, useAuthStore } from "@/stores/auth";
import GroupMembers from "@/components/groups/GroupMembers.vue";
import GroupPrompts from "@/components/groups/GroupPrompts.vue";
import GroupSettings from "@/components/groups/GroupSettings.vue";
import GroupUsage from "@/components/usage/GroupUsage.vue";
import SearchRings from "@/components/groups/SearchRings.vue";
import { enterGroup } from "@/lib/groupSwitch";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
    mayManage, mayWrite, useProjectsStore, type FileNode, type ProjectSummary,
} from "@/stores/projects";
import { askConfirm } from "@/lib/confirm";

/**
 * Admin Projects page (`/admin/projects`). A project is the unit of work: a
 * name, a description, and a multi-level tree of files, one of which may be the
 * project's primary — what the surface opens and whose extracted metadata
 * stands for the project.
 *
 * Three columns, from the coarse to the fine: the projects, the tree of the
 * open one, and the file that is selected in it. The file used to sit UNDER
 * the tree, which cost it half of a half — a report page rendered into a strip
 * a few hundred pixels high, on a page whose whole purpose is looking at one.
 * A column also survives a deep tree, where the stacked version pushed the
 * viewer off the bottom.
 *
 * Uploading is a drop onto a folder (or onto the project, for the root), and
 * the path decides where a file lands: the server creates the folders a path
 * names, so a dropped directory needs no ordering from here. The list on the
 * left takes a drop too, and there the same gesture means two things: onto a
 * project, the files go into it; onto the list itself, they BECOME one — see
 * {@link NewProjectFromFiles}, which asks the one thing a drop cannot say.
 *
 * What may be done to a node comes from the SERVER, per node (`can_rename`,
 * `can_delete`), and the right-click menu and the buttons read the same two
 * flags. A project bound to a holder is a reflection of somebody's directory:
 * renaming a row there is undone by the next listing and deleting one brings
 * it back as a new file. The routes refuse it; this only stops the gesture.
 *
 * Every signed-in person reaches it (2026-10-14): the server lists the
 * projects they see, and each control here stands only where their permission
 * on the project allows it — `write` for the files, `manage` for the project
 * itself (scope, group, shares, delete). What is the machine's and not the
 * corpus's — the analysis status, the steps of a file, its division, the
 * levels — stays the global admin's. This is the ONLY page about the
 * holdings since 2026-08-22: the Documents page beside it listed the same
 * files flat, with their per-stage analysis status, and two pages that own the
 * same rows disagree the moment one of them is not reloaded. What it could do
 * and this could not came along — the state of the analysis in the header, the
 * per-file stages and the re-analysis beside the file, the division of the file
 * next to the viewer, and the settings of the run.
 */
const { t } = useI18n();
const auth = useAuthStore();
const store = useProjectsStore();
const admin = useAdminStore();

/** Who also sees the machine behind the corpus — analysis status, steps,
 *  the division of a file, the levels: the admins of the group one reads in,
 *  whose pipelines analyse it (2026-10-15), and the global admin. Those
 *  routes are theirs (`require_machine`), so nobody else is shown a control
 *  that would only collect a refusal. */
const machine = computed(() => administersCurrentGroup(auth.user));
/** What the asker may do to the OPEN project: its files, and itself. */
const canWrite = computed(() => mayWrite(store.current));
const canManage = computed(() => mayManage(store.current));
/** Where the scope picker asks "what runs": through the project, for who
 *  manages it — a group's admin as much as the global admin (2026-10-15). */
const runsAt = computed(() => (store.current && canManage.value && store.aspectPipelineId != null
    ? `/api/projects/${store.current.id}/aspects/runs`
    : null));
/** Whether a new project can be made here at all — somewhere to put it. */
const canCreate = computed(() => store.creatableGroups.length > 0);

/**
 * The page of the group one reads in (2026-10-15), titled with its name
 * (2026-12-01): its projects, and the ones shared into it below them; for the
 * group's admins a second tab with its members, a third with what its
 * research agent is told (2026-10-21) and a fourth with its settings — name,
 * description, whether its members compare, the description of its holdings
 * (2026-12-14) — and a fifth with what the group uses: storage, tokens and
 * pipeline time (2026-12-16). Which pipeline it analyses with is the
 * editor's, where the pipelines are; what the installation sets for every
 * group is the global admin's page. Another group is another page — the
 * rail's switcher, or a link to one of its projects, which moves the whole
 * page there.
 */
const group = computed(() => currentGroupOf(auth.user));
type PageTab = "projects" | "members" | "prompts" | "settings" | "usage";
const pageTab = ref<PageTab>("projects");
const staffs = computed(() => group.value !== null && administersCurrentGroup(auth.user));
watch(staffs, (may) => {
    if (!may) pageTab.value = "projects";
});

watch(() => store.elsewhere, (there) => {
    if (!there) return;
    store.elsewhere = null;
    void enterGroup(there.groupId, { name: "projects", query: { project: String(there.projectId) } });
});

const shareOpen = ref(false);

const selected = ref<FileNode | null>(null);

/** Every node picked out in the tree, the selected one among them. One id in
 *  the common case — the multiple selection is for doing the same thing to
 *  several files at once, and there is exactly one such thing (deleting) plus
 *  the drag. */
const marked = ref<number[]>([]);

/** Those of them the tree could actually act on, as nodes. */
const markedNodes = computed(() => {
    // A set, because Ctrl+A in a project of thousands of files marks thousands
    // of them, and a lookup per node in a list per node is millions.
    const ids = new Set(marked.value);
    return store.flat.filter((n) => ids.has(n.id));
});

const several = computed(() => markedNodes.value.length > 1);

/**
 * Which of the three columns are on screen, and how the width is divided.
 *
 * They arrive as the work does, the way the research workbench's do: the
 * projects, then the tree of the open one, then the file picked out of it. Two
 * columns standing there saying "pick a project on the left" were two columns
 * of nothing — the sentence is only needed because the column was there, and
 * with the column gone so is the sentence.
 *
 * The panels carry an `id` and an `order`, which is what lets reka add and
 * remove one without the others losing their place.
 */

/** A file column needs something to say: a file picked out, a folder (which
 *  says what may be done to it), or several files at once. */
const fileColumn = computed(() => Boolean(store.current) && (several.value || !!selected.value));

/**
 * Only the file column names a width, and that is not a preference.
 *
 * reka rebuilds the whole layout whenever the set of panels changes, out of the
 * `default-size` each mounted panel declares — and it reads them before a
 * CHANGED one has propagated. A width dealt out per configuration therefore
 * arrives as the old value beside the new one ("Invalid layout total size:
 * 100%, 68%"), which reka then normalises into something nobody asked for. So
 * no panel that outlives a configuration change carries a size: the two that
 * are always there share what the file column leaves, which is 100 alone,
 * 50/50 as a pair, and a little under a quarter each beside an open file.
 */
const FILE_WIDTH = 55;

/**
 * How wide the list of projects may be once one of them is open.
 *
 * A CONSTRAINT and not a width, which is the only way to say this given the
 * paragraph above: constraints are re-read whenever they change
 * (`reevaluatePanelConstraints`) and are applied to whatever layout reka has
 * just built, so nothing here can arrive stale beside a size from the previous
 * configuration. The unsafe default layout is still 50/50 or a third each;
 * `validatePanelGroupLayout` clamps this panel to the cap and hands the
 * remainder to the tree.
 *
 * Only once a project is open, because that is when the list becomes a
 * sidebar: with nothing chosen it is the whole page, and a cap there would
 * leave three quarters of the window blank. And a cap rather than a fixed
 * width so it stays draggable between `min-size` and this.
 */
const LIST_WIDTH_MAX = 20;

/**
 * The cap, applied one frame AFTER the layout it constrains exists.
 *
 * Bound directly to `store.current`, the constraint changed in the same tick
 * the tree panel mounts: reka re-reads constraints on the prop change
 * (`reevaluatePanelConstraints`) and resizes against a layout whose panel
 * count is still the old one — an "Assertion failed!" out of
 * `adjustLayoutByDelta`, and the whole page unmounts over it (found on the
 * night tour, 2026-09-01). Two frames later the group has registered its
 * panels and the same constraint is what the doc-comment above promises.
 */
const listMax = ref<number | undefined>(undefined);
watch(() => !!store.current, (open) => {
    if (!open) {
        listMax.value = undefined;
        return;
    }
    requestAnimationFrame(() => requestAnimationFrame(() => {
        listMax.value = store.current ? LIST_WIDTH_MAX : undefined;
    }));
}, { immediate: true });

/**
 * Put the file column away.
 *
 * There is no separate "open" state to close: the column exists because
 * something is picked out in the tree, so closing it is dropping that. Which
 * also un-highlights the row — right, because the column standing open on a
 * file and the tree pointing at another one would be two answers to what is
 * selected.
 */
function closeFile() {
    selected.value = null;
    marked.value = [];
}

const dialogOpen = ref(false);
const busy = ref(false);
const reindexing = ref(false);
/** The "compute one thing now" dialog, and which file it is about. A demand is
 *  always about a THING, so there is nothing to open it for without one. */
const demandOpen = ref(false);
const note = ref<string>();
const fileInput = ref<HTMLInputElement | null>(null);
const treeRef = ref<InstanceType<typeof ProjectFileTree> | null>(null);
const query = ref("");
// `items`: how the file was divided and what the corpus holds about each
// piece. It was `figures` — one type, of one item, of one branch.
type Tab = "viewer" | "items";
const tab = ref<Tab>("viewer");

/** Projects by name — the coarse filter the flat document list used to be.
 *  Which FILE holds a number is what the search column answers. */
const shown = computed(() => {
    const q = query.value.trim().toLowerCase();
    if (!q) return store.projects;
    return store.projects.filter((p) => p.name.toLowerCase().includes(q));
});

/** The group's own projects, then the ones another group shared into it —
 *  each of those says whose it is. */
const sections = computed(() => {
    const own = shown.value.filter((p) => !group.value || (p.group?.id ?? group.value.id) === group.value.id);
    const shared = shown.value.filter((p) => !own.includes(p));
    return [
        { key: "own", title: null as string | null, rows: own },
        { key: "shared", title: t("groups.sharedIn"), rows: shared },
    ].filter((section) => section.rows.length > 0);
});

/** What may be done to a project's files, and why — the one answer both the
 *  list and the header draw.
 *
 *  Asked of the PROJECT and not of the plugin behind it. A project that lives
 *  here and one mirrored from a machine that shares a folder read-write are
 *  the same amount of writable, and a person deciding where to put a file
 *  should not have to know which of the two they are looking at. What differs
 *  is the reason a directory is read-only, and that is what the tooltip is
 *  for: nobody is connected, the directory is no longer offered, or the
 *  machine that holds it shares it for reading.
 *
 *  The order is the order a person does things in — put a file in, take one
 *  out, rename one — not the alphabetical one the server sorts by. */
const GESTURES = ["upload", "delete", "rename"] as const;

function access(project: ProjectSummary | null | undefined) {
    // The asker's own permission comes first: a project they may only read is
    // read-only for them whatever its holder allows.
    if (project && !mayWrite(project)) {
        return {
            writable: false,
            hint: t("projects.permissions.readOnlyHint"),
            label: t("projects.access.readOnly"),
        };
    }
    const source = project?.source;
    const permissions = GESTURES.filter((g) => source?.permissions?.includes(g));
    const writable = permissions.length > 0;
    let hint: string;
    if (writable) {
        hint = t("projects.access.allows", {
            what: permissions.map((g) => t(`projects.access.permission.${g}`)).join(", "),
        });
    } else if (source?.kind === "mirror" && !source.connected) {
        hint = t("projects.access.awayHint");
    } else if (source?.offered === false) {
        hint = t("projects.source.notOfferedHint");
    } else {
        hint = t("projects.access.readOnlyHint");
    }
    return {
        writable,
        hint,
        label: writable ? t("projects.access.readWrite") : t("projects.access.readOnly"),
    };
}

// --- the analysis, per file --------------------------------------------------
const { steps, stepsDone, documentsLoaded } = useFileSteps(selected, machine);

// The tab stays where it is when another file is picked: somebody going
// through the pieces of one report after another wants the pieces of the next
// (2026-11-02; until then every pick went back to the viewer). It changes only
// where the tab is not there — a folder, or a person who may not see the
// analysis.
watch(selected, (node) => {
    if (tab.value === "items" && !(node && !node.is_folder && machine.value)) {
        tab.value = "viewer";
    }
});

/** Something was computed for the open file: re-read what the panel shows, so
 *  the step chips and the division move with it. */
async function onDemandServed(items: number) {
    if (!items) return;
    note.value = t("projects.demand.done", { n: items });
    await store.refresh();
    selected.value = selected.value
        ? store.flat.find((n) => n.id === selected.value?.id) ?? null
        : null;
}

/** What this project is analysed FOR. The base every file in it inherits, and
 *  the one gesture on this page that can put thousands of items into the
 *  backlog — so it says what it just granted, which is the size of what it
 *  started. */
async function setProjectAspects(chosen: string[] | null) {
    // A project's picker never proposes `null` ("follow the source" is a
    // file's); read as nothing chosen all the same.
    const names = chosen ?? [];
    const project = store.current;
    if (!project) return;
    const before = new Set(project.aspects ?? []);
    if (!(await store.setAspects(project.id, names))) return;
    const added = names.filter((a) => !before.has(a));
    note.value = added.length
        ? t("projects.aspects.granted", { names: added.join(", ") })
        : t("projects.aspects.revoked");
}

/** Whether the regular runs pick this project up. Says what it just did,
 *  because both directions are quiet on screen: nothing is deleted, and the
 *  backlog comes back by itself. */
async function setProjectAnalysis(enabled: boolean) {
    const project = store.current;
    if (!project) return;
    if (!(await store.setAnalysisEnabled(project.id, enabled))) return;
    note.value = enabled ? t("projects.analysis.resumed") : t("projects.analysis.stopped");
}

/** What a proposed base would stop, asked by the picker before it takes
 *  anything away. */
function checkProject(names: string[] | null) {
    const project = store.current;
    return project ? store.previewAspects(project.id, names ?? []) : Promise.resolve(null);
}

/** The same question for what one folder or file adds. */
function checkNode(node: FileNode) {
    return (names: string[] | null) => {
        const project = store.current;
        return project ? store.previewAspects(project.id, names, node.id) : Promise.resolve(null);
    };
}

/** The analysis levels dialog — the same one the pipeline editor opens. */
const levelsOpen = ref(false);

/** Saved levels change what every scope button is called and offers, so the
 *  listing and the open project are read again. */
async function levelsSaved() {
    await store.load();
    await store.refresh();
}

/** What ONE row adds on top of what it inherits (on a file whose source set
 *  its scope: what replaces that scope, `null` following the source again).
 *  A folder's addition reaches everything under it, which is the whole reason
 *  to annotate a folder. */
async function setNodeAspects(node: FileNode, names: string[] | null) {
    await store.setFileAspects(node.id, names);
    // The tree is reloaded, so the object behind `selected` is a different one:
    // re-point it, or the panel keeps drawing the set from before the write.
    selected.value = store.flat.find((n) => n.id === node.id) ?? null;
}

/** Re-analyse one file: drop every step of the PRIMARY pipeline for it and let
 *  the worker compute them again. Which steps those are is the pipeline's
 *  business — this used to name a set of node kinds ("vlm" meant page text plus
 *  figures), which was a guess about what a pipeline contains. */
async function reanalyse(node: FileNode) {
    const pipelineId = admin.status?.pipeline?.id;
    if (reindexing.value || !pipelineId) return;
    if (!(await askConfirm({
        title: t("confirm.reanalyse.title"),
        message: t("documents.reindexConfirm", { name: node.name }),
        action: t("confirm.reanalyse.action"),
    }))) return;
    reindexing.value = true;
    try {
        await admin.recompute(pipelineId, [node.id]);
        documentsLoaded();
        await admin.loadDocuments();
    } finally {
        reindexing.value = false;
    }
}

/** Where an upload or a new folder goes: the selected folder, or the folder the
 *  selected FILE sits in — "next to what I am looking at" is what a person
 *  means by it, and a file has no inside. */
const targetFolder = computed<FileNode | null>(() => {
    const node = selected.value;
    if (!node) return null;
    if (node.is_folder) return node;
    return store.flat.find((n) => n.id === node.parent_id) ?? null;
});

onMounted(() => {
    void store.load();
    if (machine.value) void admin.loadDocuments();
});

/** The listing, and for the global admin the analysis state beside it. */
function reload() {
    void store.load();
    if (machine.value) void admin.loadDocuments();
}

/** Move the open project to another group the asker administers. */
async function moveToGroup(groupId: number) {
    const project = store.current;
    if (!project) return;
    busy.value = true;
    if (await store.moveToGroup(project.id, groupId)) {
        note.value = t("projects.group.moved", {
            group: store.current?.group?.name ?? "" });
    }
    busy.value = false;
}

async function openProject(id: number) {
    selected.value = null;
    marked.value = [];
    await store.open(id);
}

async function onCreated(id: number) {
    await openProject(id);
}

/** The piece the analysis tab reveals, or null. Set only by the request
 *  below — nothing else on this page arrives FOR one piece. */
/** The piece of the open file an address asked to see (`?file=&item=`). */
const revealed = useAddressedReveal(selected, marked, () => (tab.value = "items"), openProject);

/** Begin naming a folder. Like a rename, this only STARTS it: the name is
 *  typed in a row of the tree, which is where it will stand. */
function createFolder() {
    if (!store.current) return;
    treeRef.value?.startCreate(targetFolder.value?.id ?? null);
}

async function onCreateFolder(name: string, parentId: number | null) {
    if (!store.current) return;
    busy.value = true;
    await store.addFolder(store.current.id, name, parentId);
    busy.value = false;
}

/** Start the rename of a row — which is all this does, because the name is
 *  typed IN the row. Every way in ends here: the menu, F2, and the pencil
 *  beside the viewer, which is why it is worth having one. */
function renameNode(node: FileNode) {
    if (!node.can_rename) return;
    treeRef.value?.startRename(node.id);
}

/** The name a row was given, once somebody pressed Enter on it. */
async function applyRename(node: FileNode, name: string) {
    busy.value = true;
    await store.moveFile(node.id, { name });
    busy.value = false;
    selected.value = store.flat.find((n) => n.id === node.id) ?? null;
}

/** A row dropped: into a folder, between two rows, or onto the tree's
 *  background — `null` for the folder being the project root and `null` for
 *  the anchor being "last in it".
 *
 *  The same route as a rename, and therefore the same permission: what a move
 *  changes is the path, and a mirrored path is the holder's. The server
 *  refuses a move into a node's own subtree; the tree offers no such target,
 *  so this only ever sends one it accepts. */
async function onMove(node: FileNode, folder: FileNode | null,
                      before: FileNode | null) {
    // Dragging one of several marked rows drags all of them — that is what
    // marking them was for. A node whose folder is coming along is left out:
    // its path follows its parent's, and moving it separately would take it
    // OUT of the folder somebody is moving.
    const ids = new Set(marked.value);
    const nodes = new Map(store.flat.map((n) => [n.id, n]));
    const dragged = several.value && ids.has(node.id)
        ? markedNodes.value.filter((n) => n.can_rename && !underAMarkedFolder(n, ids, nodes))
        : [node].filter((n) => n.can_rename);
    if (!dragged.length) return;

    busy.value = true;
    // Forward order against the same anchor keeps them in the order they were
    // in: inserting X before A gives [X, A], then Y before A gives [X, Y, A].
    for (const one of dragged) {
        const ok = await store.moveFile(one.id, {
            parent_id: folder?.id ?? null,
            before_id: before?.id ?? null,
        });
        if (!ok) break;
    }
    busy.value = false;
    // What was moved stays picked out — it is what a person is looking for
    // after a drop, and leaving the old marks would point the column beside
    // the tree at rows nobody touched.
    marked.value = dragged.map((n) => n.id);
    selected.value = store.flat.find((n) => n.id === node.id) ?? null;
}

/** Whether one of this node's ancestors is marked too. */
function underAMarkedFolder(node: FileNode,
                            ids: ReadonlySet<number> = new Set(marked.value),
                            nodes: ReadonlyMap<number, FileNode> =
                                new Map(store.flat.map((n) => [n.id, n]))): boolean {
    let parent = node.parent_id;
    while (parent !== null) {
        if (ids.has(parent)) return true;
        parent = nodes.get(parent)?.parent_id ?? null;
    }
    return false;
}

/**
 * Delete what is picked out — one node, or all of them.
 *
 * Several at once are deleted DEEPEST FIRST, because a folder that still holds
 * something is refused (`tree.remove`): picking a folder and its contents and
 * deleting them in the order they are drawn would fail on the folder every
 * time. One refusal stops the rest, so a half-done delete says which file it
 * stopped at rather than leaving a gap somewhere in the middle.
 */
async function deleteNode(node: FileNode) {
    const targets = several.value && marked.value.includes(node.id)
        ? markedNodes.value.filter((n) => n.can_delete)
        : [node].filter((n) => n.can_delete);
    if (!targets.length) return;

    const question = targets.length > 1
        ? t("projects.file.deleteManyConfirm", { n: targets.length })
        : t("projects.file.deleteConfirm", { name: targets[0].name });
    if (!(await askConfirm({
        title: t("confirm.deleteFile.title"),
        message: question,
        action: t("confirm.deleteFile.action"),
        destructive: true,
    }))) return;

    busy.value = true;
    const deepest = [...targets].sort(
        (a, b) => b.path.split("/").length - a.path.split("/").length);
    for (const target of deepest) {
        if (!(await store.removeFile(target.id))) break;
    }
    busy.value = false;
    selected.value = null;
    marked.value = [];
}

/** The whole project as one archive — the same route without a folder. */
function downloadProject() {
    if (!store.current) return;
    const link = document.createElement("a");
    link.href = apiUrl(`/api/projects/${store.current.id}/archive`);
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
}

async function deleteProject() {
    const project = store.current;
    if (!project) return;
    if (!(await askConfirm({
        title: t("confirm.deleteProject.title"),
        message: t("projects.deleteConfirm", { name: project.name }),
        action: t("confirm.deleteProject.action"),
        destructive: true,
    }))) return;
    busy.value = true;
    await store.remove(project.id);
    busy.value = false;
    selected.value = null;
}

/** One place where the row's menu meets the page's doings.
 *
 *  The node comes with the action rather than being read off `selected`: the
 *  menu selects the row as it opens, but a switch on stale state is a bug
 *  waiting for the day that stops being true. */
function onAction(action: NodeAction, node: FileNode) {
    selected.value = node;
    if (action === "rename") return void renameNode(node);
    if (action === "delete") return void deleteNode(node);
    if (action === "primary") return void makePrimary(node);
    // "newFolder" never arrives: the tree starts that itself, in the row —
    // see `FileTreeContext.act`. The toolbar button above still comes here.
    if (action === "upload") return pick();
    if (action === "download") return download(node);
}

/**
 * Hand a file, or a whole folder, to the browser.
 *
 * A hidden link and a click rather than `window.open`: a popup blocker stops
 * the second one and nothing tells anybody why, and this way the cookie goes
 * along like it does on every other request.
 *
 * The zip is built on the server, and deliberately so — the alternative is
 * fetching every file into the tab and zipping there, which means holding a
 * whole project in memory to hand it straight back to the disk.
 */
function download(node: FileNode) {
    if (!store.current) return;
    const url = node.is_folder
        ? `/api/projects/${store.current.id}/archive?folder=${node.id}`
        : `/api/content/${node.id}?download=1`;
    const link = document.createElement("a");
    link.href = apiUrl(url);
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
}

async function makePrimary(node: FileNode) {
    if (!store.current || node.is_folder) return;
    busy.value = true;
    await store.setPrimary(store.current.id, node.id);
    busy.value = false;
}

async function send(files: File[], folder: FileNode | null) {
    if (!store.current || !files.length) return;
    busy.value = true;
    note.value = undefined;
    const results = await store.uploadMany(store.current.id, files, folder?.path ?? "");
    busy.value = false;
    const failed = results.filter((r) => !r.ok);
    note.value = failed.length
        ? t("projects.upload.failed", { n: failed.length, error: failed[0].error ?? "" })
        : t("projects.upload.done", { n: results.length });
}

function pick() {
    fileInput.value?.click();
}

/** Files dropped onto a project in the list — into the project itself, at its
 *  root. A row in the list IS the project; where inside it a file goes is a
 *  question the tree asks, and the tree is not open on this project yet.
 *
 *  It is opened afterwards, because that is where the answer is: the tree with
 *  the new files in it, and the note above it saying how many arrived. */
async function sendTo(project: ProjectSummary, files: File[]) {
    if (!files.length || !mayWrite(project)) return;
    busy.value = true;
    const results = await store.uploadMany(project.id, files, "");
    busy.value = false;
    if (project.id !== store.current?.id) await openProject(project.id);
    const beaten = results.filter((r) => !r.ok);
    note.value = beaten.length
        ? t("projects.upload.failed", { n: beaten.length, error: beaten[0].error ?? "" })
        : t("projects.upload.done", { n: results.length });
}

// --- dropping onto the list --------------------------------------------------
/** Files dropped on the list itself, waiting for the one question the gesture
 *  left open. Empty while nobody has dropped anything. */
const dropped = ref<File[]>([]);
const listEl = ref<HTMLElement | null>(null);
const {
    dropTarget, onListDragOver, onListDragLeave, onListDrop, onRowDragOver, onRowDrop,
} = useListDrop(dropped, listEl, canCreate, sendTo);

/** The drop is made: open what it made. The files are let go of by the
 *  dialog, which stays open when something failed — that is where the failure
 *  is written. */
async function onDroppedCreated(id: number) {
    await openProject(id);
}

async function onPicked(event: Event) {
    const input = event.target as HTMLInputElement;
    await send(Array.from(input.files ?? []), targetFolder.value);
    input.value = "";
}

</script>

<template>
    <!-- Three panels, three sheets. The list you pick from, the tree of the
         project you picked, and the file you opened are three things a person
         holds at once and resizes against each other — the same shape as the
         workbench, so they are the same surface: sheets on the desk, with the
         groove between them as the divider. As ONE sheet with rules drawn
         through it, the drag handles separated regions of a single page rather
         than panels lying beside one another. -->
    <div class="flex h-full min-h-0 w-full flex-col">
        <PageHeader
            :icon="FolderTree"
            :title="group ? group.name : t('projects.title')"
            :note="t('projects.count', { n: store.total })"
        >
            <Tabs v-if="staffs" v-model="pageTab">
                <TabsList class="inline-flex h-8 items-center gap-1 rounded-full bg-muted p-0.5">
                    <TabsTrigger value="projects" class="rounded-full px-3 py-1.5 text-xs">
                        {{ t("groups.tabs.projects") }}
                    </TabsTrigger>
                    <TabsTrigger value="members" class="rounded-full px-3 py-1.5 text-xs" data-group-members-tab>
                        {{ t("groups.tabs.members") }}
                    </TabsTrigger>
                    <TabsTrigger value="prompts" class="rounded-full px-3 py-1.5 text-xs" data-group-prompts-tab>
                        {{ t("groups.tabs.prompts") }}
                    </TabsTrigger>
                    <TabsTrigger value="settings" class="rounded-full px-3 py-1.5 text-xs" data-group-settings-tab>
                        {{ t("groups.tabs.settings") }}
                    </TabsTrigger>
                    <TabsTrigger value="usage" class="rounded-full px-3 py-1.5 text-xs" data-group-usage-tab>
                        {{ t("groups.tabs.usage") }}
                    </TabsTrigger>
                </TabsList>
            </Tabs>
            <template #actions>
                <TourHelpButton :tours="['projects']" />
                <!-- What the machine is doing to the holdings, on the page
                     that shows them. -->
                <AnalysisStatusBar v-if="machine" data-tour="projects.analysis" />
                <TooltipButton
                    variant="ghost"
                    size="icon-sm"
                    :tooltip="t('projects.refresh')"
                    @click="reload()"
                >
                    <RefreshCw class="size-4" />
                </TooltipButton>
            </template>
        </PageHeader>

        <p v-if="store.error" class="shrink-0 px-3 pb-1.5 text-sm text-destructive">
            {{ store.error }}
        </p>
        <NewProjectDialog v-model:open="dialogOpen" @created="onCreated" />
        <NewProjectFromFiles
            :files="dropped"
            @created="onDroppedCreated"
            @close="dropped = []"
        />

        <!-- The group's members, for its admins. -->
        <section v-if="pageTab === 'members' && group" class="sheet min-h-0 flex-1">
            <ScrollArea class="h-full">
                <div class="mx-auto grid max-w-3xl gap-4 p-4">
                    <GroupMembers :group-id="group.id" />
                </div>
            </ScrollArea>
        </section>

        <!-- What the group's research agent is told, for its admins. -->
        <section v-else-if="pageTab === 'prompts' && group" class="sheet min-h-0 flex-1">
            <ScrollArea class="h-full">
                <div class="mx-auto grid max-w-4xl gap-4 p-4">
                    <GroupPrompts :group-id="group.id" />
                    <SearchRings :group-id="group.id" />
                </div>
            </ScrollArea>
        </section>

        <!-- What the group is and what it allows, for its admins. -->
        <section v-else-if="pageTab === 'settings' && group" class="sheet min-h-0 flex-1">
            <ScrollArea class="h-full">
                <div class="mx-auto grid max-w-3xl gap-4 p-4">
                    <GroupSettings :group-id="group.id" />
                </div>
            </ScrollArea>
        </section>

        <!-- What the group uses, for its admins. -->
        <section v-else-if="pageTab === 'usage' && group" class="sheet min-h-0 flex-1">
            <ScrollArea class="h-full">
                <div class="mx-auto grid max-w-4xl gap-4 p-4">
                    <GroupUsage :group-id="group.id" />
                </div>
            </ScrollArea>
        </section>

        <ResizablePanelGroup v-else direction="horizontal" class="min-h-0 flex-1">
            <ResizablePanel
                id="projects"
                :order="0"
                data-tour="projects.list"
                :min-size="14"
                :max-size="listMax"
                class="sheet"
            >
                <!-- The whole column is the drop target for a NEW project, and
                     the rows in it for their own: dropping onto a list of
                     projects means one more of them, dropping onto one of them
                     means into it. Both are caught here rather than left to
                     the browser, which answers a file dropped on a page by
                     navigating away from it. -->
                <div
                    ref="listEl"
                    class="flex h-full flex-col"
                    :class="dropTarget === 'new' ? 'ring-1 ring-primary ring-inset' : ''"
                    @dragover="onListDragOver"
                    @dragleave="onListDragLeave"
                    @drop.prevent="onListDrop"
                >
                    <!-- The button is an icon beside the filter: it is one of
                         two ways to the same thing now (the other is dropping
                         files here), and a full-width button for it took a row
                         of the column that the list can use. -->
                    <div class="flex items-center gap-2 border-b p-2">
                        <SearchInput
                            v-model="query"
                            class="min-w-0 flex-1"
                            :placeholder="t('projects.filterPlaceholder')"
                        />
                        <TooltipButton
                            v-if="canCreate"
                            variant="outline"
                            size="icon"
                            class="shrink-0"
                            :tooltip="t('projects.new.button')"
                            @click="dialogOpen = true"
                        >
                            <Plus class="size-4" />
                        </TooltipButton>
                    </div>
                    <ScrollArea class="min-h-0 flex-1">
                        <p
                            v-if="!store.projects.length && !store.loading"
                            class="text-muted-foreground p-4 text-sm"
                        >
                            {{ t("projects.empty") }}
                        </p>
                        <p
                            v-else-if="!shown.length"
                            class="text-muted-foreground p-4 text-sm"
                        >
                            {{ t("projects.noMatches") }}
                        </p>
                        <ul v-for="section in sections" :key="section.key" class="p-1" :data-project-section="section.key">
                            <li
                                v-if="section.title"
                                class="px-2 pt-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground"
                            >
                                {{ section.title }}
                            </li>
                            <li v-for="p in section.rows" :key="p.id">
                                <button
                                    type="button"
                                    class="w-full rounded-md px-2 py-1.5 text-left text-sm"
                                    :class="[
                                        p.id === store.current?.id
                                            ? 'bg-accent text-accent-foreground'
                                            : 'hover:bg-muted/60',
                                        dropTarget === p.id ? 'ring-1 ring-primary ring-inset' : '',
                                    ]"
                                    @click="openProject(p.id)"
                                    @dragover="onRowDragOver($event, p)"
                                    @drop="onRowDrop($event, p)"
                                >
                                    <span class="flex min-w-0 items-center gap-1.5">
                                        <span class="block truncate">{{ p.name }}</span>
                                        <!-- A mirrored project is a different
                                             kind of thing and says so in the
                                             list: what may be done to its files
                                             is not what may be done to the
                                             others'. -->
                                        <Server
                                            v-if="p.source?.kind === 'mirror'"
                                            class="text-muted-foreground size-3 shrink-0"
                                            :aria-label="t('projects.source.mirror')"
                                        />
                                        <!-- Whether anything may be written
                                             here, for every project and not
                                             only for the mirrored ones: it is
                                             the same question about both, and
                                             a person choosing where to put a
                                             file should not have to know which
                                             kind they are looking at. -->
                                        <TooltipHint :text="access(p).hint">
                                            <component
                                                :is="access(p).writable ? LockOpen : Lock"
                                                class="text-muted-foreground size-3 shrink-0"
                                                role="img"
                                                :aria-label="access(p).label"
                                            />
                                        </TooltipHint>
                                        <TooltipHint v-if="p.shared" :text="t('projects.share.sharedHint')">
                                            <Share2
                                                class="text-muted-foreground size-3 shrink-0"
                                                role="img"
                                                :aria-label="t('projects.share.shared')"
                                            />
                                        </TooltipHint>
                                        <TooltipHint
                                            v-if="p.analysis_enabled === false"
                                            :text="t('projects.analysis.offHint')"
                                        >
                                            <Pause
                                                class="size-3 shrink-0 text-amber-600 dark:text-amber-400"
                                                role="img"
                                                :aria-label="t('projects.analysis.paused')"
                                            />
                                        </TooltipHint>
                                    </span>
                                    <span class="text-muted-foreground block truncate text-xs">
                                        <template v-if="section.key === 'shared' && p.group">{{ p.group.name }} · </template>{{
                                            t("projects.files",
                                              { n: p.file_count ?? 0 },
                                              p.file_count ?? 0) }}
                                    </span>
                                </button>
                            </li>
                        </ul>
                    </ScrollArea>
                </div>
            </ResizablePanel>

            <ResizableHandle
                v-if="store.current"
                with-handle
                class="w-1.5 bg-transparent data-[state=hover]:bg-transparent
                       data-[state=drag]:bg-transparent"
            />

            <ResizablePanel
                v-if="store.current"
                id="tree"
                data-tour="projects.tree"
                :order="1"
                :min-size="18"
                class="sheet"
            >
                <div class="flex h-full flex-col">
                    <!-- `min-h-13`: the height the row has with its buttons, so
                         it does not shrink for a reader who gets none. -->
                    <div class="flex min-h-13 items-center gap-2 border-b px-3 py-2">
                        <h2 class="truncate text-sm font-medium">{{ store.current.name }}</h2>
                        <!-- Beside the name, where the buttons that need the
                             permission are: the tooltip names the gestures
                             this project allows, which is also why two entries
                             of the tree's menu are missing when it does not. -->
                        <TooltipHint :text="access(store.current).hint">
                            <component
                                :is="access(store.current).writable ? LockOpen : Lock"
                                class="text-muted-foreground size-4 shrink-0"
                                role="img"
                                :aria-label="access(store.current).label"
                            />
                        </TooltipHint>
                        <Loader2 v-if="busy" class="size-4 animate-spin" />
                        <div class="flex-1" />
                        <!-- Which group holds it; for its admins also the way
                             to another group they administer. -->
                        <ProjectGroupButton
                            :project="store.current"
                            :groups="store.creatableGroups"
                            :can-move="canManage"
                            @move="moveToGroup"
                        />
                        <!-- What these files are analysed for: a button that
                             names the level and opens the picker, not a row
                             that is always there. The unpublished count and
                             "what runs" live inside it. -->
                        <AspectScopeButton
                            :levels="store.aspectLevels"
                            :catalog="store.aspectCatalog"
                            :own="store.current.aspects"
                            variant="project"
                            :runs-at="runsAt"
                            :unpublished="store.unpublished"
                            :source-scoped="store.sourceScoped"
                            :analysis-enabled="store.current.analysis_enabled"
                            :check="checkProject"
                            :readonly="!canManage"
                            :can-edit-levels="machine"
                            @edit-levels="levelsOpen = true"
                            @update="setProjectAspects"
                            @update:analysis="setProjectAnalysis"
                        />
                        <!-- Who else may read or change it, beyond its group.
                             The project's admins only. -->
                        <TooltipButton
                            v-if="canManage"
                            variant="ghost"
                            size="icon"
                            data-share-button
                            :tooltip="t('projects.share.button')"
                            @click="shareOpen = true"
                        >
                            <Share2 class="size-4" />
                        </TooltipButton>
                        <TooltipButton
                            v-if="canWrite"
                            variant="ghost"
                            size="icon"
                            :tooltip="t('projects.folder.add')"
                            @click="createFolder"
                        >
                            <FolderPlus class="size-4" />
                        </TooltipButton>
                        <TooltipButton
                            v-if="canWrite"
                            variant="ghost"
                            size="icon"
                            :tooltip="t('projects.upload.button')"
                            @click="pick"
                        >
                            <Upload class="size-4" />
                        </TooltipButton>
                        <!-- Every reader's: the zip holds the files they
                             may open one by one anyway. -->
                        <TooltipButton
                            variant="ghost"
                            size="icon"
                            :tooltip="t('projects.downloadZip')"
                            :disabled="!store.tree.length"
                            @click="downloadProject"
                        >
                            <Download class="size-4" />
                        </TooltipButton>
                        <TooltipButton
                            v-if="canManage"
                            variant="ghost"
                            size="icon"
                            :tooltip="t('projects.delete')"
                            @click="deleteProject"
                        >
                            <Trash2 class="size-4" />
                        </TooltipButton>
                        <input
                            ref="fileInput"
                            type="file"
                            multiple
                            class="hidden"
                            @change="onPicked"
                        />
                    </div>

                    <!-- Where these files are, said once and at the top: it is
                         the reason the menu below refuses two of its entries,
                         and a person who does not know it reads the refusal as
                         a fault. Whether the holder answers right now is part
                         of it — not reachable is not gone, but it IS why a
                         viewer beside this finds nothing. -->
                    <p
                        v-if="store.current.source?.kind === 'mirror'"
                        class="text-muted-foreground flex items-center gap-1.5 border-b px-3 py-1.5 text-xs"
                    >
                        <Server class="size-3.5 shrink-0" />
                        <span class="truncate">
                            {{ t("projects.source.boundTo", {
                                plugin: store.current.source.plugin ?? "",
                                instance: store.current.source.instance ?? "",
                                path: store.current.source.path || "/",
                            }) }}
                        </span>
                        <Badge
                            v-if="!store.current.source.connected"
                            variant="outline"
                            class="text-muted-foreground shrink-0"
                        >
                            {{ t("projects.source.offline") }}
                        </Badge>
                        <!-- The machine is here and no longer offers this
                             directory: renamed, moved, or taken out of its
                             configuration. Said differently from "offline",
                             because the answer to it is different — what is in
                             the corpus stays readable, and nothing more will
                             arrive. -->
                        <TooltipHint
                            v-else-if="store.current.source.offered === false"
                            :text="t('projects.source.notOfferedHint')"
                        >
                            <Badge variant="outline" class="text-muted-foreground shrink-0">
                                {{ t("projects.source.notOffered") }}
                            </Badge>
                        </TooltipHint>
                    </p>

                    <p v-if="note" class="text-muted-foreground border-b px-3 py-1.5 text-xs">
                        {{ note }}
                    </p>

                    <!-- Scrolls itself: only the rows in view are drawn, and
                         which those are is measured on its own viewport. -->
                    <ProjectFileTree
                        ref="treeRef"
                        class="min-h-0 flex-1"
                        :nodes="store.tree"
                        :selected-id="selected?.id ?? null"
                        v-model:marked="marked"
                        :primary-id="store.current.primary_file_id"
                        :writable="canWrite"
                        :manages="canManage"
                        @select="selected = $event"
                        @action="onAction"
                        @move="onMove"
                        @rename="applyRename"
                        @create="onCreateFolder"
                        @drop-files="send"
                        @load="store.loadFolder"
                    />
                </div>
            </ResizablePanel>

            <ResizableHandle
                v-if="fileColumn"
                with-handle
                class="w-1.5 bg-transparent data-[state=hover]:bg-transparent
                       data-[state=drag]:bg-transparent"
            />

            <!-- The selected file: what a plugin makes of it, and what the
                 analysis made of it. The viewer is the seam stage 6 moved the
                 PDF reader behind — the host knows a content type and nothing
                 else about it. The figures beside it are the host's own: they
                 belong to the graphics step, not to whoever renders the bytes. -->
            <ResizablePanel
                v-if="fileColumn"
                id="file"
                data-tour="projects.file"
                :order="2"
                :default-size="FILE_WIDTH"
                :min-size="15"
                class="sheet"
            >
                <!-- Several files are picked out: what this column can say
                     about them is what they have in common, which is how many
                     they are and what may be done to all of them. A viewer
                     showing the last one clicked would be a lie about a
                     selection. -->
                <div
                    v-if="several"
                    class="flex h-full flex-col items-center justify-center gap-3 p-6 text-center"
                >
                    <p class="text-sm font-medium">
                        {{ t("projects.detail.several", { n: markedNodes.length }) }}
                    </p>
                    <p class="text-muted-foreground max-w-sm text-xs">
                        {{ t("projects.detail.severalHint") }}
                    </p>
                    <div class="flex items-center gap-2">
                        <Button
                            variant="outline"
                            size="sm"
                            :disabled="!markedNodes.some((n) => n.can_delete)"
                            @click="deleteNode(markedNodes[0])"
                        >
                            <Trash2 class="mr-1 size-3.5" />
                            {{ t("projects.file.deleteMany", {
                                n: markedNodes.filter((n) => n.can_delete).length,
                            }) }}
                        </Button>
                        <Button variant="ghost" size="sm" @click="marked = selected ? [selected.id] : []">
                            {{ t("projects.detail.clearSelection") }}
                        </Button>
                    </div>
                </div>
                <div
                    v-else-if="!selected || selected.is_folder"
                    class="flex h-full flex-col"
                >
                    <!-- A folder hands its scope DOWN: "everything under
                         Anlagen/ for its figures too" is one gesture here and
                         two hundred on the files. -->
                    <div
                        v-if="selected?.is_folder"
                        class="flex items-center justify-end border-b px-2 py-1"
                    >
                        <AspectScopeButton
                            :levels="store.aspectLevels"
                            :catalog="store.aspectCatalog"
                            :own="selected.aspects"
                            :inherited="inheritedNames(selected.aspects, selected.aspects_resolved)"
                            variant="folder"
                            :runs-at="runsAt"
                            :project-paused="store.current?.analysis_enabled === false"
                            :check="checkNode(selected)"
                            :readonly="!canManage"
                            :can-edit-levels="machine"
                            @edit-levels="levelsOpen = true"
                            @update="setNodeAspects(selected, $event)"
                        />
                    </div>
                    <div class="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
                        <p class="text-muted-foreground text-sm">
                            {{ t("projects.detail.folder") }}
                        </p>
                        <Button variant="ghost" size="sm" @click="closeFile">
                            {{ t("projects.detail.close") }}
                        </Button>
                    </div>
                </div>
                <div v-else class="flex h-full min-h-0 flex-col">
                    <div class="flex min-w-0 items-center gap-2 border-b px-3 py-2">
                        <FileTypeIcon
                            :content-type="selected.content_type"
                            :name="selected.name"
                            class="text-muted-foreground size-4 shrink-0"
                        />
                        <div class="min-w-0 flex-1">
                            <p class="flex items-center gap-1.5 truncate text-sm font-medium">
                                {{ selected.name }}
                                <Star
                                    v-if="selected.id === store.current?.primary_file_id"
                                    class="size-3.5 shrink-0 fill-current text-amber-500"
                                    :aria-label="t('projects.primary')"
                                />
                            </p>
                            <p class="text-muted-foreground truncate text-xs">
                                {{ selected.path }}
                            </p>
                        </div>
                        <AspectScopeButton
                            :levels="store.aspectLevels"
                            :catalog="store.aspectCatalog"
                            :own="selected.aspects"
                            :inherited="inheritedNames(selected.aspects, selected.aspects_resolved)"
                            :source-base="selected.source_aspects ?? null"
                            variant="file"
                            :runs-at="runsAt"
                            :project-paused="store.current?.analysis_enabled === false"
                            :check="checkNode(selected)"
                            :readonly="!canManage"
                            :can-edit-levels="machine"
                            @edit-levels="levelsOpen = true"
                            @update="setNodeAspects(selected, $event)"
                        />
                        <TooltipButton
                            variant="ghost"
                            size="icon-sm"
                            :tooltip="t('projects.file.download')"
                            @click="download(selected)"
                        >
                            <Download class="size-3.5" />
                        </TooltipButton>
                        <TooltipButton
                            v-if="canManage"
                            variant="ghost"
                            size="icon-sm"
                            :tooltip="t('projects.primary')"
                            :disabled="selected.id === store.current?.primary_file_id"
                            @click="makePrimary(selected)"
                        >
                            <Star class="size-3.5" />
                        </TooltipButton>
                        <TooltipButton
                            variant="ghost"
                            size="icon-sm"
                            :tooltip="selected.can_rename
                                ? t('projects.file.rename')
                                : canWrite ? t('projects.file.heldElsewhere')
                                : t('projects.permissions.readOnlyHint')"
                            :disabled="!selected.can_rename"
                            @click="renameNode(selected)"
                        >
                            <Pencil class="size-3.5" />
                        </TooltipButton>
                        <TooltipButton
                            variant="ghost"
                            size="icon-sm"
                            :tooltip="selected.can_delete
                                ? t('projects.file.delete')
                                : canWrite ? t('projects.file.heldElsewhere')
                                : t('projects.permissions.readOnlyHint')"
                            :disabled="!selected.can_delete"
                            @click="deleteNode(selected)"
                        >
                            <Trash2 class="size-3.5" />
                        </TooltipButton>
                        <!-- Apart from the rest by a line: everything left of
                             it does something to the FILE, this only puts the
                             column away. -->
                        <div class="flex shrink-0 items-center border-l border-border pl-1">
                            <TooltipButton
                                variant="ghost"
                                size="icon-sm"
                                :tooltip="t('projects.detail.close')"
                                @click="closeFile"
                            >
                                <X class="size-3.5" />
                            </TooltipButton>
                        </div>
                    </div>

                    <div class="flex items-center gap-1 border-b px-2 py-1">
                        <!-- "Datei", not the name of whoever draws it. It read
                             "PDF-Leser" — a tab named after the plugin, beside
                             a tab named after what it shows, so the pair asked
                             the reader to compare a piece of the installation
                             with a piece of the corpus. Which plugin renders
                             the sheet is not a question anyone standing here
                             is asking. -->
                        <button
                            type="button"
                            class="flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium transition-colors"
                            :class="tab === 'viewer' ? 'bg-accent text-foreground' : 'text-muted-foreground hover:text-foreground'"
                            @click="tab = 'viewer'"
                        >
                            <Eye class="size-3.5" />
                            {{ t("documents.preview.tabFile") }}
                        </button>
                        <!-- Always offered for a file, because "not divided
                             yet" is an answer somebody looking for the pieces
                             of a report wants — and it is the ORDINARY state
                             of a file the import has just registered. The tab
                             it replaced appeared only when the built-in
                             detection had cut a crop, so a picture opened
                             beside "Abbildungen & Tabellen" and clicked
                             through to nothing. -->
                        <button
                            v-if="selected && !selected.is_folder && machine"
                            type="button"
                            class="flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium transition-colors"
                            :class="tab === 'items' ? 'bg-accent text-foreground' : 'text-muted-foreground hover:text-foreground'"
                            @click="tab = 'items'"
                        >
                            <Shapes class="size-3.5" />
                            {{ t("documents.preview.tabItems") }}
                        </button>
                    </div>
                    <!-- Keep the viewer mounted (v-show): a viewer that
                         reloads its document on every tab switch is one the
                         host made reload. WHICH viewer is not this page's
                         decision — see {@link FileView}, which the rail asks
                         the same question. -->
                    <div v-show="tab === 'viewer'" class="flex min-h-0 flex-1 flex-col">
                        <FileView :file="selected" />
                    </div>
                    <!-- The whole division, not one type of one item of one
                         branch: parts, whatever hangs under them, the text
                         each carries and the vectors over it. -->
                    <FileItemsView
                        v-if="tab === 'items' && selected && !selected.is_folder"
                        :key="selected.id"
                        :file-id="selected.id"
                        :reveal="revealed"
                        class="min-h-0 flex-1"
                    />

                    <!-- What the stages have done to this file, and the way to
                         make them do it again. -->
                    <!-- What the primary pipeline has done to this file, one
                         chip per STEP of it. Three fixed ones stood here —
                         text, OCR, metadata — and each was a named table read a
                         named way: a pipeline that did anything else said
                         nothing about it, and a step from a plugin could not
                         appear. -->
                    <!-- On `steps`, not on the chips: a file nothing has
                         touched yet shows no chip and still needs the button
                         that makes something touch it. -->
                    <div
                        v-if="steps.length"
                        class="flex flex-wrap items-center gap-1 border-t px-3 py-1.5"
                    >
                        <!-- One chip per step that DID something, and what it
                             did. A step this file never reaches is not a state
                             of the file, and a chip for it only ever read
                             `0/0`. -->
                        <TooltipHint
                            v-for="step in stepsDone"
                            :key="step.node_id"
                            :text="t('documents.chip.stepDid', {
                                kind: step.kind, done: step.done })"
                        >
                            <Badge
                                :variant="step.done >= step.total
                                    ? 'secondary' : 'outline'"
                            >
                                {{ step.label }}
                            </Badge>
                        </TooltipHint>
                        <div class="flex-1" />
                        <!-- Compute one thing about this report now, whether
                             or not it is analysed for it — a DEMAND, next to
                             the button that recomputes what it is analysed for.
                             Two different gestures and they belong beside each
                             other: one asks again, the other asks for something
                             that was never asked for. -->
                        <TooltipButton
                            variant="ghost"
                            size="icon-sm"
                            :tooltip="t('projects.demand.tooltip')"
                            @click="demandOpen = true"
                        >
                            <Zap class="size-3.5" />
                        </TooltipButton>
                        <TooltipButton
                            variant="ghost"
                            size="icon-sm"
                            :tooltip="t('documents.reindex')"
                            :disabled="reindexing"
                            @click="reanalyse(selected!)"
                        >
                            <Loader2 v-if="reindexing" class="size-3.5 animate-spin" />
                            <RefreshCw v-else class="size-3.5" />
                        </TooltipButton>
                    </div>
                </div>
            </ResizablePanel>
        </ResizablePanelGroup>

        <DemandDialog
            v-model:open="demandOpen"
            :file-id="selected && !selected.is_folder ? selected.id : null"
            :file-name="selected?.name"
            @served="onDemandServed"
        />
        <ShareDialog v-model:open="shareOpen" :project="store.current" />
        <AspectLevelsDialog
            v-model:open="levelsOpen"
            :pipeline-id="machine ? store.aspectPipelineId : null"
            @saved="levelsSaved"
        />
    </div>
</template>
