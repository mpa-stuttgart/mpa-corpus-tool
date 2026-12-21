<script setup lang="ts">
import { editorScope, scopeFromQuery, scopeQuery } from "../../lib/scope";
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { Panel, VueFlow, useVueFlow } from "@vue-flow/core";
import type { Connection, EdgeChange, EdgeUpdateEvent, NodeChange } from "@vue-flow/core";
import { Background } from "@vue-flow/background";
import { MiniMap } from "@vue-flow/minimap";
import {
    AlertTriangle, Coins, Tags, CopyPlus, Lock, Maximize, Minus, Play,
    Plus, Redo2, Save, Star, Undo2, Unlock, Wand2, Workflow,
} from "@lucide/vue";
import { Button, TooltipButton } from "../../ui/button";
import { Tooltip, TooltipContent, TooltipHint, TooltipTrigger } from "../../ui/tooltip";
import { Select, SelectContent, SelectItem, SelectTrigger } from "../../ui/select";
import { Tabs, TabsList, TabsTrigger } from "../../ui/tabs";
import ReviewBacklog from "../runs/ReviewBacklog.vue";
import PipelineDot from "../runs/PipelineDot.vue";
import { useRunsStatusStore } from "../../stores/runsStatus";
// TooltipButton lives in the button barrel, like everywhere else in the app.
import StepNode from "./StepNode.vue";
import RoutedEdge from "./RoutedEdge.vue";
import NodeInspector from "./NodeInspector.vue";
import { autoLayout } from "./autolayout";
import { portsOf as portsOfSpec } from "./ports";
import {
    usePipelineStore,
    type GraphWarning,
    type NodeProblem,
    type NodeTypeSpec,
    type PipelineEdge,
    type PipelineNode,
    type Waypoint,
} from "../../stores/pipelines";
import { useEditorHost } from "../../host";
import { connectable, contentTypeName } from "../../lib/contentTypes";
import { artefactPath, edgeKey, fallbackTextNodes } from "../../lib/runs";
import { provideStepTitles, useNodeLabel } from "../../lib/useNodeLabel";
import { useDraftSync } from "./draftSync";
import { flowEdgeOf, type EdgeContext } from "./flowEdge";
import { flowNodeOf, type NodeContext } from "./flowNode";
import { useDatasetChoice } from "./datasetChoice";
import { useDraftRun } from "./draftRun";
import { useRunsStore } from "../../stores/runs";
import CostPreviewList from "./CostPreview.vue";
import AspectLevelsDialog from "./AspectLevelsDialog.vue";
import ModelTagsDialog from "./ModelTagsDialog.vue";
import AspectPicker from "./AspectPicker.vue";
import { nodeState } from "../../lib/aspects";
import { moveReading, readingOrder } from "../../lib/precedence";
import PipelineActions from "./PipelineActions.vue";
import PipelinePalette from "./PipelinePalette.vue";

// Only the core stylesheet — VueFlow's default theme is not imported, because
// the controls are built from the house Button below rather than themed after
// the fact. Fighting a vendor stylesheet for every corner radius is how a UI
// ends up half in one style and half in another.
import "@vue-flow/core/dist/style.css";
import "@vue-flow/minimap/dist/style.css";
import "./flow-theme.css";

/**
 * The pipeline editor — and the live view of the same graph.
 *
 * The drawing lives on the server, not in this browser: positions come down
 * with the graph and go back up with it, so a colleague opening the page sees
 * the picture as it was laid out, and it stays editable afterwards.
 *
 * There is no save button. The draft is written as it is edited — what used to
 * be "save" was never the interesting act, because saving also STARTED the
 * pipeline on the new version, which is a decision worth a button of its own
 * and now has one. Editing and running are separate: this page writes the
 * draft, the run header starts a version of it.
 *
 * Undo and redo belong to this tab and go no further (see ../../lib/history).
 * A history on the server would take back a colleague's edit, and how far back
 * one could go would depend on who else had the page open.
 *
 * Nothing is ever deleted by an edit: results belong to their step, so going
 * back is free — and a run that was started on the old version keeps computing
 * it.
 */
const { t, locale } = useI18n();
const router = useRouter();
const route = useRoute();
// Which pipelines this page is about — the group's own, or the default one
// from the admin section (`lib/scope`). Read before the first load.
scopeFromQuery(route.query.scope);
const { nodeTitle } = useNodeLabel();

/** The operation view of the same graphs lives on the sibling tab. The
 *  pipeline travels with the switch — see RunsView.onTab for the other half. */
function onTab(value: string | number): void {
    if (value === "runs") {
        void router.push({
            name: "runs",
            params: selectedPipelineId.value != null
                ? { pipeline: String(selectedPipelineId.value) }
                : {},
            query: scopeQuery(),
        });
    }
}
const store = usePipelineStore();
const runsStatus = useRunsStatusStore();
const runsStore = useRunsStore();
const admin = useEditorHost().analysis;
// A stable id, like RunCanvas: an anonymous store is re-created per mount and
// every helper (findNode, tidy) silently binds to whichever store came last.
const { fitView, zoomIn, zoomOut, findNode, nodesDraggable, elementsSelectable,
        onNodesInitialized, screenToFlowCoordinate, viewport } =
    useVueFlow("editor-canvas");

// Fit AFTER the cards have measured, not after an arbitrary 50 ms — unmeasured
// nodes fit against default boxes and the graph opens askew. Armed on mount
// and on pipeline change; adding a single block must not re-fit a view the
// user has framed.
let wantFit = false;
onNodesInitialized(() => {
    if (!wantFit) return;
    wantFit = false;
    void fitView({ padding: 0.2 });
});

/** Canvas lock: stops a stray drag from moving the graph while someone is only
 *  reading it — which matters more now that a move is written by itself. */
const locked = ref(false);
function toggleLock(): void {
    locked.value = !locked.value;
    nodesDraggable.value = !locked.value;
    elementsSelectable.value = true;
}

