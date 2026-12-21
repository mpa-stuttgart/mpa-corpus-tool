import type { AspectLevel } from "@/components/projects/aspectLevels";
import { defineStore } from "pinia";
import { computed, ref, shallowRef, type Ref } from "vue";

/**
 * Projects store: the corpus as projects, each a multi-level tree of files.
 *
 * Reading (`GET /api/projects`, `GET /api/projects/{id}`) answers with the
 * projects the asker sees (2026-10-14: through their groups and the shares
 * made to them), each with what the asker may do to it (`permissions`). The
 * page draws only the controls that permission allows; the server refuses the
 * rest anyway, so a failed write still surfaces as an error.
 *
 * The tree is read a LEVEL at a time (2026-11-02, as the holdings list since
 * 2026-10-30): the root when the project opens, a folder when it is opened
 * (`GET /api/projects/{id}/children`). The whole tree with every file's
 * resolved aspects was the wait before a mirrored directory of thousands of
 * files drew its first row. The levels read so far are kept by folder and
 * assembled into the nested shape the tree draws; a folder nobody has opened
 * has no `children` yet, only its `child_count`. A write re-reads every level
 * that was read — what is on screen stays open, with the server's answer in
 * it.
 */

export interface ProjectSummary {
    id: number;
    name: string;
    description: string | null;
    primary_file_id: number | null;
    created_at: string;
    updated_at: string;
    file_count?: number;
    source: ProjectOrigin;
    /** The BASE set of aspects every file in this project is analysed for
     *  (`mpa_corpus.aspects`). `null` is not `[]`: null means nobody has
     *  chosen, which is how every project made before aspects existed reads,
     *  and the surface has to tell them apart to know whether to ask. `[]`
     *  means chosen, and chosen to be nothing. */
    aspects: string[] | null;
    /** Whether the regular pipeline runs pick this project up at all. Off
     *  removes nothing, and a demand for one thing in it still runs. */
    analysis_enabled: boolean;
    /** The access group that holds it (2026-10-14). */
    group?: { id: number; name: string } | null;
    /** What the asker may do to it. Optional only so an answer without it
     *  draws as before; the server decides either way. */
    permissions?: ProjectPermissions;
    /** Whether it is shared beyond its group. */
    shared?: boolean;
}

/** What the asker may do to one project.
 *
 *  `read` sees it; `write` changes its files (upload, folders, rename, move,
 *  delete); `manage` changes the project itself — its name, its analysis
 *  scope, its group, who it is shared with — and is what a group's admin has
 *  on the group's projects. */
export interface ProjectPermissions {
    level: "read" | "write" | "manage" | null;
    write: boolean;
    manage: boolean;
}

/** A group a new project may be created in, or an existing one moved to. */
export interface CreatableGroup {
    id: number;
    name: string;
}

/** One share of a project beyond its group: to one account or to a group. */
export interface ProjectShare {
    id: number;
    role: "read" | "write";
    user: { id: string; username: string } | null;
    group: { id: number; name: string } | null;
    granted_by: string | null;
    granted_at: string;
}

/** Whether the asker may change this project's FILES. A project answered
 *  without permissions (an older server) is treated as before: the server
 *  refuses what it refuses. */
export function mayWrite(project: Pick<ProjectSummary, "permissions"> | null | undefined): boolean {
    if (!project) return false;
    return project.permissions ? project.permissions.write : true;
}

/** Whether the asker may change the PROJECT: its name, scope, group, shares. */
export function mayManage(project: Pick<ProjectSummary, "permissions"> | null | undefined): boolean {
    if (!project) return false;
    return project.permissions ? project.permissions.manage : true;
}

/**
 * The tree as the asker may treat it.
 *
 * A node says what its HOLDER allows (`can_rename`, `can_delete`); whether the
 * person looking may do it is the project's permission. Folded together here,
 * once, so every control that reads the two flags — the menu, F2, Delete, the
 * drag, the buttons beside the viewer — refuses a reader's gesture without
 * each having to know about permissions.
 */
