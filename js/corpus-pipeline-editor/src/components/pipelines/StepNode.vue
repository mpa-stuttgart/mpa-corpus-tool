<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { Handle, Position } from "@vue-flow/core";
import { TooltipHint } from "../../ui/tooltip";
import {
    AlertTriangle, Boxes, Braces, Camera, Combine, Cpu, Eye, FileText,
    GitBranch, PauseCircle, ScanText, Sigma, UserCheck,
} from "@lucide/vue";
import {
    clockOf, doneText, etaParts, itemHangs, soleInput as soleInputOf,
    type NodeJam, type RunSched, type RunSlice, type StepStats,
} from "../../lib/runs";
import { contentTypeName, contentTypeUnit } from "../../lib/contentTypes";
import { declaredNames, isInherited, shortName } from "../../lib/aspects";
import { madeBy } from "./ports";
import { useNodeLabel } from "../../lib/useNodeLabel";
import { usePipelineStore } from "../../stores/pipelines";
import type { NodeProgress, NodeTypeSpec } from "../../stores/pipelines";

/**
 * One step on the canvas. Renders the same in both modes — the editor and the
 * live operation view use one component, so what you build is what you watch.
 *
 * The node shows what an engineer needs to judge it at a glance: the model it
 * spends, how far it has got, and how many items are still open. The outcome
 * ports are individual anchors on the right edge, labelled with the user's own
 * words — that is what makes a branch visible as a branch instead of as a
 * setting hidden in a dialog.
 *
 * The runs page passes `stats` and gets an extra line of operating figures
 * (rate, remaining time, errors); the editor passes none and stays untouched.
 * `spec` is read only for the unit badge and the input handle, so any object
 * carrying those two fields will do — the runs payload has no full spec.
 *
 * It also passes `sched` and, for the one step in flight, `slice`. That is the
 * batching on the card: either the slice being worked off right now (17 of 32,
 * with the bar filling as items commit) or the step's place in the queue and,
 * if it is out of the running, the reason — a step with work that never starts
 * is otherwise the most confusing thing this page can show.
 */
const props = defineProps<{
    id: string;
    data: {
        kind: string;
        label: string | null;
        /** WHAT this step works on, resolved: `mpa/page`, `pdf/figure`. The
         *  kind's `input_type` is a FACET for half the catalogue — `*item`,
         *  `*described` — which names a question and not a thing, and the
         *  badge printed it verbatim. */
        itemType?: string;
        /** Read for the unit badge, the input handle and the name of the
         *  `out` port — `group` and `output_type` are what says whether this
         *  step makes something new and what it is. The runs payload fills
         *  them from the kind catalogue like it fills `writes`. */
        spec: (Pick<NodeTypeSpec, "input_type" | "inputs">
            & Partial<Pick<NodeTypeSpec, "writes" | "group" | "output_type">>)
            | undefined;
        ports: string[];
        model: string | null;
        progress: NodeProgress | undefined;
        /** The count of this step failed (runs page): said on the card, so a
         *  failure does not read as a count that is only slow. */
        countError?: string | null;
        edgeCounts: Record<string, number>;
        selected: boolean;
        /** On the artefact path of whatever is selected — this card's items
         *  are the selected card's items, or made them. */
        onPath?: boolean;
        /** This step has a stored result for the ITEM open in the sidebar —
         *  one of the steps listed beside it. */
        traced?: boolean;
        /** …and it is the one whose output is being read there. */
        focused?: boolean;
        running: boolean;
        stats?: StepStats;
        sched?: RunSched | null;
        slice?: RunSlice | null;
        jam?: NodeJam | null;
        /** Deliberate endpoint: a text version the projection does not pick. */
        fallback?: boolean;
        /** Empty because a step ABOVE this one failed, naming that step.
         *  Distinct from waiting for upstream, which is identical in the
         *  counters and calls for the opposite action. */
        blockedBy?: string | null;
        /** Places this step computes something nobody reads — from
         *  `graph.warnings`, rendered as one mark per node. */
        warnings?: { code: string; detail: Record<string, unknown>; severity?: "error" }[];
        /** What `validate` found wrong with THIS step (`graph.problem_nodes`)
         *  — the reason the graph cannot be saved into a run or started. */
        problems?: string[];
        /** Items waiting for a PERSON in this step (runs view only). */
        reviewsPending?: number;
        /** Which ASPECTS keep this step alive for a file, from the server
         *  (`mpa_corpus.aspects`). `null` means nothing gates it: it runs for
         *  every file whatever anybody chooses. Computed there and not here —
         *  it is an inference over the whole graph, and two answers to "does
         *  this run" is the ambiguity this codebase keeps removing. */
        gate?: string[] | null;
        /** What this node DECLARES, which is not the same fact as its gate: a
         *  declaration is editable, an inherited gate is the graph's
         *  conclusion. Drawn apart, or clearing an inherited value on this card
         *  would appear to do nothing. */
        declaredAspects?: string[] | Record<string, string[]> | null;
        /** What the aspect picker above the canvas makes of this node right now
         *  — `undefined` while nothing is ticked, which is the ordinary state and
         *  draws exactly as it always did. */
        aspectState?: "runs" | "off" | "always";
    };
}>();