const selectedPipelineId = ref<number | null>(null);
const selectedNodeId = ref<string | null>(null);
/** What the draft is doing right now. Only `error` is ever drawn — an edit
 *  that has not been written yet is one that is about to be (the debounce is
 *  600 ms), so the two ordinary states are nobody's business; a write that did
 *  not arrive is. */
const saveState = ref<"saved" | "saving" | "error">("saved");
const busy = ref(false);
const problems = ref<string[]>([]);
/** The same problems, on the card each is about. A sentence in the banner over
 *  forty cards named a node id and left the reader to find it. */
const nodeProblems = ref<NodeProblem[]>([]);
const problemsByNode = computed(() => {
    const out: Record<string, string[]> = {};
    for (const p of nodeProblems.value) {
        if (p.node_id) (out[p.node_id] ??= []).push(p.message);
    }
    return out;
});
/** Where the graph computes something nobody reads. Advisory — it never stops
 *  a save or an activation; it puts the waste on the node that causes it. */
const warnings = ref<GraphWarning[]>([]);
const warningsByNode = computed(() => {
    const out: Record<string, GraphWarning[]> = {};
    for (const w of warnings.value) (out[w.node_id] ??= []).push(w);
    return out;
});
/** The warnings that are failures in waiting — a model the orchestrator cannot
 *  serve. Red like a problem, without refusing the graph. */
const failingWarnings = computed(() =>
    warnings.value.filter((w) => w.severity === "error"));
const wasteWarnings = computed(() =>
    warnings.value.filter((w) => w.severity !== "error"));
const dryRunResult = ref<Record<string, unknown> | null>(null);

/** Working copy: edits happen here, the store holds what the server has. */
const draftNodes = ref<PipelineNode[]>([]);
const draftEdges = ref<PipelineEdge[]>([]);

const pipeline = computed(() =>
    store.pipelines.find((p) => p.id === selectedPipelineId.value) ?? null,
);
const selectedNode = computed(() =>
    draftNodes.value.find((n) => n.node_id === selectedNodeId.value) ?? null,
);
/** What the SERVER concludes about each node — its gate, its resolved
 *  declaration, what it works on and makes — from the graph it last saved.
 *  Read from the store and not from the draft: the draft copies these once,
 *  on load, so a card kept drawing the aspects it had when the pipeline was
 *  opened however often its declaration changed. Every autosave answers with
 *  the fresh conclusions (`saveGraph`), and this follows them. */
const derived = computed(() => {
    const out: Record<string, PipelineNode> = {};
    for (const n of pipeline.value?.nodes ?? []) out[n.node_id] = n;
    return out;
});
function derivedOf(n: PipelineNode): PipelineNode {
    return derived.value[n.node_id] ?? n;
}
const cost = ref<Awaited<ReturnType<typeof store.preview>>>(null);

/** What the aspect picker has ticked. A VIEW of the graph and not a property of
 *  it — nothing is saved, nothing is sent, and switching pipelines resets it.
 *  It answers "what would run if a file asked for exactly this?", which is a
 *  question about a hypothetical file and not about this draft. */
const chosenAspects = ref<string[] | null>(null);
/** The analysis levels dialog (`AspectLevelsDialog`), opened from where the
 *  aspects are chosen: the scope preview and a node's aspect card. */
const levelsOpen = ref(false);
/** The installation's model tags (`ModelTagsDialog`). */
const tagsOpen = ref(false);
const aspectCatalog = computed(() => pipeline.value?.aspect_catalog ?? []);
/** Per node: does the current selection keep it alive? `always` is its own
 *  answer and is deliberately NOT dimmed — it runs whatever is chosen, which is
 *  the fact a person is looking for. */
const aspectStates = computed(() => {
    const out: Record<string, string> = {};
    for (const n of draftNodes.value) {
        out[n.node_id] = nodeState(derivedOf(n).gate, chosenAspects.value ?? []);
    }
    return out;
});

function loadDraft(): void {
    const p = pipeline.value;
    sync.reset(() => {
        // A selection belongs to the graph being looked at. Carried across, it
        // would silently name aspects the new graph does not serve and dim half
        // of it for a reason nothing on screen explains.
        chosenAspects.value = null;
        draftNodes.value = p ? p.nodes.map((n) => ({ ...n, params: { ...n.params } })) : [];
        draftEdges.value = p ? p.edges.map((e) => ({ ...e })) : [];
        saveState.value = "saved";
        problems.value = [];
        nodeProblems.value = [];
        warnings.value = [];
        dryRunResult.value = null;
    });
    // What is wrong with the graph as it was opened. Asked only after a write
    // before, so a pipeline nobody had touched in this tab showed no mark at
    // all — however broken it was.
    void check();
}

/** Ask the server what is wrong with the draft on screen. A late answer for a
 *  pipeline that is no longer open is dropped. */
async function check(): Promise<void> {
    const p = pipeline.value;
    if (!p) return;
    const got = await store.validate(p.id, draftNodes.value, draftEdges.value);
    if (pipeline.value?.id !== p.id) return;
    problems.value = got.problems;
    nodeProblems.value = got.nodeProblems;
    warnings.value = got.warnings;
}

/* --- autosave and undo: `useDraftSync` ---------------------------------- */

const sync = useDraftSync({
    nodes: draftNodes,
    edges: draftEdges,
    pipelineId: () => pipeline.value?.id,
    save: (id, nodes, edges) => store.saveGraph(id, nodes, edges),
    check,
    saveState,
    // The selection may point at a node the undo removed.
    onApplied: () => {
        if (!draftNodes.value.some((n) => n.node_id === selectedNodeId.value)) {
            selectedNodeId.value = null;
        }
    },
});
const { canUndo, canRedo, undo, redo } = sync;

