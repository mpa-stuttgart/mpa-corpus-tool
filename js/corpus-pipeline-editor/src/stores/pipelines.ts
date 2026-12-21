import { scoped } from "../lib/scope";
import { defineStore } from "pinia";
import { computed, ref } from "vue";

import type { StepExample } from "../lib/runs";

/**
 * The analysis pipelines — the graph that replaced the model-configuration
 * triple.
 *
 * The graph AND its canvas layout live on the server (`pipeline_nodes.pos_x/
 * pos_y`), so the drawing belongs to the pipeline and not to one browser: it
 * survives a reload, a different machine and a different person, and stays
 * editable afterwards. This store therefore never persists positions locally —
 * a drag marks the graph dirty and is written back with everything else.
 *
 * Two calls exist deliberately beside "save":
 *  - `validate` reports what is wrong without refusing to save (a half-built
 *    draft must stay saveable),
 *  - `preview` reports what a change would COST before it is made — which steps
 *    get a new fingerprint and how many items the new step would have to
 *    recompute. That number is what a person needs before touching a prompt.
 */

export interface NodeParamSpec {
    type: string;
    default: unknown;
    affects_output: boolean;
    options: string[];
    minimum: number | null;
    maximum: number | null;
    placeholders: string[];
    required: boolean;
    /** Headings of a LIST-shaped parameter (rules, patterns, mapping), served
     *  by the registry. Non-empty means "a table of short strings", and the
     *  inspector renders one without knowing what the rows mean — including
     *  for a list a plugin invents. */
    columns?: string[];
    /** What a column of that table HOLDS, where it is not free text — keyed by
     *  the heading. A boolean gets a checkbox and a closed set a dropdown,
     *  still without the editor knowing what a row means: the registry
     *  describes, the form renders. A heading absent here is a short string. */
    cells?: Record<string, { type: string; options: string[] }>;
    /** The fold of the form this parameter belongs in, empty for one that
     *  stands on its own. See `nodes.PARAM_SECTIONS`. */
    section?: string;
}

/** One content type of the corpus, as the registry declares it. Namespaced
 *  (`mpa/page`, later `pdf/page`, `xlsx/sheet`), so a plugin's types cannot
 *  collide with ours. `name` is carried per language rather than looked up in
 *  the editor's catalogue: a type a plugin contributes has to show up under its
 *  own name, and the editor has no translation for it. */
export interface ContentTypeSpec {
    id: string;
    parent: string | null;
    name: Record<string, string>;
    /** What SEVERAL of them are called, per locale — the word that goes beside
     *  a count ("40 Blätter"). Absent falls back to the singular rather than
     *  to a plural the surface made up. */
    name_plural?: Record<string, string>;
    citable: boolean;
    indexable: boolean;
    locator: Record<string, string>;
    target_kind: string;
    /** How the host gets a PICTURE of one of these — "crop", "blob", "file",
     *  "drawn" — or empty for a type there is nothing to look at. It is what
     *  makes a vision node's scope a declaration instead of a table name, and
     *  what lets the panel lay out a thumbnail slot for a type it has never
     *  heard of. */
    visual?: string;
}

/** One thing a step persists, and who gets to read it.
 *
 *  `derived` waits for a projection and is read by nothing until it gets one;
 *  `projection` IS the live state search and citations read; `live` is a step
 *  that publishes without being a projection — the tier worth marking, because
 *  the palette section cannot say it (`graphics.detect` writes crops, blobs and
 *  a search index and sits under "Erkennung"). */
export interface NodeWrite {
    what: string;
    tier: "derived" | "projection" | "live";
}