const { t, te, locale } = useI18n();

/** Something about this step would fail: a problem the graph is refused for, or
 *  a model the orchestrator cannot serve. One red border for both — the card is
 *  where a person looks first, and a sentence in the banner over forty cards
 *  named a node id and left the finding to them. */
const failing = computed(() =>
    (props.data.problems?.length ?? 0) > 0
    || (props.data.warnings ?? []).some((w) => w.severity === "error"));

/** The aspects this card ITSELF names, for the chip row. An inherited gate is
 *  drawn differently below, because it is not this card's to edit. */
const declaredAspects = computed(() => declaredNames(props.data.declaredAspects));
/** True where the gate came from a consumer rather than from this node. */
const inheritedAspects = computed(
    () => isInherited(props.data.declaredAspects, props.data.gate)
        ? (props.data.gate ?? [])
        : [],
);
const store = usePipelineStore();
const { kindLabel, kindDescription, stepTitle } = useNodeLabel();

const ICONS: Record<string, unknown> = {
    "source.documents": Boxes,
    "store.item": FileText,
    "route.rule": GitBranch,
    "vision.structure": Camera,
    "vision.describe": Eye,
    "llm.extract": Braces,
    "llm.classify": GitBranch,
    "llm.review": Cpu,
    "llm.crosscheck": Cpu,
    "merge": Combine,
    "human.review": UserCheck,
    "layout.route": GitBranch,
    "layout.native": FileText,
    "layout.paddle": ScanText,
    "text.compose": Combine,
    "docgraph.link": GitBranch,
    "docgraph.assemble": Boxes,
    "embed.evidence": Sigma,
    "embed.visual": Camera,
};

const icon = computed(() => ICONS[props.data.kind] ?? Boxes);

/** The step's name in its graph, unique there (`lib/stepTitles`) — the
 *  same string the slot strip and the run list print. */
const title = computed(
    () => stepTitle({ node_id: props.id, kind: props.data.kind, label: props.data.label }),
);

/** An outcome's name.
 *
 *  `out` is the port every kind has, and "weiter" is what it used to say on
 *  eleven of the nineteen cards of the standard graph — a word that names the
 *  direction and not the thing. What comes out is declared (`madeBy`), so the
 *  port says it: pages, a text, the attributes of a report. Items name
 *  themselves through their type, which is the only way a contributed type
 *  gets a word here at all. Where a kind makes nothing new — a router, a
 *  gate, a projection — the generic word stands. */
function portLabel(port: string): string {
    if (port === "out") {
        const made = madeBy(props.data.spec);
        const type = made?.type ? store.byContentType[made.type] : undefined;
        if (type) return contentTypeUnit(type, locale.value, made!.type);
        if (made && te(`pipeline.port.made.${made.what}`)) {
            return t(`pipeline.port.made.${made.what}`);
        }
    }
    const key = `pipeline.port.${port}`;
    return te(key) ? t(key) : port;
}

/** A warning's placeholders, with the port among them named the way the card
 *  names it. Both port warnings carry a raw id (`text`, `has_graphics`) and a
 *  message that reads it back to a person — untranslated, that is the one word
 *  in the sentence they cannot find on the drawing. Which namespace it comes
 *  from is decided the same way the card decides: an in-port if this kind
 *  declares one by that name, an outcome otherwise. */