export function permitted(nodes: FileNode[], write: boolean): FileNode[] {
    if (write) return nodes;
    return nodes.map((node) => ({
        ...node,
        can_rename: false,
        can_delete: false,
        children: node.children ? permitted(node.children, false) : node.children,
    }));
}

/** The group a new project goes to unless somebody picks another: the first
 *  the asker may create in — the server offers only the group they read in. */
export function preferredGroup(groups: CreatableGroup[]): CreatableGroup | null {
    return groups[0] ?? null;
}

/** Where a project's files come from, as the server answers it.
 *
 *  `builtin` names no plugin because there is none: the bytes are in this
 *  platform's own store, and the upload path goes from the request to the disk
 *  with nothing in between. A `mirror` names the plugin that holds the files
 *  and the instance of it — one plugin is a KIND of holder, an instance is a
 *  machine — and whether that machine is reachable right now, which is a
 *  reason a viewer finds nothing and not a reason to think a file is gone. */
export interface ProjectOrigin {
    kind: "builtin" | "mirror";
    plugin: string | null;
    instance: string | null;
    path: string | null;
    connected: boolean;
    /** Whether the holder still offers this directory. Three values, and the
     *  middle one is the point: `null` means the machine is away and nobody can
     *  say, `false` that it is here and no longer offers it — renamed, moved,
     *  or taken out of its configuration. What is already in the corpus stays
     *  readable either way; this platform keeps what it needs and is not a
     *  second copy of that share. */
    offered: boolean | null;
    /** What this platform may do to that directory, as the holder listed it:
     *  `upload`, `delete`, `rename`, in any combination and usually none.
     *  The tree's own `can_rename`/`can_delete` follow from it — this is what
     *  a person is TOLD, those are what a control is drawn from. */
    permissions: string[];
}

/** One node of a project's tree. A folder is a node like any other — it simply
 *  holds no bytes, which is what `is_folder` reports. */
export interface FileNode {
    id: number;
    parent_id: number | null;
    name: string;
    path: string;
    content_type: string;
    is_folder: boolean;
    storage_plugin: string | null;
    content_version: number;
    state: string;
    size: number | null;
    /** How many parts the file was divided into, and WHAT KIND — the pair is
     *  what makes the number renderable. It was one field called `pages` until
     *  2026-08-25, so a spreadsheet with forty indexed sheets read as forty
     *  pages. The tree shows the bare count, which is honest for any kind of
     *  file; a surface that wants the WORD beside it takes it from the content
     *  type (`content.unit` server-side, `contentTypeUnit` in the editor). */
    parts: number | null;
    part_type: string | null;
    /** The name the file arrived under, which is not `name` — a rename changes
     *  the leaf in the tree and leaves this alone (the report number is parsed
     *  from it). What a citation names and what a download is called; nothing
     *  is addressed by it, which is what `id` is for. */
    filename: string | null;
    /** Whether the host may rename this node, and whether it may delete it.
     *
     *  Answered by the server, never worked out here: what a client could look
     *  at is `storage_plugin`, and reading a capability off the spelling of a
     *  provider id is exactly the guess the plugin contract exists to avoid.
     *  Two flags because they are two questions — a holder that offers a
     *  delete and no rename is one that exists. */
    can_rename: boolean;
    can_delete: boolean;
    /** What this row ADDS to the project's base — editable here, `null` when it
     *  adds nothing. A folder's addition reaches everything under it. */
    aspects: string[] | null;
    /** What this row ends up analysed for: the base, plus every folder above
     *  it, plus its own. NOT editable — it is the conclusion, and drawing only
     *  this would make an inherited aspect look like something a person could
     *  clear on this file, where clearing it would appear to do nothing. */
    aspects_resolved: string[];
    /** The scope the file's SOURCE set (a rule of a directory agent), `null`
     *  where none did. Where it is set it stands in for the project's base,
     *  and `aspects` REPLACES it rather than adding to it — so there `[]`
     *  ("analysed for nothing") and `null` ("follow the source") are two
     *  different answers. */
    source_aspects?: string[] | null;
    /** Absent while the folder's level has not been read; `[]` once read and
     *  empty. */
    children?: FileNode[];
    /** How many entries a folder holds, known before they are read. */
    child_count?: number;
}