export interface NodeTypeSpec {
    kind: string;
    group: "ingest" | "detect" | "model" | "flow" | "projection" | "embed";
    /** The content type one item of work is. */
    input_type: string;
    /** What the node produces — the same type unless it makes something else
     *  (a detection reads pages and makes figures). */
    output_type: string;
    inputs: string[];
    outputs: string[];
    dynamic_outputs: string | null;
    singleton: boolean;
    /** The executor opens the original PDF directly (text layer, page render)
     *  — a side input the edges do not show; the card marks it. */
    reads_source: boolean;
    /** What this step leaves behind. Empty for one that only decides. */
    writes: NodeWrite[];
    /** A step whose answer a PERSON may revise. It runs like any other and
     *  settles every item it is given; what it leaves is a queue of answers
     *  nobody has looked at yet. It meant the opposite until 2026-08-28 —
     *  the worker never picked the step up, so nothing below a review ran
     *  until somebody clicked. */
    revisable?: boolean;
    model_param: string | null;
    /** The boolean parameter that has to be true for the model to be spent at
     *  all — empty for a kind that always spends one.
     *
     *  One kind has it, `store.item`: what it costs depends on whether its
     *  vector half is switched on. Both things that read `model_param` are
     *  about cost, so both have to ask about the NODE (`spentModel`,
     *  `writesOf`) rather than about the kind. */
    model_gate?: string;
    /** What a CONTRIBUTED kind calls itself, per locale — empty for a built-in,
     *  whose name is in this package's own message catalogue. A third party
     *  cannot add to that catalogue, so without this its step is drawn as its
     *  raw id beside cards that have real names. */
    name?: Record<string, string>;
    description?: Record<string, string>;
    /** `id@version` of the plugin that contributes this kind, absent for a
     *  built-in one. The namespace of the kind (`pdf:extract`) says the same
     *  thing, but only this carries the version the host actually loaded. */
    plugin?: string;
    /** What that plugin calls ITSELF, per locale — the palette's block header.
     *  Empty for a built-in kind and for a plugin whose manifest says no name,
     *  where the id has to do. */
    plugin_name?: Record<string, string>;
    params: Record<string, NodeParamSpec>;
}

/** A place where the graph computes something nobody reads. Advisory: a
 *  warning never makes a graph un-publishable, it makes the waste visible. */
export interface GraphWarning {
    node_id: string;
    code: string;
    detail: Record<string, unknown>;
    /** `error` for a step that would fail although the graph is sound — a
     *  model the orchestrator cannot serve. Drawn red, still never refused: the
     *  orchestrator's state is this minute's, not the graph's. */
    severity?: "error";
}

/** A problem `validate` found, on the node it is about (`graph.problem_nodes`);
 *  `node_id` null for one that belongs to the whole graph (a cycle). */
export interface NodeProblem {
    node_id: string | null;
    message: string;
}

/** Where the draft stands against the runs (`_draft_run`): `current` is the
 *  run whose graph it already is, `target` the run a save would write into. */
export interface DraftRun {
    current: number | null;
    target: {
        id: number;
        number: number;
        status: string;
        /** It is the data state in use. */
        adopted: boolean;
    } | null;
}

export interface PipelineNode {
    node_id: string;
    kind: string;
    label: string | null;
    params: Record<string, unknown>;
    pos_x: number;
    pos_y: number;
    step_key?: string;
    /** WHAT this node works on — the resolved content type, not the facet its
     *  kind declares. A kind that says `*item` names a question; the topology
     *  answers it, and the server answers it here so that the label, the
     *  schedule and the graph's own refusals all stand on one answer. */
    item_type?: string;
    /** WHICH type it produces, empty when it works in place. What tells a
     *  maker from a step that merely reads the type. */
    makes?: string;
    /** Which ASPECTS keep this step alive for a file (`mpa_corpus.aspects`).
     *  `null` means nothing gates it: it runs for every file, whatever anybody
     *  chooses. Answered by the server because it is an inference over the whole
     *  graph — a cap on one node, an inheritance through the next — and two
     *  answers to "does this run" is the ambiguity this codebase keeps removing.
     */
    gate?: string[] | null;
    /** What this node DECLARES, per channel where the two halves of a publish
     *  differ. A different fact from the gate: this one is editable, the gate is
     *  the conclusion drawn from it and from every node downstream. */
    declared_aspects?: string[] | Record<string, string[]> | null;
    /** The node's own declaration as it is SAVED — what `save_graph` writes back
     *  to `pipeline_nodes.aspects`. `declared_aspects` beside it is the resolved
     *  answer (the kind's default where the node says nothing), which is right
     *  for drawing and wrong for editing: writing the kind's default back would
     *  turn an inherited default into an explicit override nobody asked for. */
    aspects?: string[] | Record<string, string[]> | null;
}