function warningDetail(
    detail: Record<string, unknown> | undefined,
): Record<string, unknown> {
    const port = detail?.port;
    if (typeof port !== "string") return detail ?? {};
    return {
        ...detail,
        port: inPorts.value.includes(port) ? inPortLabel(port) : portLabel(port),
    };
}

/** An IN-port's name. Its own namespace, because a port name means one thing
 *  leaving a node and another arriving at one: `text` is a router's outcome
 *  ("has text") and a projection's input (the readings), and the catalogue
 *  cannot hold one string for both. */
function inPortLabel(port: string): string {
    const key = `pipeline.port.in.${port}`;
    return te(key) ? t(key) : port;
}

/** How many items left through this outcome. Zero for a port nothing has taken
 *  — which is the normal state of the error port and must not look like a
 *  finding. */
function portCount(port: string): number {
    return props.data.edgeCounts[`${props.id}:${port}`] ?? 0;
}

/** The in-ports worth DRAWING, and it is none unless the kind has more than
 *  one. Every consuming kind but the metadata step reads a single input, and a
 *  labelled band on all of them would spend a row of every card saying the
 *  only thing that could be said. With two, the label is the whole point: it
 *  is what tells the items apart from the item text of them, which the canvas
 *  used to say with a dashed stroke and a rule nobody could read off the
 *  picture. */
const inPorts = computed(() => {
    const declared = props.data.spec?.inputs ?? [];
    return declared.length > 1 ? declared : [];
});

/** The name of the single anchor, where a kind has exactly one input.
 *
 *  It is NOT drawn — one input needs no label — but it must still be CALLED
 *  what the graph calls it. An edge names the port it lands on (`text` at a
 *  projection), and vue-flow resolves that against the ids the card registered:
 *  a nameless anchor answers to nothing, so the edge falls back to the node's
 *  default target position and is drawn into the top of the card, pointing at
 *  no anchor at all. Invisible while the anchor happened to sit where that
 *  fallback lands. */
const soleInput = computed(() => soleInputOf(props.data.spec?.inputs));

/** The writes worth a badge: what a person needs to find the three or four
 *  nodes a corpus actually reads from. A `derived` write is the normal case —
 *  every model step has one — and badging all of them would say nothing. */
const publishes = computed(() => {
    const writes = props.data.spec?.writes ?? [];
    const shown = writes.filter((w) => w.tier !== "derived");
    return shown.length ? shown : null;
});

const percent = computed(() => {
    const p = props.data.progress;
    if (!p || !p.total) return null;
    return Math.min(100, Math.round((p.done / p.total) * 100));
});

// The type names itself (see lib/contentTypes): a plugin's type has to render
// under its own name, and the editor has no translation for one.
const unitLabel = computed(() => {
    // The RESOLVED type first: a facet names a question the topology answers,
    // and `*described` on a card names nothing a person can look for. The
    // declaration is the fallback, for a payload written before it carried
    // the answer.
    const id = props.data.itemType || props.data.spec?.input_type;
    return id ? contentTypeName(store.byContentType[id], locale.value, id) : "";
});

const rateText = computed(() => {
    const r = props.data.stats?.ratePerMin;
    return r != null ? t("runs.node.rate", { n: r.toLocaleString(locale.value) }) : null;
});

const stateText = computed(() => {
    const s = props.data.stats;
    if (!s) return null;
    // "Waiting for upstream" and "upstream failed" look identical from the
    // counters — both are an empty step — and they call for opposite actions.
    if (props.data.blockedBy) {
        return t("runs.node.blocked", { step: props.data.blockedBy });
    }
    if (s.state === "waiting") return t("runs.node.waiting");
    if (s.state === "done") return doneText(t, s.errors);
    const p = etaParts(s.etaS, locale.value);
    return p ? t(`runs.node.eta.${p.unit}`, { v: p.value }) : null;
});

/* --- batching ---------------------------------------------------------------
 *
 * One line, and it says the one thing that matters for this step right now:
 * the slice it is working off, or where it stands in the queue, or why it is
 * not in the queue at all.
 */
const slicePercent = computed(() => {
    const s = props.data.slice;
    if (!s || !s.size) return null;
    return Math.min(100, Math.round((s.done / s.size) * 100));
});

/** The item in the model right now: report, page, and how long it has been
 *  there once that becomes worth saying. */
const itemStuck = computed(() => {
    const item = props.data.slice?.item;
    return Boolean(item && itemHangs(item.since_s, props.data.stats?.ratePerMin ?? null));
});