function onKey(event: KeyboardEvent): void {
    // Inside a text field the browser's own editing is the right one — taking
    // undo over would make a mistyped prompt un-fixable without retyping it,
    // and taking Backspace over would eat a character AND the step with it.
    const el = event.target as HTMLElement | null;
    if (el && (el.isContentEditable || /^(input|textarea|select)$/i.test(el.tagName))) return;
    if (event.key === "Delete" || event.key === "Backspace") {
        // Backspace too: on a Mac keyboard that key IS Del. It asks nothing
        // first, for the same reason the button in the inspector does not —
        // removing a step is an edit like every other one, and Ctrl+Z is right
        // there.
        if (event.ctrlKey || event.metaKey || event.altKey) return;
        if (!selectedNodeId.value) return;
        event.preventDefault();
        removeNode();
        return;
    }
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key !== "z" && key !== "y") return;
    event.preventDefault();
    if (key === "y" || event.shiftKey) redo();
    else undo();
}

// Whether this view is still on the page. The hook below awaits two loads,
// and somebody who opens the editor and clicks on to the runs tab before they
// answer has unmounted it by the time they do: `onUnmounted` has already run,
// so everything that follows the awaits would subscribe a stream nobody ever
// stops, hang a keydown handler on the window for good, and draw a graph into
// a Vue Flow instance that is gone — which is the "unhandled error during
// execution of mounted hook" that shows up on every quick tab switch.
let alive = false;

onMounted(async () => {
    alive = true;
    await store.loadNodeTypes();
    await store.load();
    if (!alive) return;
    // `/admin/pipelines/3` wins over the primary one: it is either the tab
    // switch handing over what was being looked at, or a link somebody pasted.
    // Read once, on mount — the two tabs are separate routes, so arriving here
    // IS the mount, and nothing later should drag the selection back; what
    // happens after is the other direction (see below).
    const wanted = Number(route.params.pipeline);
    const carried = Number.isFinite(wanted)
        && store.pipelines.some((p) => p.id === wanted) ? wanted : null;
    selectedPipelineId.value = carried ?? firstShown();
    loadDraft();
    // The graph moves live off the same stream the documents header uses.
    stopStream = admin.watchAnalysis((payload) => store.applyStream(payload));
    window.addEventListener("keydown", onKey);
    wantFit = true;
});

/** The pipeline a fresh load opens on: the primary one when it is among the
 *  listed — for a group that inherits, the server names the standard one,
 *  which this page does not list — else the first. */
function firstShown(): number | null {
    const active = store.activeId;
    if (active != null && store.pipelines.some((p) => p.id === active)) return active;
    return store.pipelines[0]?.id ?? null;
}

/* The rail's two entries reach this page in different scopes; arriving from
 * one while on the other is a different list. */
watch(() => route.query.scope, async (value) => {
    const before = editorScope.value;
    scopeFromQuery(value);
    if (before === editorScope.value) return;
    await store.load();
    selectedPipelineId.value = firstShown();
    loadDraft();
    wantFit = true;
});

const makingOwn = ref(false);

async function makeOwn(): Promise<void> {
    makingOwn.value = true;
    try {
        if (await store.makeOwn()) {
            selectedPipelineId.value = firstShown();
            loadDraft();
            wantFit = true;
        }
    } finally {
        makingOwn.value = false;
    }
}

let stopStream: (() => void) | undefined;
onUnmounted(() => {
    alive = false;
    stopStream?.();
    window.removeEventListener("keydown", onKey);
    sync.stop();
});

watch(selectedPipelineId, () => {
    loadDraft();
    wantFit = true;
});

/** Keep the address on the graph that is open.
 *
 *  The editor read `?pipeline=` and never wrote one, so picking another graph
 *  left the address on `/admin/pipelines` — and the link somebody then copied
 *  out of the bar opened whichever pipeline is primary. `replace`, because
 *  picking a graph in the picker is not a navigation to go back from. */
watch(selectedPipelineId, (id) => {
    const want = id == null ? "" : String(id);
    if (String(route.params.pipeline ?? "") === want) return;
    void router.replace({
        name: "admin-pipelines",
        params: id == null ? {} : { pipeline: want },
        query: route.query,
    });
});

/* --- graph <-> VueFlow ----------------------------------------------------- */

// One spelling, in `lib/runs`: the artefact path marks edges by id and this
// canvas draws them by id.
const edgeId = edgeKey;

/** Where the SELECTED node's items came from — the nodes and edges they
 *  actually travelled. A graph has two kinds of edge and draws them alike: one
 *  carries items, the other carries grounding (the page text a crop is
 *  described with). Selecting a card says which is which for that card. */
const provenance = computed(() =>
    selectedNodeId.value
        ? artefactPath(draftNodes.value, draftEdges.value, selectedNodeId.value)
        : { nodes: new Set<string>(), edges: new Set<string>() });

const flowNodes = computed(() => {
    const context: NodeContext = {
        byKind: store.byKind,
        derivedOf,
        progress: pipeline.value?.progress,
        edgeCounts: pipeline.value?.edge_counts,
        selected: selectedNodeId.value,
        onPath: provenance.value.nodes,
        running: runningStep.value,
        fallbacks: fallbackTextNodes(draftNodes.value, draftEdges.value, store.byKind),
        warnings: warningsByNode.value,
        problems: problemsByNode.value,
        // Only while a preview is on. `[]` is a preview too — of a file that
        // asks for nothing — and dims whatever that stops.
        aspectStates: chosenAspects.value !== null ? aspectStates.value : null,
    };
    return draftNodes.value.map((n) => flowNodeOf(n, context));
});

/** One name per step, unique in the draft, for the cards below — the same
 *  rule the run view applies (`lib/stepTitles`). */
const stepTitles = provideStepTitles(() => flowNodes.value.map((f) => ({
    node_id: f.id, kind: f.data.kind, label: f.data.label,
    item_type: f.data.itemType, input_type: f.data.spec?.input_type,
})));