/** What changing an annotation would stop (`POST …/aspects/preview`), counted
 *  in documents and only where the analysis actually shrinks — dropping the
 *  name `minimal` for `standard` stops nothing and is not in here. */
export interface AspectRemoval {
    documents: number;
    aspects: { aspect: string; documents: number }[];
    /** Per step (and, for the vector half of a publish, per channel). */
    steps: { node_id: string; channel: string; kind: string; documents: number }[];
}

/** One kind of project that can be created right now, as the server offers it
 *  (`GET /api/project-sources`). `builtin` is this deployment's own storage;
 *  a `connector` is a plugin whose agents have dialled in, each of them a
 *  machine with directories to bind to. */
export interface ProjectSourceOption {
    id: string;
    kind: "builtin" | "connector";
    name: string;
    hint: string;
    uploads: boolean;
    instances: {
        plugin_id: string;
        instance_id: string;
        name: string;
        uploads: boolean;
        roots: DirectoryOffer[];
    }[];
}

/** One directory an agent offers, with everything a person needs to decide
 *  about it. None of it is guessed here: the path, the name and the
 *  permissions come from the machine that holds the files, and the last two
 *  fields from this corpus — whether that directory is already a project, and
 *  whether it was one until somebody deleted it. */
export interface DirectoryOffer {
    path: string;
    label: string;
    /** `project` is one directory, `container` a shelf whose members are each
     *  offered by themselves — so what arrives here is always a project, and
     *  this only says where it came from. */
    mode?: "project" | "container";
    /** `auto` means the corpus binds a project to it by itself. */
    create?: "auto" | "manual";
    write?: string[];
    /** What a project made from this directory should be analysed for, as the
     *  share says it. Absent means the share has no opinion, which is not the
     *  same as an empty list — so it is `undefined` here and not `[]`. */
    aspects?: string[];
    /** Whether a project made from it starts with regular analysis on. Absent
     *  is on. A default for the dialog, like `aspects`. */
    analysis_enabled?: boolean;
    bound_project_id?: number | null;
    declined?: boolean;
}

/** Where a new project's files come from, when they do not live here. */
export interface NewProjectSource {
    plugin: string;
    instance: string;
    path: string;
}

export interface UploadResult {
    name: string;
    ok: boolean;
    error?: string;
}

async function readDetail(res: Response): Promise<string> {
    try {
        const data = await res.json();
        return typeof data?.detail === "string" ? data.detail : String(res.status);
    } catch {
        return String(res.status);
    }
}


/** The nested tree out of the levels read so far: a folder whose level is in
 *  `levels` carries it as `children`, any other stays as it came. */
export function assemble(levels: ReadonlyMap<number | null, FileNode[]>,
                         parentId: number | null = null): FileNode[] {
    return (levels.get(parentId) ?? []).map((node) =>
        node.is_folder && levels.has(node.id)
            ? { ...node, children: assemble(levels, node.id) }
            : node);
}

/** Walk the nested tree depth-first — for lookups the flat shape would give
 *  for free and that the nested one has to earn once, here. */
export function walk(nodes: FileNode[]): FileNode[] {
    const out: FileNode[] = [];
    for (const node of nodes) {
        out.push(node);
        if (node.children?.length) out.push(...walk(node.children));
    }
    return out;
}

/**
 * The open project's tree, read a level at a time: the levels read so far,
 * the reads under way, and the nested shape the tree draws from them.
 */