const itemText = computed(() => {
    const item = props.data.slice?.item;
    if (!item?.filename) return null;
    const where = item.place
        ? t("runs.item.at", { file: item.filename, place: item.place })
        : item.filename;
    if (itemStuck.value) {
        return t("runs.item.stuck", { where, v: Math.round(item.since_s / 60) });
    }
    return item.since_s >= 20
        ? t("runs.item.since", { where, v: Math.round(item.since_s) })
        : where;
});

const schedText = computed(() => {
    const s = props.data.sched;
    if (!s || props.data.slice) return null;
    if (s.reason) {
        // The cold-start guard needs its two numbers to be an explanation
        // rather than a label — in the short form that fits a card; the panel
        // spells it out.
        if (s.reason === "cold_below_min_batch") {
            return t("runs.node.cold", {
                n: s.pending.toLocaleString(locale.value),
                min: s.min_batch.toLocaleString(locale.value),
            });
        }
        // The message the step threw does not fit a card, so the card carries
        // the fact and the wait; the panel beside it carries the message.
        if (s.reason === "step_failing") {
            const left = Math.max(0, (s.retry_at ?? 0) * 1000 - Date.now());
            return t("runs.node.failing", {
                v: Math.max(1, Math.ceil(left / 60000)),
            });
        }
        // A plugin that broke off is an outage, not a defect of the step: the
        // card says whose and since when, so half an hour of it does not read
        // as "temporarily".
        if (s.reason === "service_restarting" && s.since) {
            const at = clockOf(s.since, locale.value);
            return s.plugin
                ? t("runs.node.pluginDown", { plugin: s.plugin, at })
                : t("runs.node.serviceDown", { at });
        }
        return te(`runs.wait.${s.reason}`) ? t(`runs.wait.${s.reason}`) : s.reason;
    }
    // Runnable, and it has thrown before: the hold has run out but the streak
    // has not, so the scheduler ranks it behind every healthy step. Said on the
    // card because otherwise a step that is being kept out of the way by a
    // permanent backlog looks exactly like one taking its turn — the reason it
    // is at the back would only be visible in the moment it is held.
    if (s.failures) {
        return t("runs.node.demoted", { rank: s.rank ?? 1, n: s.failures });
    }
    return t("runs.node.queued", { rank: s.rank ?? 1, batch: s.batch });
});
</script>