const runningStep = computed(() => {
    // Scoped to THIS pipeline: the worker names the graph it is on (`config`).
    // Without the scope a same-labeled step in another pipeline pulsed here.
    const w = admin.status.value?.worker;
    if (!w?.busy || w.config !== pipeline.value?.name) return null;
    return w.step ?? null;
});

/** The ports of a node, with the kind's spec looked up here — see ./ports. */
const portsOf = (n: PipelineNode) => portsOfSpec(n, store.byKind[n.kind]);

const flowEdges = computed(() => {
    const context: EdgeContext = {
        selected: selectedNodeId.value,
        onPath: provenance.value.edges,
        locked: locked.value,
        setWaypoints,
        inputsOf: (nodeId) => kindOf(nodeId)?.inputs,
    };
    return draftEdges.value.map((e) => flowEdgeOf(e, context));
});

/** A moved node invalidates the routes drawn around its old place: bends that
 *  went around it now cut through it. The connections of a dragged node fall
 *  back to their automatic route rather than trailing a stale detour. */
function releaseRoutes(nodeId: string): void {
    draftEdges.value = draftEdges.value.map((e) =>
        (e.from_node === nodeId || e.to_node === nodeId) && e.waypoints?.length
            ? { ...e, waypoints: [] }
            : e,
    );
}

/** Manual routing of one connection. Layout, like a node position — it is
 *  written back with the graph and changes no fingerprint. */
function setWaypoints(id: string, points: Waypoint[]): void {
    const e = draftEdges.value.find((x) => edgeId(x) === id);
    if (!e) return;
    e.waypoints = points;
}

/** Drag an end of an existing connection onto another port. The hand-drawn
 *  bends do not survive it: they were placed around the old route. */
function onEdgeUpdate({ edge, connection }: EdgeUpdateEvent): void {
    if (!connection.source || !connection.target) return;
    const next: PipelineEdge = {
        from_node: connection.source,
        from_port: connection.sourceHandle || "out",
        to_node: connection.target,
        to_port: inPortOf(connection.target, connection.targetHandle),
    };
    const rest = draftEdges.value.filter(
        (e) => edgeId(e) !== edge.id && edgeId(e) !== edgeId(next),
    );
    draftEdges.value = [...rest, next];
}

/** Where a handle sits on its node, relative to the node's top-left, as the
 *  canvas measured it. This is what lets the layout route to the real anchor
 *  rather than to a point it assumed. */
function handlePosition(nodeId: string, port: string, incoming = false) {
    const bounds = findNode(nodeId)?.handleBounds;
    const handle = incoming
        ? (bounds?.target?.find((h) => h.id === port) ?? bounds?.target?.[0])
        : bounds?.source?.find((h) => h.id === port);
    return handle ? { x: handle.x, y: handle.y + handle.height / 2 } : undefined;
}

/** The in-port an edge dropped on this node lands on.
 *
 *  Where a kind has more than one — the subject and the reading — the handle
 *  the gesture ended on IS the answer. Where it has one, a drop anywhere on
 *  the card means that one, whatever it is called: `store.item` reads `text`
 *  and nothing else, so an edge onto it is a reading and the graph should say
 *  so from the moment it is drawn rather than after the next migration.
 *
 *  Never null: vue-flow reports a nameless handle as null, and writing that
 *  into `to_port` would produce an edge the server reads as landing on no
 *  port at all. */
/** The kind of a node on the draft, for the two places that need to know what
 *  a step declares rather than what it is called. */
function kindOf(nodeId: string): NodeTypeSpec | undefined {
    const kind = draftNodes.value.find((n) => n.node_id === nodeId)?.kind ?? "";
    return store.byKind[kind];
}

function inPortOf(nodeId: string | null, handle: string | null | undefined): string {
    const kind = draftNodes.value.find((n) => n.node_id === nodeId)?.kind ?? "";
    const declared = store.byKind[kind]?.inputs ?? [];
    if (handle && declared.includes(handle)) return handle;
    return !declared.length || declared.includes("in") ? "in" : declared[0];
}

function onNodesChange(changes: NodeChange[]): void {
    for (const change of changes) {
        if (change.type === "position" && change.position) {
            const n = draftNodes.value.find((x) => x.node_id === change.id);
            if (!n) continue;
            n.pos_x = Math.round(change.position.x);
            n.pos_y = Math.round(change.position.y);
            // A drag is a real edit of the pipeline — the layout is
            // server-side — but only once it has been let go of.
            if (change.dragging === false) releaseRoutes(change.id);
        }
        if (change.type === "select" && change.selected) selectedNodeId.value = change.id;
    }
}

function onEdgesChange(changes: EdgeChange[]): void {
    for (const change of changes) {
        if (change.type !== "remove") continue;
        draftEdges.value = draftEdges.value.filter((e) => edgeId(e) !== change.id);
    }
}

function onConnect(conn: Connection): void {
    if (!conn.source || !conn.target) return;
    // What travels the edge has to be something the far end can read. The
    // server refuses this too, before a graph is published; catching it at the
    // gesture is what keeps a person from wiring a branch that would simply
    // never deliver an item.
    if (!connectionAllowed(conn.source, conn.target)) {
        connectError.value = t("pipeline.edge.incompatible", {
            from: typeNameOf(producedBy(conn.source)),
            to: typeNameOf(readBy(conn.target)),
        });
        return;
    }
    connectError.value = null;
    const edge: PipelineEdge = {
        from_node: conn.source,
        from_port: conn.sourceHandle || "out",
        to_node: conn.target,
        to_port: inPortOf(conn.target, conn.targetHandle),
    };
    // The far PORT is part of what makes an edge itself: one step may well
    // hand a projection both its items and its reading, and that is two
    // edges, not one drawn twice.
    const exists = draftEdges.value.some(
        (e) =>
            e.from_node === edge.from_node &&
            e.from_port === edge.from_port &&
            e.to_node === edge.to_node &&
            (e.to_port || "in") === edge.to_port,
    );
    if (!exists) {
        draftEdges.value.push(edge);
    }
}