function useOpenProjectTree(current: Ref<ProjectSummary | null>,
                            error: Ref<string | undefined>) {
    /** The levels of the open project read so far, by folder (`null` = the
     *  root). Shallow: a level is only ever REPLACED, and a deep proxy over a
     *  folder of thousands of nodes is paid for on every read of every field. */
    const levels = shallowRef(new Map<number | null, FileNode[]>());
    const tree = computed(() => assemble(levels.value));
    /** The latest read of each level, kept or under way. An answer that is no
     *  longer the latest for its level lands nowhere — a refresh that overtook
     *  it has the newer one. */
    const reads = new Map<number | null, Promise<void>>();
    /** Bumped whenever the open project changes: an answer about the one
     *  before lands nowhere either. */
    let epoch = 0;

    function dropTree(): void {
        epoch += 1;
        reads.clear();
        levels.value = new Map();
    }

    /** Every node read so far, depth-first. */
    const flat = computed(() => walk(tree.value));

    /** Read one level of the open project and put it in place. A folder that
     *  is gone (404, deleted or moved out under a refresh) takes its level
     *  with it and is no error. */
    function readLevel(parentId: number | null): Promise<void> {
        const project = current.value;
        if (!project) return Promise.resolve();
        const at = epoch;
        // Declared before it is made: the read compares itself with the
        // latest one once its answer is in.
        let read: Promise<void> | undefined = undefined;
        read = (async () => {
            const query = parentId === null ? "" : `?parent_id=${parentId}`;
            let nodes: FileNode[] | null = null;
            let failure: string | undefined;
            try {
                const res = await fetch(`/api/projects/${project.id}/children${query}`,
                                        { credentials: "include" });
                if (res.ok) {
                    nodes = permitted((await res.json()).nodes ?? [], mayWrite(project));
                } else if (res.status !== 404) {
                    failure = await readDetail(res);
                }
            } catch (e) {
                failure = e instanceof Error ? e.message : String(e);
            }
            if (at !== epoch || reads.get(parentId) !== read) return;
            if (failure !== undefined) {
                // What was read before stays on screen. A level never read is
                // asked again when the folder is opened again — not at once,
                // or a failing folder would ask in a loop.
                error.value = failure;
                if (!levels.value.has(parentId)) reads.delete(parentId);
                return;
            }
            if (!nodes) {
                reads.delete(parentId);
                if (!levels.value.has(parentId)) return;
            }
            const next = new Map(levels.value);
            if (nodes) next.set(parentId, nodes);
            else next.delete(parentId);
            levels.value = next;
        })();
        reads.set(parentId, read);
        return read;
    }

    /** Read what a folder holds, once — what opening it in the tree asks. */
    function loadFolder(folderId: number): Promise<void> {
        return reads.get(folderId) ?? readLevel(folderId);
    }

    return { tree, flat, reads, dropTree, readLevel, loadFolder };
}

/** Who a project is shared with beyond its group, and the `shared` mark
 *  the listing and the open project carry. */
function useProjectShares(projects: Ref<ProjectSummary[]>,
                          current: Ref<ProjectSummary | null>,
                          error: Ref<string | undefined>) {
    /** Who the project is shared with beyond its group. `null` when the
     *  question could not be answered (the error says why). */
    async function shares(id: number): Promise<ProjectShare[] | null> {
        error.value = undefined;
        try {
            const res = await fetch(`/api/projects/${id}/shares`, { credentials: "include" });
            if (!res.ok) throw new Error(await readDetail(res));
            return ((await res.json()).shares ?? []) as ProjectShare[];
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
            return null;
        }
    }

    async function shareCall(url: string, method: string,
                             body?: unknown): Promise<ProjectShare[] | null> {
        error.value = undefined;
        try {
            const res = await fetch(url, {
                method,
                credentials: "include",
                headers: body === undefined ? undefined : { "Content-Type": "application/json" },
                body: body === undefined ? undefined : JSON.stringify(body),
            });
            if (!res.ok) throw new Error(await readDetail(res));
            return ((await res.json()).shares ?? []) as ProjectShare[];
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
            return null;
        }
    }

    /** Share with one account or one group. A second share to the same target
     *  changes its role. Answers with the whole list as it now stands. */
    async function share(id: number,
                         target: { user_id: string } | { group_id: number },
                         role: "read" | "write"): Promise<ProjectShare[] | null> {
        const list = await shareCall(`/api/projects/${id}/shares`, "POST", { ...target, role });
        if (list) syncShared(id, list.length > 0);
        return list;
    }

    async function unshare(id: number, shareId: number): Promise<ProjectShare[] | null> {
        const list = await shareCall(`/api/projects/${id}/shares/${shareId}`, "DELETE");
        if (list) syncShared(id, list.length > 0);
        return list;
    }

    /** The `shared` mark of the listing and of the open project, without a
     *  reload of either — the tree did not change. */
    function syncShared(id: number, shared: boolean): void {
        projects.value = projects.value.map((p) => (p.id === id ? { ...p, shared } : p));
        if (current.value?.id === id) current.value = { ...current.value, shared };
    }

    return { shares, share, unshare };
}