export interface Waypoint {
    x: number;
    y: number;
}

export interface PipelineEdge {
    from_node: string;
    from_port: string;
    to_node: string;
    to_port: string;
    /** Hand-placed bends, source to target. Layout, like a node position: it is
     *  saved with the graph but never enters a step fingerprint. */
    waypoints?: Waypoint[];
    /** Which of two equally near readings the node this edge lands on takes:
     *  higher first, absent or 0 for no preference (`work._ranked`). No step
     *  fingerprint either — a merge compares by value — but it is part of the
     *  version of the graph. See `lib/precedence`. */
    precedence?: number;
}

export interface NodeProgress {
    total: number;
    done: number;
    pending: number;
    error?: string;
}

export interface Pipeline {
    id: number;
    name: string;
    description: string | null;
    retrieval: string;
    active: boolean;
    nodes: PipelineNode[];
    edges: PipelineEdge[];
    progress: Record<string, NodeProgress>;
    edge_counts: Record<string, number>;
    /** The newest run of this pipeline, which the editor's dataset button
     *  points at; null while it was never started. Carried here so the editor
     *  does not fetch the runs page's payload to name one run. */
    newest_run?: NewestRun | null;
    /** Whether the draft has changes no run computes, and which run saving
     *  would write them into. */
    draft_run?: DraftRun | null;
    /** Every aspect this graph's nodes name (`mpa_corpus.aspects.catalog`).
     *  Derived from the nodes and not kept in a table: an aspect exists because
     *  a step declares it, and stops existing when the last one stops naming it.
     *  This is what the selector offers. */
    aspect_catalog?: string[];
}

export interface NewestRun {
    id: number;
    number: number;
    /** Whether it can be adopted as the data state (`runs.is_selectable`). */
    selectable: boolean;
}

/** One step whose fingerprint moved (`graph.cost_preview`). Every count is
 *  `null` while the counter has not counted it yet (`CostPreview.counting`). */
export interface CostChange {
    node_id: string;
    kind: string;
    label: string | null;
    old_key: string | null;
    new_key: string;
    /** The ESTIMATE: items in the analysis scope — the node's effective gate
     *  against what the files want, paused projects left out — that the new
     *  step has no result for. */
    recompute: number | null;
    total: number | null;
    /** The UPPER BOUND: every current item of the type, as if no scope had
     *  been chosen. */
    recompute_ungated: number | null;
    total_ungated: number | null;
    orphaned: number | null;
    has_model: boolean;
}

export interface CostPreview {
    changed: CostChange[];
    recompute_total: number;
    recompute_ungated_total: number;
    model_steps: number;
    /** Some count is still being counted: the sums are partial, ask again. */
    counting: boolean;
}

async function detail(res: Response): Promise<string> {
    try {
        const body = await res.json();
        return typeof body?.detail === "string" ? body.detail : res.statusText;
    } catch {
        return res.statusText;
    }
}

/** Model tags (`mpa_corpus.model_tags`): `{name: model}`, names without
 *  the prefix. A step naming `@name` spends the tag's model, and moving
 *  the tag recomputes nothing. Not for embedding models. */
function modelTagsState() {
    const modelTags = ref<Record<string, string>>({});
    const tagPrefix = ref("@");
    let tagsLoaded: Promise<void> | null = null;

    function loadModelTags(force = false): Promise<void> {
        if (tagsLoaded && !force) return tagsLoaded;
        tagsLoaded = (async () => {
            try {
                const res = await fetch("/api/model-tags", { credentials: "include" });
                if (!res.ok) return;
                const body = await res.json();
                modelTags.value = body.tags ?? {};
                tagPrefix.value = body.prefix ?? "@";
            } catch {
                /* the pickers simply offer no tags */
            }
        })();
        return tagsLoaded;
    }

    async function saveModelTags(tags: Record<string, string>): Promise<string | null> {
        const res = await fetch("/api/admin/model-tags", {
            method: "PUT",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ tags }),
        });
        if (!res.ok) return await detail(res);
        const body = await res.json();
        modelTags.value = body.tags ?? {};
        return null;
    }
    return { modelTags, tagPrefix, loadModelTags, saveModelTags };
}