/** The content type a node produces / reads, from the node-type registry. */
function producedBy(nodeId: string): string {
    const kind = draftNodes.value.find((n) => n.node_id === nodeId)?.kind ?? "";
    const spec = store.byKind[kind];
    return spec ? spec.output_type || spec.input_type : "";
}

function readBy(nodeId: string): string {
    const kind = draftNodes.value.find((n) => n.node_id === nodeId)?.kind ?? "";
    return store.byKind[kind]?.input_type ?? "";
}

function typeNameOf(id: string): string {
    return contentTypeName(store.byContentType[id], locale.value, id);
}

function connectionAllowed(source: string, target: string): boolean {
    const from = producedBy(source);
    const to = readBy(target);
    if (!from || !to) return true;      // unknown kind: the server says why
    return connectable(store.byContentType, from, to);
}

/** Shown when a connection is refused — cleared by the next successful one. */
const connectError = ref<string | null>(null);

/* --- palette --------------------------------------------------------------- */

/** The local name of a kind: `embed.items` -> `items`, `pdf:extract` ->
 *  `extract`. A plugin's kind has no dot, so splitting on one alone named
 *  every step added from a plugin's block `undefined_1`. */
function localName(kind: string): string {
    return kind.split(/[.:]/).pop() || kind;
}

function addNode(kind: string): void {
    const base = localName(kind);
    let i = 1;
    while (draftNodes.value.some((n) => n.node_id === `${base}_${i}`)) i += 1;
    // Where the person is LOOKING: the centre of the visible canvas, in flow
    // coordinates. A laid-out graph spans thousands of units — a fixed
    // (200, 200) landed the new block under other cards or off-screen, and
    // "clicked a block, nothing happened" was the result. The small stagger
    // keeps two quick adds from stacking exactly.
    const centre = screenToFlowCoordinate({
        x: window.innerWidth / 2,
        y: window.innerHeight / 2,
    });
    const stagger = (draftNodes.value.length % 5) * 24;
    const node: PipelineNode = {
        node_id: `${base}_${i}`,
        kind,
        label: null,
        params: {},
        pos_x: Math.round(centre.x - 112 + stagger),
        pos_y: Math.round(centre.y - 40 + stagger),
    };
    draftNodes.value.push(node);
    selectedNodeId.value = node.node_id;
}

function removeNode(): void {
    const id = selectedNodeId.value;
    if (!id) return;
    draftNodes.value = draftNodes.value.filter((n) => n.node_id !== id);
    draftEdges.value = draftEdges.value.filter((e) => e.from_node !== id && e.to_node !== id);
    selectedNodeId.value = null;
}

function updateParams(params: Record<string, unknown>): void {
    const n = selectedNode.value;
    if (!n) return;
    n.params = params;
}

function updateLabel(value: string): void {
    const n = selectedNode.value;
    if (!n) return;
    n.label = value || null;
}

/** Replace a node's own aspect declaration.
 *
 *  An empty list is written as `null`, not as `[]`: "declares nothing" sends the
 *  node back to inheriting from what it feeds, while an empty array would mean
 *  "for no aspect at all" — a step the scheduler can never pick, drawn as though
 *  it were fine. The two are the distinction the whole gate rule turns on.
 */
function updateAspects(value: string[] | Record<string, string[]> | null): void {
    const node = selectedNode.value;
    if (!node) return;
    node.aspects = Array.isArray(value) && !value.length ? null : value;
    // No explicit save: the deep watcher on `draftNodes` is the autosave, and
    // going round it here would be a second write path to keep in step.
}

/** The item texts arriving at the selected node, in the order it takes them,
 *  and what each source is called on the canvas. */
const selectedReadings = computed(() => {
    const n = selectedNode.value;
    if (!n) return [];
    return readingOrder(draftEdges.value, n.node_id).map((e) => {
        const from = draftNodes.value.find((x) => x.node_id === e.from_node);
        return { id: edgeId(e), port: e.from_port,
                 title: from ? stepTitles.value.get(from.node_id) ?? nodeTitle(from)
                        : e.from_node };
    });
});

/** Move one of them. Written as precedences on the edges; the autosave
 *  watcher takes it from there, as for every other edit. */
function moveSelectedReading(index: number, delta: number): void {
    const n = selectedNode.value;
    if (!n) return;
    draftEdges.value = moveReading(draftEdges.value, n.node_id, index, delta);
}

/** Put the graph back into reading order. A layout is an edit like any other —
 *  it is saved with the graph, not kept in this browser. ELK is loaded on the
 *  press, so the editor does not carry it around unused.
 *
 *  The measured node boxes and the port order go along: a node with five
 *  outcomes is half as tall again as a plain one, and the branch arms have to
 *  leave in the order the node draws them. Hand-drawn edge routes are dropped,
 *  because a detour around the old arrangement means nothing in the new one. */
async function tidy(): Promise<void> {
    busy.value = true;
    try {
        const laid = await autoLayout(draftNodes.value, draftEdges.value, {
            size: (id) => {
                const box = findNode(id)?.dimensions;
                return box?.width && box?.height ? { ...box } : undefined;
            },
            ports: (id) => {
                const n = draftNodes.value.find((x) => x.node_id === id);
                return n ? portsOf(n) : [];
            },
            inPorts: (id) => {
                const n = draftNodes.value.find((x) => x.node_id === id);
                return (n && store.byKind[n.kind]?.inputs) || [];
            },
            portPos: handlePosition,
        });
        draftNodes.value = laid.nodes;
        draftEdges.value = laid.edges;
        // Cards are already measured here — only their positions moved.
        void nextTick().then(() => fitView({ padding: 0.2 }));
    } finally {
        busy.value = false;
    }
}

/* --- actions --------------------------------------------------------------- */

/* --- the draft and its run: `useDraftRun` ---------------------------------- */