/** What changing an annotation would stop — asked BEFORE it is changed,
 *  so lowering a level on a project of thousands of files is confirmed and
 *  not discovered. `fileId` for what a folder or file adds, absent for the
 *  project's base; `names` null proposes "follow the source again" on a
 *  file whose source set its scope. `null` when the question could not be answered; the
 *  caller then applies without a warning rather than not at all. */
async function previewAspects(projectId: number, names: string[] | null,
                              fileId?: number): Promise<AspectRemoval | null> {
    try {
        const res = await fetch(`/api/projects/${projectId}/aspects/preview`, {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ aspects: names,
                                   ...(fileId === undefined ? {} : { file_id: fileId }) }),
        });
        if (!res.ok) return null;
        return await res.json() as AspectRemoval;
    } catch {
        return null;
    }
}

/** Upload one file into the tree. `folder` is the path of the folder it
 *  goes into (empty = the project root) — the server creates whatever of
 *  that path does not exist yet, so a dropped directory needs no ordering.
 *
 *  `webkitRelativePath` is what a directory drop fills in; when it is there
 *  it already carries the folders, and the file's own name would duplicate
 *  the last segment. */
async function upload(projectId: number, file: File, folder = ""): Promise<UploadResult> {
    const relative = (file as File & { webkitRelativePath?: string }).webkitRelativePath;
    const inner = relative && relative.includes("/") ? relative : file.name;
    const path = [folder, inner].filter(Boolean).join("/");
    try {
        const res = await fetch(
            `/api/projects/${projectId}/files/${path.split("/").map(encodeURIComponent).join("/")}`,
            {
                method: "PUT",
                credentials: "include",
                headers: { "Content-Type": file.type || "application/octet-stream" },
                body: file,
            },
        );
        if (!res.ok) return { name: file.name, ok: false, error: await readDetail(res) };
        return { name: file.name, ok: true };
    } catch (e) {
        return { name: file.name, ok: false, error: e instanceof Error ? e.message : String(e) };
    }
}