export const usePipelineStore = defineStore("pipelines", () => {
    const pipelines = ref<Pipeline[]>([]);
    const nodeTypes = ref<NodeTypeSpec[]>([]);
    const contentTypes = ref<ContentTypeSpec[]>([]);
    const retrievalModes = ref<string[]>([]);
    const activeId = ref<number | null>(null);
    /** The group read in has no pipeline of its own and analyses with the
     *  default one (2026-10-25); the editor says so instead of a canvas. */
    const inherits = ref(false);
    /** The group read in, as the list was answered for. */
    const groupId = ref<number | null>(null);
    /** The run every research of this group reads (`runs.used_id`). */
    const usedRunId = ref<number | null>(null);
    const loading = ref(false);
    const error = ref<string | null>(null);
    const tags = modelTagsState();

    const byKind = computed(() => {
        const map: Record<string, NodeTypeSpec> = {};
        for (const t of nodeTypes.value) map[t.kind] = t;
        return map;
    });

    const byContentType = computed(() => {
        const map: Record<string, ContentTypeSpec> = {};
        for (const t of contentTypes.value) map[t.id] = t;
        return map;
    });

    async function loadNodeTypes(): Promise<void> {
        if (nodeTypes.value.length) return;
        const res = await fetch("/api/admin/pipeline/node-types");
        if (!res.ok) {
            error.value = await detail(res);
            return;
        }
        const body = await res.json();
        nodeTypes.value = body.node_types ?? [];
        contentTypes.value = body.content_types ?? [];
        retrievalModes.value = body.retrieval_modes ?? [];
    }

    async function load(): Promise<void> {
        loading.value = true;
        error.value = null;
        try {
            const res = await fetch(scoped("/api/admin/pipelines"));
            if (!res.ok) {
                error.value = await detail(res);
                return;
            }
            const body = await res.json();
            pipelines.value = body.pipelines ?? [];
            activeId.value = body.active_id ?? null;
            usedRunId.value = body.used_run_id ?? null;
            inherits.value = !!body.inherits;
            groupId.value = body.group_id ?? null;
        } finally {
            loading.value = false;
        }
    }

    /** Live per-node progress from the analysis stream, merged into the loaded
     *  pipelines so the graph moves without refetching the whole graph. */
    function applyStream(payload: { pipelines?: Pipeline[]; active_id?: number }): void {
        if (!payload.pipelines) return;
        const incoming = new Map(payload.pipelines.map((p) => [p.id, p]));
        for (const p of pipelines.value) {
            const fresh = incoming.get(p.id);
            if (!fresh) continue;
            p.progress = fresh.progress;
            p.edge_counts = fresh.edge_counts;
            p.active = fresh.active;
            if (fresh.newest_run !== undefined) p.newest_run = fresh.newest_run;
            if (fresh.draft_run !== undefined) p.draft_run = fresh.draft_run;
        }
        if (payload.active_id != null) activeId.value = payload.active_id;
    }

    async function saveGraph(
        id: number,
        nodes: PipelineNode[],
        edges: PipelineEdge[],
    ): Promise<boolean> {
        error.value = null;
        const res = await fetch(`/api/admin/pipelines/${id}/graph`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ nodes, edges }),
        });
        if (!res.ok) {
            error.value = await detail(res);
            return false;
        }
        const fresh: Pipeline = await res.json();
        const idx = pipelines.value.findIndex((p) => p.id === id);
        if (idx >= 0) pipelines.value[idx] = fresh;
        return true;
    }

    async function validate(
        id: number,
        nodes: PipelineNode[],
        edges: PipelineEdge[],
    ): Promise<{ problems: string[]; nodeProblems: NodeProblem[];
                 warnings: GraphWarning[] }> {
        const res = await fetch(`/api/admin/pipelines/${id}/validate`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ nodes, edges }),
        });
        if (!res.ok) {
            return { problems: [await detail(res)], nodeProblems: [], warnings: [] };
        }
        const body = await res.json();
        return { problems: body.problems ?? [],
                 nodeProblems: body.node_problems ?? [],
                 warnings: body.warnings ?? [] };
    }

    async function preview(
        id: number,
        nodes: PipelineNode[],
        edges: PipelineEdge[],
    ): Promise<CostPreview | null> {
        const res = await fetch(`/api/admin/pipelines/${id}/preview`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ nodes, edges }),
        });
        if (!res.ok) {
            error.value = await detail(res);
            return null;
        }
        return await res.json();
    }

    async function dryRun(
        id: number,
        nodes: PipelineNode[],
        edges: PipelineEdge[],
        nodeId: string,
    ): Promise<Record<string, unknown> | null> {
        const res = await fetch(`/api/admin/pipelines/${id}/dry-run`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ nodes, edges, node_id: nodeId }),
        });
        if (!res.ok) {
            error.value = await detail(res);
            return null;
        }
        return await res.json();
    }

    /** ONE real stored result of a step — the example behind an editor card.
     *  Signed-in read like the runs endpoints, not admin; errors show as "no
     *  example yet" in place, so no store-level error state. */
    async function loadExample(
        id: number,
        nodeId: string,
        offset = 0,
    ): Promise<StepExample | null> {
        const res = await fetch(
            `/api/pipelines/${id}/steps/${encodeURIComponent(nodeId)}/example`
            + `?offset=${offset}`,
        );
        if (!res.ok) return null;
        return await res.json();
    }

    /** A new pipeline, as a copy of `copyOf` (null = the primary one) or, with
     *  `empty`, without a single step. Empty is an explicit empty graph in the
     *  body: the server copies whenever the graph is left out. */
    async function create(
        name: string,
        copyOf: number | null,
        empty = false,
    ): Promise<Pipeline | null> {
        error.value = null;
        const res = await fetch(scoped("/api/admin/pipelines"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(empty
                ? { name, nodes: [], edges: [] }
                : { name, copy_of: copyOf }),
        });
        if (!res.ok) {
            error.value = await detail(res);
            return null;
        }
        const fresh: Pipeline = await res.json();
        pipelines.value.push(fresh);
        return fresh;
    }

    async function updateMeta(id: number, patch: Record<string, unknown>): Promise<boolean> {
        error.value = null;
        const res = await fetch(`/api/admin/pipelines/${id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(patch),
        });
        if (!res.ok) {
            error.value = await detail(res);
            return false;
        }
        const fresh: Pipeline = await res.json();
        const idx = pipelines.value.findIndex((p) => p.id === id);
        if (idx >= 0) pipelines.value[idx] = fresh;
        return true;
    }

    async function remove(id: number): Promise<boolean> {
        error.value = null;
        const res = await fetch(`/api/admin/pipelines/${id}`, { method: "DELETE" });
        if (!res.ok) {
            error.value = await detail(res);
            return false;
        }
        const body = await res.json();
        pipelines.value = body.pipelines ?? pipelines.value;
        activeId.value = body.active_id ?? activeId.value;
        if (body.used_run_id !== undefined) usedRunId.value = body.used_run_id;
        return true;
    }

    /** Give the group read in a pipeline of its own: a copy of the default
     *  one, started and adopted (`group_analysis.start`). */
    async function makeOwn(): Promise<boolean> {
        if (groupId.value == null) return false;
        const res = await fetch(`/api/groups/${groupId.value}/pipeline`, {
            method: "POST",
            credentials: "include",
        });
        if (!res.ok) {
            error.value = await detail(res);
            return false;
        }
        await load();
        return true;
    }

    /** Take the group read in back to the default pipeline: its own
     *  pipelines and their runs go (`group_analysis.inherit`). */
    async function inherit(): Promise<boolean> {
        if (groupId.value == null) return false;
        const res = await fetch(`/api/groups/${groupId.value}/pipeline`, {
            method: "DELETE",
            credentials: "include",
        });
        if (!res.ok) {
            error.value = await detail(res);
            return false;
        }
        await load();
        return true;
    }

    return {
        ...tags,
        inherits, groupId, makeOwn, inherit,
        pipelines, nodeTypes, contentTypes, retrievalModes, activeId, usedRunId,
        loading, error, byKind, byContentType,
        loadNodeTypes, load, applyStream, saveGraph, validate, preview, dryRun,
        loadExample, create, updateMeta, remove,
    };
});
