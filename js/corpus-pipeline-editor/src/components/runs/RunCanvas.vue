<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import { useI18n } from "vue-i18n";
import { Panel, VueFlow, useVueFlow } from "@vue-flow/core";
import type { NodeChange } from "@vue-flow/core";
import { Background } from "@vue-flow/background";
import { MiniMap } from "@vue-flow/minimap";
import { Maximize, Minus, Plus, RotateCcw, Wand2 } from "@lucide/vue";
import { TooltipButton } from "../../ui/button";
import StepNode from "../pipelines/StepNode.vue";
import { usePipelineStore } from "../../stores/pipelines";
import RoutedEdge from "../pipelines/RoutedEdge.vue";
import { autoLayout } from "../pipelines/autolayout";
import type { PipelineNode } from "../../stores/pipelines";
import { runFlowEdges, runFlowNodes, type RunLayout, type RunsPipeline } from "../../lib/runs";

import "@vue-flow/core/dist/style.css";
import "@vue-flow/minimap/dist/style.css";
import "../pipelines/flow-theme.css";

/**
 * The pipeline at work — the editor's canvas, in the same hand: pan, zoom,
 * minimap, fit, auto-arrange, and a step opens on a click. Arranging is the
 * default: the graph opens in reading order, nobody has to press the wand
 * first; reset returns to the drawing the editor gave the pipeline.
 *
 * What it does NOT do is write. Steps cannot be wired, deleted or parameterised
 * here, and nothing this canvas does reaches the server: the arrangement made
 * with the arrange button (or by pushing a node aside) lives in this browser
 * for as long as the page is open. Watching is not editing — and most people on
 * this page have no write access to the graph at all.
 *
 * The local arrangement therefore has to survive the five-second poll, which
 * replaces the whole payload underneath it; that is what {@link RunLayout} is
 * for.
 */
const props = defineProps<{
    pipeline: RunsPipeline;
    selected: string | null;
    /** The sub-graph the result open in the sidebar came out of, or null while
     *  no result is open. Computed by the view, because the panel that lists
     *  those same steps is the one that fetched them. */
    traced?: { nodes: Set<string>; edges: Set<string> } | null;
    /** The traced step whose output is being read. */
    focus?: string | null;
}>();
const emit = defineEmits<{ (e: "select", nodeId: string | null): void }>();

const { t } = useI18n();

// One store per pipeline — the parent mounts this component with the pipeline
// id as its key, so switching pipelines never inherits the viewport of the one
// before.
const flowId = `run-canvas-${props.pipeline.id}`;
const { fitView, zoomIn, zoomOut, findNode, onNodesInitialized, viewport } =
    useVueFlow(flowId);

const busy = ref(false);
/** The viewer's own arrangement, or null while the server drawing stands. */
const layout = ref<RunLayout | null>(null);

/** Camera moves are eased, except for the person who asked for none. */
const reducedMotion = typeof window !== "undefined"
    && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
function settle(ms: number): number {
    return reducedMotion ? 0 : ms;
}

// Reading order is the default: arrange once the nodes are mounted and
// measured — tidy() feeds ELK the real boxes and port positions, so it must
// not run earlier. First initialisation only: after that the arrangement is
// the viewer's (a node pushed aside must not be tidied away on the next
// poll), and the reset button still returns to the editor's drawing.
let autoArranged = false;
onNodesInitialized(() => {
    if (autoArranged) return;
    autoArranged = true;
    void nextTick().then(() => tidy(true));
});

// The kind catalogue, for what a step WRITES and which text version the
// projection declines — both are per kind, and neither is in the run payload.
const catalogue = usePipelineStore();
const view = computed(() => ({
    layout: layout.value,
    selected: props.selected,
    traced: props.traced ?? null,
    focus: props.focus ?? null,
}));
const nodes = computed(() =>
    runFlowNodes(props.pipeline, view.value, catalogue.byKind));
const edges = computed(() => runFlowEdges(props.pipeline, view.value));

function onNodesChange(changes: NodeChange[]): void {
    for (const change of changes) {
        // A node pushed aside stays where it was put — for this browser. The
        // graph on the server keeps the drawing the editor gave it.
        if (change.type === "position" && change.position) {
            layout.value = {
                positions: {
                    ...(layout.value?.positions ?? positionsOf()),
                    [change.id]: { x: change.position.x, y: change.position.y },
                },
                routes: layout.value?.routes ?? {},
            };
        }
        if (change.type === "select" && change.selected) emit("select", change.id);
    }
}

/** The positions currently drawn, as the base of the first local edit. */
function positionsOf(): RunLayout["positions"] {
    const out: RunLayout["positions"] = {};
    for (const n of props.pipeline.nodes) out[n.node_id] = { x: n.pos_x, y: n.pos_y };
    return out;
}