export const useProjectsStore = defineStore("projects", () => {
    const projects = ref<ProjectSummary[]>([]);
    const sources = ref<ProjectSourceOption[]>([]);
    const total = ref(0);
    /** Where the asker may create a project; empty = nowhere, and the page
     *  then offers no way to make one. */
    const creatableGroups = ref<CreatableGroup[]>([]);
    const current = ref<ProjectSummary | null>(null);
    /** Every aspect the active graph names — what there is to choose from.
     *  From the server, because an aspect exists because a STEP says it serves
     *  one, and a plugin's step is among them. */
    const aspectCatalog = ref<string[]>([]);
    /** The levels a person picks from, cheapest first, each with the names it
     *  stands for — `*` for everything. Only levels this graph can serve. */
    const aspectLevels = ref<AspectLevel[]>([]);
    /** The pipeline "what would run" is asked of. */
    const aspectPipelineId = ref<number | null>(null);
    /** How many files of the open project have no text in the corpus at all.
     *
     *  The one figure that makes a bad annotation visible. A file nobody asked
     *  for text about is in no progress bar and no backlog — the run says done,
     *  every counter is right, and the report is simply not there. Letting a
     *  person choose that is deliberate; letting it happen invisibly is not. */
    const unpublished = ref(0);
    /** Files of the open project whose scope their source set — which the
     *  project's scope does not reach. */
    const sourceScoped = ref(0);
    const loading = ref(false);
    const error = ref<string>();
    const { tree, flat, reads, dropTree, readLevel, loadFolder } =
        useOpenProjectTree(current, error);
    const sharing = useProjectShares(projects, current, error);

    /** Drop what was read in the group the page has left; the projects page
     *  loads the new group's on its next mount. */
    function forget(): void {
        projects.value = [];
        total.value = 0;
        creatableGroups.value = [];
        current.value = null;
        dropTree();
        unpublished.value = 0;
        sourceScoped.value = 0;
    }

    async function load(): Promise<void> {
        loading.value = true;
        error.value = undefined;
        try {
            const res = await fetch("/api/projects", { credentials: "include" });
            if (!res.ok) throw new Error(await readDetail(res));
            const data = await res.json();
            projects.value = data.projects ?? [];
            total.value = data.total ?? projects.value.length;
            creatableGroups.value = data.creatable_groups ?? [];
            // From the listing as well as from one project: the create dialog
            // stands on this page and has to offer the base before anything is
            // open. Both routes answer from the same derivation.
            aspectCatalog.value = data.aspect_catalog ?? [];
            aspectLevels.value = data.aspect_levels ?? [];
            aspectPipelineId.value = data.aspect_pipeline_id ?? null;
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
        } finally {
            loading.value = false;
        }
    }

    /** A project asked for that lies in another group the asker may read in
     *  (2026-10-15): the page goes there (`ProjectsView`), it does not show it
     *  here. */
    const elsewhere = ref<{ projectId: number; groupId: number; groupName: string } | null>(null);

    /** Read the way down to one file: every folder above it, so the file is in
     *  the tree and the tree can open to it. */
    async function reveal(fileId: number): Promise<void> {
        const project = current.value;
        if (!project) return;
        try {
            const res = await fetch(
                `/api/projects/${project.id}/ancestors?file_id=${fileId}`,
                { credentials: "include" });
            if (!res.ok) return;
            const ancestors = ((await res.json()).ancestors ?? []) as number[];
            await Promise.all(ancestors.map(loadFolder));
        } catch {
            // Not found is not shown: the file is simply not selected.
        }
    }

    /** The project itself, without its tree. */
    async function readProject(id: number): Promise<boolean> {
        try {
            const res = await fetch(`/api/projects/${id}?tree=0`, { credentials: "include" });
            if (res.status === 409) {
                const detail = (await res.json().catch(() => null))?.detail;
                if (detail?.reason === "other_group" && typeof detail.group_id === "number") {
                    elsewhere.value = {
                        projectId: id, groupId: detail.group_id, groupName: String(detail.group_name ?? ""),
                    };
                    return false;
                }
            }
            if (!res.ok) throw new Error(await readDetail(res));
            const data = await res.json();
            // Another project: its folders start closed and unread.
            if (current.value?.id !== data.project?.id) dropTree();
            current.value = data.project;
            aspectCatalog.value = data.aspect_catalog ?? [];
            aspectLevels.value = data.aspect_levels ?? [];
            aspectPipelineId.value = data.aspect_pipeline_id ?? null;
            unpublished.value = data.unpublished ?? 0;
            sourceScoped.value = data.source_scoped ?? 0;
            return true;
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
            current.value = null;
            dropTree();
            unpublished.value = 0;
            sourceScoped.value = 0;
            return false;
        }
    }

    /** Open a project: itself, then its root. Opened again, every level read
     *  so far is read again, so what was open stays open. */
    async function open(id: number): Promise<void> {
        loading.value = true;
        error.value = undefined;
        try {
            if (!(await readProject(id))) return;
            const read = new Set<number | null>([null, ...reads.keys()]);
            await Promise.all([...read].map(readLevel));
        } finally {
            loading.value = false;
        }
    }

    /** Re-read the open project — what every write calls, so the server's tree
     *  (paths repathed, primary cleared, project gone) is the one on screen. */
    async function refresh(): Promise<void> {
        if (current.value) await open(current.value.id);
    }

    async function write(url: string, method: string, body?: unknown): Promise<boolean> {
        error.value = undefined;
        try {
            const res = await fetch(url, {
                method,
                credentials: "include",
                headers: body === undefined ? undefined : { "Content-Type": "application/json" },
                body: body === undefined ? undefined : JSON.stringify(body),
            });
            if (!res.ok) throw new Error(await readDetail(res));
            return true;
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
            return false;
        }
    }

    async function loadSources(): Promise<void> {
        try {
            const res = await fetch("/api/project-sources", { credentials: "include" });
            if (!res.ok) throw new Error(String(res.status));
            sources.value = ((await res.json()).sources ?? []) as ProjectSourceOption[];
        } catch {
            // The built-in kind always exists, so a failed fetch leaves a
            // usable dialog rather than an empty one.
            sources.value = sources.value.length ? sources.value : [];
        }
    }

    /** POST one project and answer with its id. Split out of {@link create}
     *  because a drop makes many of them and a listing after each would be a
     *  listing of a list that is still growing. */
    async function postProject(name: string, description?: string,
                               source?: NewProjectSource,
                               aspects?: string[],
                               analysisEnabled = true,
                               groupId?: number | null): Promise<number | null> {
        // Absent means the group the asker reads in on the server; the one this
        // page would pick is sent, so the two never disagree.
        const group = groupId ?? preferredGroup(creatableGroups.value)?.id ?? null;
        error.value = undefined;
        try {
            const res = await fetch("/api/projects", {
                method: "POST",
                credentials: "include",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    name,
                    description: description || null,
                    source: source ?? null,
                    // Omitted rather than sent as `[]` when nobody answered:
                    // the API keeps "nobody chose" apart from "chosen to be
                    // nothing", and an empty array here would say the second.
                    ...(aspects === undefined ? {} : { aspects }),
                    analysis_enabled: analysisEnabled,
                    ...(group === null ? {} : { group_id: group }),
                }),
            });
            if (!res.ok) throw new Error(await readDetail(res));
            const created = (await res.json()) as ProjectSummary;
            return created.id;
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
            return null;
        }
    }

    async function create(name: string, description?: string,
                          source?: NewProjectSource,
                          aspects?: string[],
                          analysisEnabled = true,
                          groupId?: number | null): Promise<number | null> {
        const id = await postProject(name, description, source, aspects,
                                     analysisEnabled, groupId);
        if (id !== null) await load();
        return id;
    }

    async function rename(id: number, name: string): Promise<boolean> {
        const ok = await write(`/api/projects/${id}`, "PATCH", { name });
        if (ok) { await load(); await refresh(); }
        return ok;
    }

    async function describe(id: number, description: string | null): Promise<boolean> {
        const ok = await write(`/api/projects/${id}`, "PATCH", { description });
        if (ok) { await load(); await refresh(); }
        return ok;
    }

    /** What this project is analysed FOR — the base every file in it inherits.
     *
     *  The one gesture on this page that can put thousands of items into the
     *  backlog, which is why the answer says how many files it re-resolved and
     *  the caller shows it. An empty list clears the base back to "nobody
     *  chose". */
    async function setAspects(id: number, names: string[]): Promise<boolean> {
        const ok = await write(`/api/projects/${id}`, "PATCH", { aspects: names });
        if (ok) { await load(); await refresh(); }
        return ok;
    }

    /** Switch the regular runs off or on for a project. Nothing computed is
     *  removed; switched back on, the open work reappears by itself. */
    async function setAnalysisEnabled(id: number, enabled: boolean): Promise<boolean> {
        const ok = await write(`/api/projects/${id}`, "PATCH", { analysis_enabled: enabled });
        if (ok) { await load(); await refresh(); }
        return ok;
    }

    /** What ONE row adds, on top of what it inherits — or, on a file whose
     *  source set its scope, what replaces that scope (`null`: follow the
     *  source again). A folder's addition reaches every file under it, so this
     *  reloads the tree rather than patching the one node. */
    async function setFileAspects(fileId: number, names: string[] | null): Promise<boolean> {
        const ok = await write(`/api/files/${fileId}`, "PATCH", { aspects: names });
        if (ok) await refresh();
        return ok;
    }

    /** Name the file the project opens on. `null` clears it — which the API
     *  distinguishes from "field not sent", so this always sends the key. */
    async function setPrimary(id: number, fileId: number | null): Promise<boolean> {
        const ok = await write(`/api/projects/${id}`, "PATCH", { primary_file_id: fileId });
        if (ok) { await load(); await refresh(); }
        return ok;
    }

    /** Move a project to another group — one the asker administers. */
    async function moveToGroup(id: number, groupId: number): Promise<boolean> {
        const ok = await write(`/api/projects/${id}`, "PATCH", { group_id: groupId });
        if (ok) { await load(); await refresh(); }
        return ok;
    }

    async function remove(id: number): Promise<boolean> {
        const ok = await write(`/api/projects/${id}`, "DELETE");
        if (ok) {
            if (current.value?.id === id) {
                current.value = null;
                dropTree();
            }
            await load();
        }
        return ok;
    }

    async function addFolder(projectId: number, name: string,
                             parentId: number | null): Promise<boolean> {
        const ok = await write(`/api/projects/${projectId}/folders`, "POST",
                               { name, parent_id: parentId });
        if (ok) await refresh();
        return ok;
    }

    /** Move, rename, place among siblings, or all three.
     *
     *  Only the fields given are sent, and each of them is three-valued: an
     *  absent one is left alone, `parent_id: null` MOVES to the project root,
     *  and `before_id: null` places LAST among the siblings. A drag is one
     *  gesture and therefore one call — sending the move and the placement
     *  separately would draw the halfway state in between. */
    async function moveFile(fileId: number,
                            fields: {
                                name?: string;
                                parent_id?: number | null;
                                before_id?: number | null;
                            }): Promise<boolean> {
        const ok = await write(`/api/files/${fileId}`, "PATCH", fields);
        if (ok) { await refresh(); await load(); }
        return ok;
    }

    async function removeFile(fileId: number): Promise<boolean> {
        const ok = await write(`/api/files/${fileId}`, "DELETE");
        if (ok) { await refresh(); await load(); }
        return ok;
    }

    async function uploadMany(projectId: number, list: File[],
                              folder = ""): Promise<UploadResult[]> {
        const results: UploadResult[] = [];
        // Sequential on purpose: the server creates missing folders per upload,
        // and two parallel uploads into the same new folder would race for the
        // same (project, path) and one would lose to the UNIQUE.
        for (const file of list) results.push(await upload(projectId, file, folder));
        await refresh();
        await load();
        return results;
    }

    /**
     * A project made out of files somebody dropped: created, then filled, and
     * the list left alone.
     *
     * {@link create} reloads it, which is right for the one project a dialog
     * makes and wrong for a drop of two hundred files — two hundred listings of
     * a list that is still growing, each of them longer than the last. The
     * caller reloads once, when the whole drop is in.
     *
     * Always this deployment's own storage: what a source would create is a
     * binding to a directory on another machine, and the files a person dropped
     * are not on it.
     */
    async function createWithFiles(name: string, list: File[]):
            Promise<{ id: number; results: UploadResult[] } | null> {
        const id = await postProject(name);
        if (id === null) return null;
        const results: UploadResult[] = [];
        // Sequential for the same reason as `uploadMany`: the server creates
        // the folders a path names, and two at once race for the same row.
        for (const file of list) results.push(await upload(id, file));
        return { id, results };
    }

    return {
        projects, sources, total, creatableGroups, current, tree, aspectCatalog, aspectLevels,
        aspectPipelineId, unpublished, sourceScoped, elsewhere,
        flat, loading, error,
        load, loadSources, open, refresh, loadFolder, reveal, forget, create, createWithFiles, rename,
        describe, setAspects, setAnalysisEnabled, setFileAspects, previewAspects, setPrimary,
        remove, addFolder, moveToGroup, ...sharing,
        moveFile, removeFile, upload, uploadMany,
    };
});