const { draftRun, hasChanges, saveTarget, saveHint, sendDraft } = useDraftRun({
    pipeline, problems, busy, flush: sync.flush,
});

/**
 * What the draft would cost, read off a hover rather than out of a dialog.
 *
 * It is a number somebody wants WHILE editing — which steps got a new
 * fingerprint and how many stored results the new one is missing — and a modal
 * for it put the graph behind a scrim to answer a question about the graph.
 * Fetched when the tooltip opens and only when the draft has moved since the
 * last answer, because the preview is a real derivation over the corpus.
 */
const costLoading = ref(false);
/** The draft the answer in `cost` describes; null = nothing asked yet. */
let costFor: string | null = null;
/** Whether the tooltip is open — a partial answer is asked again only then. */
let costOpen = false;
/** The draft a partial answer (`counting`) in `cost` describes. */
let costPartialFor: string | null = null;
let costRetry: ReturnType<typeof setTimeout> | null = null;
/** How long a partial answer stands before it is asked again. The counts come
 *  off the server's counter ("a page does not wait for its numbers"): what it
 *  has not counted yet comes back as null with `counting`. */
const COST_RETRY_MS = 2000;

async function onCostOpen(open: boolean): Promise<void> {
    costOpen = open;
    if (costRetry) { clearTimeout(costRetry); costRetry = null; }
    const p = pipeline.value;
    if (!open || !p) return;
    const key = JSON.stringify([draftNodes.value, draftEdges.value]);
    if (key === costFor) return;
    // A re-ask for the same draft keeps its partial figures standing while it
    // is under way; anything else shows the loading line.
    costLoading.value = key !== costPartialFor;
    try {
        const answer = await store.preview(p.id, draftNodes.value, draftEdges.value);
        cost.value = answer;
        if (answer?.counting) {
            costFor = null;
            costPartialFor = key;
            if (costOpen) costRetry = setTimeout(() => void onCostOpen(costOpen), COST_RETRY_MS);
        } else {
            costFor = key;
            costPartialFor = null;
        }
    } finally {
        costLoading.value = false;
    }
}
onUnmounted(() => { if (costRetry) clearTimeout(costRetry); });

/* --- the dataset: `useDatasetChoice` --------------------------------------- */

const { newestRun, isDataset, datasetHint, useAsDataset } = useDatasetChoice(pipeline, busy);

/**
 * The runs page's payload — every run with its live tallies — is fetched when
 * somebody reaches for its tab, not when the editor opens: the editor needs
 * none of it, and fetching it on mount made every visit pay for a page that
 * was mostly not visited. Once per visit; the runs view loads again anyway
 * and draws what this brought in the meantime.
 */
let runsPrefetched = false;

function prefetchRuns(): void {
    if (runsPrefetched) return;
    runsPrefetched = true;
    void runsStore.load();
}

async function dryRun(): Promise<void> {
    if (!pipeline.value || !selectedNodeId.value) return;
    busy.value = true;
    dryRunResult.value = null;
    try {
        dryRunResult.value = await store.dryRun(
            pipeline.value.id,
            draftNodes.value,
            draftEdges.value,
            selectedNodeId.value,
        );
    } finally {
        busy.value = false;
    }
}

</script>