/**
 * Put the graph into reading order — the editor's arrange button, on the view
 * side. Same layout engine (ELK, loaded on the press), same hints: measured
 * boxes and real port positions, so a five-outcome step is not laid out as if
 * it were a plain one.
 *
 * The result is kept locally. Watching a pipeline must never change what the
 * next person opens in the editor.
 *
 * `entering` marks the automatic arrange on open: the camera glides from the
 * mount viewport (0.75, closer than fit) out to the whole graph — the quiet
 * zoom-out that says "this is the run, here is all of it" instead of a hard
 * cut. A pressed wand settles faster; reduced motion cuts either way.
 */
async function tidy(entering = false): Promise<void> {
    busy.value = true;
    try {
        const asNodes: PipelineNode[] = props.pipeline.nodes.map((n) => ({
            node_id: n.node_id,
            kind: n.kind,
            label: n.label,
            params: {},
            pos_x: n.pos_x,
            pos_y: n.pos_y,
        }));
        const asEdges = props.pipeline.edges.map((e) => ({ ...e }));
        const ports = new Map(props.pipeline.nodes.map((n) => [n.node_id, n.ports]));
        const inputs = new Map(props.pipeline.nodes.map((n) => [n.node_id, n.inputs]));
        const laid = await autoLayout(asNodes, asEdges, {
            size: (id) => {
                const box = findNode(id)?.dimensions;
                return box?.width && box?.height ? { ...box } : undefined;
            },
            ports: (id) => ports.get(id) ?? [],
            inPorts: (id) => inputs.get(id) ?? [],
            portPos: (id, port, incoming) => {
                const bounds = findNode(id)?.handleBounds;
                const handle = incoming
                    ? (bounds?.target?.find((h) => h.id === port)
                       ?? bounds?.target?.[0])
                    : bounds?.source?.find((h) => h.id === port);
                return handle ? { x: handle.x, y: handle.y + handle.height / 2 } : undefined;
            },
        });
        const positions: RunLayout["positions"] = {};
        for (const n of laid.nodes) positions[n.node_id] = { x: n.pos_x, y: n.pos_y };
        const routes: RunLayout["routes"] = {};
        for (const e of laid.edges) {
            routes[`${e.from_node}:${e.from_port}->${e.to_node}`] = e.waypoints ?? [];
        }
        layout.value = { positions, routes };
        setTimeout(() => fitView({
            padding: 0.2, duration: settle(entering ? 500 : 300),
        }), 50);
    } finally {
        busy.value = false;
    }
}

/** Back to the drawing the pipeline itself carries. */
function resetLayout(): void {
    layout.value = null;
    setTimeout(() => fitView({ padding: 0.2, duration: settle(300) }), 50);
}
</script>

<template>
    <VueFlow
        :id="flowId"
        :style="{ '--pipeline-zoom': viewport.zoom }"
        :nodes="nodes"
        :edges="edges"
        :default-viewport="{ zoom: 0.75 }"
        :min-zoom="0.2"
        :max-zoom="2"
        :nodes-connectable="false"
        :edges-updatable="false"
        fit-view-on-init
        class="size-full bg-muted/30"
        @nodes-change="onNodesChange"
        @pane-click="emit('select', null)"
    >
        <template #node-step="nodeProps">
            <StepNode v-bind="nodeProps" />
        </template>
        <template #edge-routed="edgeProps">
            <RoutedEdge v-bind="edgeProps" />
        </template>
        <Background :gap="16" />
        <MiniMap pannable zoomable />

        <!-- The same control stack as the editor, in the same corner: arrange,
             zoom, fit. Whoever has used the editor already knows this canvas. -->
        <Panel position="bottom-left">
            <div class="flex flex-col overflow-hidden rounded-[10px] border bg-card">
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    class="rounded-none"
                    :tooltip="t('runs.controls.tidy')"
                    :disabled="busy"
                    @click="tidy()"
                >
                    <Wand2 />
                </TooltipButton>
                <TooltipButton
                    v-if="layout"
                    size="icon-sm"
                    variant="ghost"
                    class="rounded-none"
                    :tooltip="t('runs.controls.reset')"
                    @click="resetLayout"
                >
                    <RotateCcw />
                </TooltipButton>
                <div class="h-px bg-border" />
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    class="rounded-none"
                    :tooltip="t('pipeline.controls.zoomIn')"
                    @click="zoomIn({ duration: settle(150) })"
                >
                    <Plus />
                </TooltipButton>
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    class="rounded-none"
                    :tooltip="t('pipeline.controls.zoomOut')"
                    @click="zoomOut({ duration: settle(150) })"
                >
                    <Minus />
                </TooltipButton>
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    class="rounded-none"
                    :tooltip="t('pipeline.controls.fit')"
                    @click="fitView({ padding: 0.2, duration: settle(300) })"
                >
                    <Maximize />
                </TooltipButton>
            </div>
        </Panel>
    </VueFlow>
</template>