<template>
    <!-- How wide a card is, is decided by what it SAYS it is, never by what it
         happens to be doing this second. Between a floor (w-56, the width every
         node had) and a ceiling it takes the width of its own content, so a
         kind whose name plus unit badge needs 250 px gets 250 px instead of
         spilling its badge past its own border — which is what a fixed 224
         did, because `truncate` does not shrink a flex or grid item whose
         min-width is `auto`.

         The ceiling is what keeps a graph of forty readable; at it, the
         min-w-0 on every single-line row makes `truncate` bite again.

         What must NOT size a card is anything from a RUN — the item in flight,
         the schedule, the counters, a warning's prose. Those carry `w-0
         min-w-full`: nothing to an intrinsic width, the full track once there
         is one. Otherwise the same node is one width in the editor and another
         on the runs page, and breathes while it works. -->
    <!-- `onPath`: this card holds the selected card's items, or made them. A
         border and no ring — the ring says "this is the one you picked", and a
         path of six cards all wearing it would say nothing.

         `traced` is the same grammar in the other hue: these are the steps
         that said something about the ITEM open in the sidebar. Amber and not
         blue, because blue already answers a different question on this canvas
         (which step did you pick, and where do its items come from), and the
         two are on screen at once. `focused` is the ring inside that set — the
         one step whose output is being read — so the pair reads the way
         selected/onPath does.

         Rings before borders, both hues before either: a ring says "this one",
         a border says "this belongs with it", and a card can honestly be both
         at once — the step a result is read under is selected AND traced.

         `aspectState === "off"` sets a card aside while somebody is choosing
         aspects above the canvas: this step would not run for a file asking for
         exactly that. Opacity and not a colour, because every colour here
         already answers a different question and a sixth hue would answer none
         of them clearly.

         `always` is deliberately neither dimmed nor highlighted — it runs, the
         way `runs` does. What marks it out is the COUNT in the picker, because
         "this costs the same whatever you choose" is a fact about the graph and
         not about any one card. -->
    <div
        class="w-max min-w-56 max-w-80 rounded-[10px] border bg-card text-card-foreground"
        :class="[
            data.focused ? 'border-accent-amber ring-1 ring-accent-amber' : '',
            !data.focused && data.selected
                ? 'border-accent-blue ring-1 ring-accent-blue' : '',
            !data.focused && !data.selected && data.traced
                ? 'border-accent-amber/60' : '',
            !data.focused && !data.selected && !data.traced && data.onPath
                ? 'border-accent-blue/60' : '',
            !data.focused && !data.selected && !data.traced && !data.onPath
                && failing ? 'border-destructive ring-1 ring-destructive/40' : '',
            !data.focused && !data.selected && !data.traced && !data.onPath
                && !failing ? 'border-border' : '',
            data.running ? 'pipeline-node-running' : '',
            data.aspectState === 'off' ? 'opacity-40' : '',
        ]"
    >
        <!-- One anonymous anchor for the ordinary kind: a connection may be
             dropped anywhere on the card and means the only thing it can.
             It sits at the HEAD, level with the title, and not at half the
             card's height — inputs enter at the top edge, the way the labelled
             band does on a kind that has several, so a reader never has to look
             for where a line will land. A card grows downwards with its model,
             its badges and its outcomes; an anchor pinned to the middle of it
             moves with all of that, and the line coming in has to dive for a
             reason the graph never states.

             The wrapper is what `top: 50%` measures against, so it is the
             header's middle and not the card's. The anchor stays OUT of the
             tooltip trigger below: starting a connection would otherwise also
             open the step's explainer over the card being wired. -->
        <div class="relative">
            <Handle
                v-if="soleInput"
                :id="soleInput"
                type="target"
                :position="Position.Left"
            />
        <!-- A step that holds work up says so in its own head: red once the
             pile is finally failed (that one needs a person), a pause sign
             while the step simply cannot run. The ring stays reserved for what
             the machine is DOING, so the two signals never fight.

             The header also carries the step's explainer — what this kind
             DOES, with an example, on hover on any card. -->
        <TooltipHint :text="kindDescription(data.kind)" side="right" align="start">
        <!-- The radius is the card's minus its 1 px border: the header is the
             only band with a background of its own, and a square block behind a
             rounded frame leaks its colour into both top corners. Clipping the
             card instead is not an option — a handle sits half outside the
             node, and `overflow-hidden` would cut every anchor in half. -->
        <header
            class="flex items-center gap-1.5 rounded-t-[9px] border-b px-2.5 py-1.5"
            :class="data.jam?.severe ? 'bg-destructive/10' : ''"
        >
            <component :is="icon" class="size-4 shrink-0 text-muted-foreground" />
            <span class="min-w-0 flex-1 truncate text-xs font-semibold">{{ title }}</span>
            <TooltipHint
                v-if="data.jam?.severe"
                :text="t('runs.jam.stuck', { n: data.jam.count })"
            >
                <span class="flex shrink-0">
                    <AlertTriangle class="size-3.5 text-destructive" />
                </span>
            </TooltipHint>
            <TooltipHint v-else-if="data.jam?.blocked" :text="t('runs.jam.blocked')">
                <span class="flex shrink-0">
                    <PauseCircle class="size-3.5 text-muted-foreground" />
                </span>
            </TooltipHint>
            <TooltipHint v-if="data.running" :text="t('pipeline.node.running')">
                <span class="size-1.5 shrink-0 rounded-full bg-accent-blue" />
            </TooltipHint>
            <!-- Decided by the machine, nobody has looked. Amber, the colour
                 the backlog badge in the header already uses: on this canvas
                 blue means the machine is moving, and a queue waiting for a
                 person is exactly what it is not. It shows BESIDE a running
                 step rather than instead of it — a review step really does
                 run now, and leaving its queue invisible while it works would
                 hide the one thing on it that needs somebody. -->
            <TooltipHint
                v-if="data.reviewsPending"
                :text="t('runs.review.backlog', { n: data.reviewsPending })"
            >
                <span class="size-1.5 shrink-0 rounded-full bg-accent-amber" />
            </TooltipHint>
        </header>
        </TooltipHint>
        </div>

        <!-- Named inputs: one anchor each, labelled, in the band under the
             header — the mirror of the outcome band at the foot, and for the
             same reason. A projection reads two different things and which
             edge is which decides what gets published; drawn as one anchor,
             the graph could not say it and neither could the person wiring
             it. Same anatomy as the outcome rows: the anchor lives INSIDE its
             own row so `left: 0` is the card's edge and `top: 50%` the middle
             of this label. -->
        <div v-if="inPorts.length" class="border-b py-1">
            <TooltipHint
                v-for="port in inPorts"
                :key="port"
                :text="te(`pipeline.port.hint.${port}`)
                    ? t(`pipeline.port.hint.${port}`) : ''"
            >
                <div
                    class="relative flex items-center gap-1 px-2.5 py-px text-[11px]
                           text-muted-foreground"
                >
                    <Handle :id="port" type="target" :position="Position.Left" />
                    <span class="min-w-0 truncate">{{ inPortLabel(port) }}</span>
                </div>
            </TooltipHint>
        </div>

        <div class="grid grid-cols-[minmax(0,1fr)] gap-1 px-2.5 py-1.5">
            <div class="flex items-center gap-1 text-[11px] text-muted-foreground">
                <span class="min-w-0 truncate">{{ kindLabel(data.kind) }}</span>
                <!-- muted-on-muted lands at 3.7:1, under the 4.5:1 this size
                     needs; the badge keeps its restraint at 70 % foreground. -->
                <span class="ml-auto shrink-0 rounded-[6px] bg-muted px-1.5 py-px text-foreground/70">
                    {{ unitLabel }}
                </span>
            </div>

            <TooltipHint v-if="data.model" :text="data.model">
                <div class="truncate rounded-[6px] bg-primary/10 px-1.5 py-0.5 text-[11px] font-medium text-primary">
                    {{ data.model }}
                </div>
            </TooltipHint>

            <!-- A branch that simply ends reads as something forgotten. This
                 says it ends ON PURPOSE: the version is stored as reference
                 and fallback; projection and embedding read another one. -->
            <TooltipHint v-if="data.fallback" :text="t('pipeline.fallbackHint')">
                <div class="truncate rounded-[6px] bg-muted px-1.5 py-0.5 text-[11px] text-foreground/70">
                    {{ t("pipeline.fallbackBadge") }}
                </div>
            </TooltipHint>

            <!-- What this step is analysed FOR. Two rows in one, and the
                 difference between them is load-bearing: a chip this node
                 DECLARED is something a person set here and can clear here, and
                 a chip it INHERITED is the graph's own conclusion about which
                 ends it feeds. Drawn alike, clearing the second would look like
                 a button that does nothing.

                 A node with neither gets no row at all: it runs for every file,
                 and a chip saying so on every card would be noise on the
                 majority of a graph. -->
            <div
                v-if="declaredAspects.length || inheritedAspects.length"
                class="flex flex-wrap gap-1"
            >
                <TooltipHint
                    v-for="a in declaredAspects"
                    :key="`d-${a}`"
                    :text="t('pipeline.aspects.declared', { aspect: a })"
                >
                    <span
                        class="min-w-0 truncate rounded-[6px] bg-accent-amber/10 px-1.5
                               py-0.5 text-[11px] text-accent-amber-ink"
                    >{{ shortName(a) }}</span>
                </TooltipHint>
                <TooltipHint
                    v-for="a in inheritedAspects"
                    :key="`i-${a}`"
                    :text="t('pipeline.aspects.inherited', { aspect: a })"
                >
                    <span
                        class="min-w-0 truncate rounded-[6px] border border-dashed
                               border-accent-amber/50 px-1.5 py-0.5 text-[11px]
                               text-foreground/60"
                    >{{ shortName(a) }}</span>
                </TooltipHint>
            </div>

            <!-- What this step LEAVES BEHIND, and who may read it. The palette
                 section cannot say this: `graphics.detect` sits under
                 "Erkennung" and writes crops, blobs and a search index. In the
                 accent, so the three or four nodes a corpus actually reads from
                 are findable on a graph of forty; which of them is the
                 publication step is a distinction for the tooltip, not for a
                 second colour. -->
            <div v-if="publishes" class="flex flex-wrap gap-1">
                <TooltipHint
                    v-for="w in publishes"
                    :key="w.what"
                    :text="t(`pipeline.writes.${w.tier}`)"
                >
                    <span
                        class="min-w-0 truncate rounded-[6px] bg-accent-blue/15 px-1.5
                               py-0.5 text-[11px] text-accent-blue-ink"
                    >
                        {{ t("pipeline.writes.title") }}: {{ t(`pipeline.writes.${w.what}`) }}
                    </span>
                </TooltipHint>
            </div>

            <!-- What is wrong with this step, on this step. Red, like the
                 run's own error below: it is why the graph is refused. -->
            <div
                v-for="(message, i) in data.problems ?? []"
                :key="`p${i}`"
                data-node-problem
                class="flex w-0 min-w-full items-start gap-1 rounded-[6px] bg-destructive/10
                       px-1.5 py-0.5 text-[11px] text-destructive"
            >
                <AlertTriangle class="mt-px size-3 shrink-0" />
                <span class="min-w-0 break-words">{{ message }}</span>
            </div>

            <!-- Where the graph computes something nobody reads — amber, the
                 step works and its result has no reader. Or where the step
                 would FAIL although the graph is sound (a model the orchestrator
                 cannot serve) — red, without refusing the graph. -->
            <div
                v-for="(w, i) in data.warnings ?? []"
                :key="i"
                class="flex w-0 min-w-full items-start gap-1 rounded-[6px] px-1.5 py-0.5 text-[11px]"
                :class="w.severity === 'error'
                    ? 'bg-destructive/10 text-destructive'
                    : 'bg-accent-amber/10 text-accent-amber-ink'"
                :data-node-warning="w.severity ?? 'waste'"
            >
                <AlertTriangle class="mt-px size-3 shrink-0" />
                <span class="min-w-0">
                    {{ t(`pipeline.warning.${w.code}`, warningDetail(w.detail)) }}
                </span>
            </div>

            <template v-if="percent !== null">
                <!-- The bar of the step being computed takes the accent, so on
                     a large graph the eye finds the working step first. -->
                <span class="h-1 overflow-hidden rounded-full bg-muted">
                    <span
                        class="block h-full rounded-full"
                        :class="data.running ? 'bg-accent-blue' : 'bg-primary/70'"
                        :style="{ width: percent + '%' }"
                    />
                </span>
                <div
                    class="flex w-0 min-w-full items-baseline gap-1 text-[11px] tabular-nums
                           text-muted-foreground"
                >
                    <span>{{ data.progress?.done }} / {{ data.progress?.total }}</span>
                    <span v-if="data.progress?.pending" class="ml-auto text-foreground/80">
                        {{ t("pipeline.node.pending", { n: data.progress.pending }) }}
                    </span>
                </div>
            </template>

            <TooltipHint v-if="data.countError" :text="data.countError" align="start">
                <div
                    class="flex w-0 min-w-full items-center gap-1 text-[11px] text-destructive"
                    data-count-error
                >
                    <AlertTriangle class="size-3 shrink-0" />
                    <span class="min-w-0 truncate">{{ t("runs.node.countFailed") }}</span>
                </div>
            </TooltipHint>

            <!-- The step's error is delivered with the progress payload; a
                 card that stays visually calm about it hides the one thing
                 the person came to see. -->
            <div
                v-if="data.progress?.error"
                class="flex w-0 min-w-full items-start gap-1 rounded-[4px]
                       bg-destructive/10 px-1.5 py-1 text-[11px] text-destructive"
            >
                <AlertTriangle class="mt-px size-3 shrink-0" />
                <span class="min-w-0">{{ data.progress.error }}</span>
            </div>

            <!-- Operating figures, only on the runs page (the editor passes no
                 stats). Rate and remaining time answer "where are we in this
                 step"; errors stay visible instead of hiding in a tooltip. -->
            <div
                v-if="data.stats && (rateText || stateText)"
                class="flex w-0 min-w-full items-baseline gap-1 text-[11px] tabular-nums
                       text-muted-foreground"
            >
                <span v-if="rateText">{{ rateText }}</span>
                <span v-if="rateText && stateText">&#183;</span>
                <span v-if="stateText">{{ stateText }}</span>
            </div>

            <!-- Trouble gets its own line: it must not push the rate out of the
                 card, and it is what a reader looks for. -->
            <div
                v-if="data.stats && (data.stats.errors || data.stats.retrying)"
                class="flex w-0 min-w-full items-baseline gap-1 text-[11px] tabular-nums"
            >
                <!-- Stumbled, but still in the queue: the warning before it
                     turns into a failure nobody asked for. -->
                <TooltipHint v-if="data.stats.retrying" :text="t('runs.node.retryingHint')">
                    <span class="text-muted-foreground">
                        {{ t("runs.node.retrying", { n: data.stats.retrying }) }}
                    </span>
                </TooltipHint>
                <!-- The error count is a way in, not a verdict: the step panel
                     lists what failed and puts it back into the queue. -->
                <TooltipHint v-if="data.stats.errors" :text="t('runs.node.errorsHint')">
                    <span class="ml-auto text-destructive underline decoration-dotted underline-offset-2">
                        {{ t("runs.node.errors", { n: data.stats.errors }) }}
                    </span>
                </TooltipHint>
            </div>

            <!-- The batch in flight: the slice, filling as items commit. Its
                 own bar, because it is a different quantity from the totals
                 above — 17 of 32, not 2166 of 13131. -->
            <div
                v-if="data.slice"
                class="grid w-0 min-w-full grid-cols-[minmax(0,1fr)] gap-1 rounded-[6px]
                       bg-accent-blue/10 px-1.5 py-1"
            >
                <div class="flex items-baseline gap-1 text-[11px] tabular-nums text-accent-blue-ink">
                    <span class="font-medium">
                        {{ t("runs.node.slice", { done: data.slice.done, size: data.slice.size }) }}
                    </span>
                    <span class="ml-auto">{{ t("runs.node.batch", { n: data.slice.batch }) }}</span>
                </div>
                <span class="h-1 overflow-hidden rounded-full bg-accent-blue/20">
                    <span
                        class="block h-full rounded-full bg-accent-blue"
                        :style="{ width: (slicePercent ?? 0) + '%' }"
                    />
                </span>
                <!-- WHAT is on the table this second. On a step that takes
                     twenty seconds per figure this is the difference between
                     "it is working" and "it is working on report X, page 7" —
                     and when one item takes far longer than the step's own
                     pace, this is where it says so. -->
                <TooltipHint v-if="itemText" :text="itemText">
                    <div
                        class="truncate text-[11px]"
                        :class="itemStuck ? 'text-destructive' : 'text-accent-blue'"
                    >
                        {{ itemText }}
                    </div>
                </TooltipHint>
            </div>

            <!-- Not in flight: where it stands, or why it does not stand
                 anywhere. -->
            <TooltipHint v-else-if="schedText" :text="schedText">
                <div
                    class="w-0 min-w-full truncate text-[11px] tabular-nums"
                    :class="data.sched?.reason ? 'text-muted-foreground' : 'text-foreground/80'"
                >
                    {{ schedText }}
                </div>
            </TooltipHint>
        </div>

        <!-- Outcome ports: one anchor each, labelled. A branch has to be
             legible as a branch.

             The anchor sits INSIDE its own row, which carries the horizontal
             padding instead of the section around it. A handle is positioned
             absolutely, so its row is what it measures against: `right: 0` is
             then the node's edge and `top: 50%` the middle of this label — the
             connection leaves exactly where its name is. Hung off the section
             instead, every anchor measures against the whole node and they end
             up spread over the header and the progress bar. -->
        <div v-if="data.ports.length" class="border-t py-1">
            <!-- An outcome nothing has taken is not a finding. The error port
                 exists on almost every model step and is empty on almost every
                 one of them; painting it red regardless made every healthy
                 graph look like a wall of failures. It turns red when items
                 have actually left through it — and then the step panel says
                 which and offers them back to the queue. -->
            <TooltipHint
                v-for="port in data.ports"
                :key="port"
                :text="data.stats && port === 'error' && portCount(port)
                    ? t('runs.node.errorsHint')
                    : ''"
            >
            <div
                class="relative flex items-center justify-between gap-1 px-2.5 py-px text-[11px]"
                :class="port === 'error' && portCount(port)
                    ? 'text-destructive'
                    : 'text-muted-foreground'"
            >
                <span class="min-w-0 truncate">{{ portLabel(port) }}</span>
                <span v-if="portCount(port)" class="tabular-nums">
                    {{ portCount(port) }}
                </span>
                <Handle :id="port" type="source" :position="Position.Right" />
            </div>
            </TooltipHint>
        </div>
    </div>
</template>