<template>
    <div class="flex h-full min-h-0 flex-col">
        <!-- Slim header, no coloured band (house style). -->
        <!-- flex-wrap: at 200 % text the save/activate group ran 50 px past the
             window and was clipped. The header becomes two rows instead. -->
        <header class="flex min-h-11 shrink-0 flex-wrap items-center gap-2 px-3 py-1.5">
            <Workflow class="size-5 text-primary" />
            <h1 class="text-sm font-semibold">{{ t("pipeline.title") }}</h1>

            <!-- The same graphs, watched instead of edited: the runs view is
                 the sibling tab of this editor. -->
            <Tabs model-value="editor" @update:model-value="onTab">
                <TabsList class="inline-flex h-8 items-center gap-1 rounded-full bg-muted p-0.5">
                    <TabsTrigger value="editor" class="rounded-full px-3 py-1.5 text-xs">
                        {{ t("pipeline.tabs.editor") }}
                    </TabsTrigger>
                    <TabsTrigger
                        value="runs"
                        class="flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs"
                        @pointerenter="prefetchRuns"
                        @focus="prefetchRuns"
                    >
                        {{ t("pipeline.tabs.runs") }}
                        <span
                            v-if="runsStatus.computing || runsStatus.reviewsPending"
                            class="relative flex size-1.5 shrink-0"
                            aria-hidden="true"
                        >
                            <span
                                v-if="runsStatus.computing"
                                class="absolute hidden h-full w-full rounded-full bg-accent-blue opacity-75 motion-safe:inline-flex motion-safe:animate-ping"
                            />
                            <span
                                class="relative inline-flex size-1.5 rounded-full"
                                :class="!runsStatus.computing && runsStatus.reviewsPending
                                    ? 'bg-accent-amber' : 'bg-accent-blue'"
                            />
                        </span>
                    </TabsTrigger>
                </TabsList>
            </Tabs>

            <Select
                :model-value="String(selectedPipelineId ?? '')"
                @update:model-value="selectedPipelineId = Number($event)"
            >
                <SelectTrigger
                    size="sm"
                    class="h-8 max-w-56 min-w-40 gap-1.5"
                    :aria-label="t('pipeline.select')"
                >
                    <span class="truncate">{{ pipeline?.name ?? "—" }}</span>
                </SelectTrigger>
                <SelectContent>
                    <SelectItem v-for="p in store.pipelines" :key="p.id" :value="String(p.id)">
                        <span class="flex flex-col">
                            <span class="flex items-center gap-1.5">
                                {{ p.name }}
                                <Star
                                    v-if="p.active"
                                    class="size-3 shrink-0 fill-current text-primary"
                                    :aria-label="t('pipeline.dataset.is')"
                                />
                                <PipelineDot :pipeline-id="p.id" />
                            </span>
                            <span class="text-xs text-muted-foreground">
                                {{ p.nodes.length }} {{ t("pipeline.steps") }}
                            </span>
                        </span>
                    </SelectItem>
                </SelectContent>
            </Select>

            <!-- Making and unmaking a pipeline, both in dialogs of the house
                 — see PipelineActions. -->
            <PipelineActions
                :selected="selectedPipelineId"
                :busy="busy"
                @select="selectedPipelineId = $event"
            />

            <!-- Only when a write did NOT arrive. "Saved" was on the header
                 permanently and said nothing: writing is not a decision any
                 more, so the ordinary case is the case, and a label that is
                 true all day trains the eye to skip the spot the one useful
                 word appears in. -->
            <span
                v-if="saveState === 'error'"
                class="rounded-[6px] bg-destructive/10 px-2 py-0.5 text-xs text-destructive"
            >
                {{ t("pipeline.autosave.error") }}
            </span>

            <div class="flex items-center">
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    :disabled="!canUndo"
                    :tooltip="t('pipeline.undo')"
                    @click="undo"
                >
                    <Undo2 class="size-4" />
                </TooltipButton>
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    :disabled="!canRedo"
                    :tooltip="t('pipeline.redo')"
                    @click="redo"
                >
                    <Redo2 class="size-4" />
                </TooltipButton>
            </div>

            <!-- Waiting for a person, over every pipeline. Here as well as on
                 the runs tab: the queue is the drawn graph's own consequence,
                 and this is the page somebody is on while wondering why a
                 branch never empties. See ReviewBacklog. -->
            <ReviewBacklog />

            <div class="ml-auto flex items-center gap-2">
                <!-- What the change would cost, on a hover: the question is
                     about the graph, so answering it behind a scrim over the
                     graph was the wrong shape. The button says its question
                     out loud — as a bare coin icon the feature read as gone,
                     and a control nobody finds is a control that is gone. -->
                <TooltipHint :text="t('pipeline.tags.hint')">
                    <Button size="sm" variant="ghost" class="gap-1.5" @click="tagsOpen = true">
                        <Tags class="size-4" />
                        {{ t("pipeline.tags.button") }}
                    </Button>
                </TooltipHint>
                <Tooltip @update:open="onCostOpen">
                    <TooltipTrigger as-child>
                        <Button size="sm" variant="ghost" data-tour="editor.cost" class="gap-1.5">
                            <Coins class="size-4" />
                            {{ t("pipeline.cost") }}
                        </Button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom" align="end" class="max-w-md p-0 text-left">
                        <CostPreviewList :cost="cost" :loading="costLoading" />
                    </TooltipContent>
                </Tooltip>
                <!-- Where the draft goes. Nothing to say while it is a run's
                     graph already; once it is not, the two answers: into the
                     run (Save), or beside it (New run). A pipeline that never
                     ran has only the second. -->
                <span
                    v-if="draftRun && !hasChanges"
                    class="text-xs text-muted-foreground"
                    data-tour="editor.start"
                >
                    {{ t("pipeline.save.upToDate") }}
                </span>
                <template v-else-if="hasChanges">
                    <TooltipHint v-if="saveTarget" :text="saveHint">
                        <Button
                            size="sm"
                            data-tour="editor.start"
                            :disabled="busy || problems.length > 0"
                            @click="sendDraft('save')"
                        >
                            <Save class="size-4" />
                            {{ t("pipeline.save.label") }}
                        </Button>
                    </TooltipHint>
                    <TooltipHint
                        :text="problems.length ? problems.join(' · ')
                            : t(saveTarget ? 'pipeline.newRunHint' : 'pipeline.startHint')"
                    >
                        <Button
                            size="sm"
                            variant="outline"
                            :data-tour="saveTarget ? undefined : 'editor.start'"
                            :disabled="busy || problems.length > 0"
                            @click="sendDraft('new')"
                        >
                            <component :is="saveTarget ? CopyPlus : Play" class="size-4" />
                            {{ saveTarget ? t("pipeline.newRun") : t("pipeline.start") }}
                        </Button>
                    </TooltipHint>
                </template>
                <!-- The one selection there is: whose results a research
                     reads. Filled star = this pipeline's newest run is already
                     it. -->
                <TooltipHint :text="datasetHint">
                    <Button
                        size="sm"
                        data-tour="editor.dataset"
                        :variant="isDataset ? 'outline' : 'default'"
                        :disabled="busy || isDataset || !newestRun?.selectable"
                        @click="useAsDataset"
                    >
                        <Star class="size-4" :class="isDataset ? 'fill-current' : ''" />
                        {{ isDataset ? t("pipeline.dataset.is") : t("pipeline.dataset.use") }}
                    </Button>
                </TooltipHint>
            </div>
        </header>
        <div class="sheet flex min-h-0 w-full flex-1 flex-col">

            <p v-if="connectError" class="shrink-0 border-b bg-destructive/5 px-4 py-2 text-xs text-destructive">
                <AlertTriangle class="mr-1 inline size-4" />
                {{ connectError }}
            </p>
            <p v-else-if="problems.length" class="shrink-0 border-b bg-destructive/5 px-4 py-2 text-xs text-destructive">
                <AlertTriangle class="mr-1 inline size-4" />
                {{ problems.join(" · ") }}
            </p>
            <p
                v-else-if="failingWarnings.length"
                class="shrink-0 border-b bg-destructive/5 px-4 py-2 text-xs text-destructive"
            >
                <AlertTriangle class="mr-1 inline size-4" />
                {{ t("pipeline.warning.failingTitle") }}:
                {{ failingWarnings.map((w) => t(`pipeline.warning.${w.code}`, w.detail)).join(" · ") }}
            </p>
            <p
                v-else-if="wasteWarnings.length"
                class="shrink-0 border-b bg-accent-amber/5 px-4 py-2 text-xs text-accent-amber-ink"
            >
                <AlertTriangle class="mr-1 inline size-4" />
                {{ t("pipeline.warning.title") }}:
                {{ wasteWarnings.map((w) => t(`pipeline.warning.${w.code}`, w.detail)).join(" · ") }}
            </p>
            <p v-else-if="store.error" class="shrink-0 border-b px-4 py-2 text-xs text-destructive">
                {{ store.error }}
            </p>

            <!-- A group without a pipeline of its own analyses with the
                 default one (2026-10-25). Nothing to draw here, and one thing
                 to offer: a copy of its own, which then stops following the
                 default. -->
            <div
                v-if="store.inherits && !store.pipelines.length"
                class="flex flex-1 items-center justify-center p-8"
                data-editor-inherits
            >
                <div class="max-w-md rounded-[10px] border bg-card p-5 text-sm">
                    <h2 class="font-semibold">{{ t("pipeline.inherits.title") }}</h2>
                    <p class="mt-1.5 leading-relaxed text-muted-foreground">
                        {{ t("pipeline.inherits.body") }}
                    </p>
                    <Button class="mt-4" size="sm" :disabled="makingOwn" @click="makeOwn">
                        <CopyPlus class="size-4" />
                        {{ t("pipeline.inherits.makeOwn") }}
                    </Button>
                </div>
            </div>
            <div v-else class="flex min-h-0 flex-1">
                <PipelinePalette @add="addNode" />

                <!-- Canvas -->
                <div class="min-w-0 flex-1 bg-muted/30">
                    <VueFlow
                        id="editor-canvas"
                        :style="{ '--pipeline-zoom': viewport.zoom }"
                        :nodes="flowNodes"
                        :edges="flowEdges"
                        :default-viewport="{ zoom: 0.75 }"
                        :min-zoom="0.2"
                        :max-zoom="2"
                        @nodes-change="onNodesChange"
                        @edges-change="onEdgesChange"
                        @connect="onConnect"
                        @edge-update="onEdgeUpdate"
                        @pane-click="selectedNodeId = null"
                    >
                        <template #node-step="nodeProps">
                            <StepNode v-bind="nodeProps" />
                        </template>
                        <template #edge-routed="edgeProps">
                            <RoutedEdge v-bind="edgeProps" />
                        </template>
                        <Background :gap="16" />
                        <MiniMap pannable zoomable />
                        <!-- The aspect preview: a question about the WHOLE
                             graph, answered by the canvas changing colour, so
                             it sits on the canvas — as a button in its corner,
                             not a row above it that is always there. -->
                        <Panel position="top-right">
                            <AspectPicker
                                v-model:selected="chosenAspects"
                                :catalog="aspectCatalog"
                                :nodes="draftNodes"
                                @configure="levelsOpen = true"
                            />
                        </Panel>

                        <!-- Canvas controls, built from the house Button rather
                             than VueFlow's own — including the layout, which is
                             where a hand looks for it. -->
                        <Panel position="bottom-left">
                            <div
                                class="flex flex-col overflow-hidden rounded-[10px] border bg-card"
                            >
                                <TooltipButton
                                    size="icon-sm"
                                    variant="ghost"
                                    class="rounded-none"
                                    :tooltip="t('pipeline.controls.tidy')"
                                    :disabled="busy"
                                    @click="tidy"
                                >
                                    <Wand2 />
                                </TooltipButton>
                                <div class="h-px bg-border" />
                                <TooltipButton
                                    size="icon-sm"
                                    variant="ghost"
                                    class="rounded-none"
                                    :tooltip="t('pipeline.controls.zoomIn')"
                                    @click="zoomIn()"
                                >
                                    <Plus />
                                </TooltipButton>
                                <TooltipButton
                                    size="icon-sm"
                                    variant="ghost"
                                    class="rounded-none"
                                    :tooltip="t('pipeline.controls.zoomOut')"
                                    @click="zoomOut()"
                                >
                                    <Minus />
                                </TooltipButton>
                                <TooltipButton
                                    size="icon-sm"
                                    variant="ghost"
                                    class="rounded-none"
                                    :tooltip="t('pipeline.controls.fit')"
                                    @click="fitView({ padding: 0.2 })"
                                >
                                    <Maximize />
                                </TooltipButton>
                                <div class="h-px bg-border" />
                                <TooltipButton
                                    size="icon-sm"
                                    variant="ghost"
                                    class="rounded-none"
                                    :tooltip="locked ? t('pipeline.controls.unlock') : t('pipeline.controls.lock')"
                                    @click="toggleLock"
                                >
                                    <Lock v-if="locked" />
                                    <Unlock v-else />
                                </TooltipButton>
                            </div>
                        </Panel>
                    </VueFlow>
                </div>

                <!-- Inspector -->
                <aside
                    v-if="selectedNode"
                    data-tour="editor.inspector"
                    class="w-80 min-w-0 shrink-0 overflow-clip border-l bg-background"
                >
                    <NodeInspector
                        :node="selectedNode"
                        :spec="store.byKind[selectedNode.kind]"
                        :pipeline-id="selectedPipelineId"
                        :busy="busy"
                        :dry-run-result="dryRunResult"
                        :aspect-catalog="aspectCatalog"
                        :gate="derivedOf(selectedNode).gate"
                        :readings="selectedReadings"
                        @move-reading="moveSelectedReading"
                        @update="updateParams"
                        @label="updateLabel"
                        @aspects="updateAspects"
                        @configure-levels="levelsOpen = true"
                        @dry-run="dryRun"
                        @remove="removeNode"
                    />
                </aside>
            </div>

        </div>
        <ModelTagsDialog v-model:open="tagsOpen" />
        <AspectLevelsDialog v-model:open="levelsOpen" :pipeline-id="selectedPipelineId" />
    </div>
</template>

<!-- The canvas theming lives in flow-theme.css (imported above), shared with
     the runs page — the styling must not depend on which canvas mounts first. -->
