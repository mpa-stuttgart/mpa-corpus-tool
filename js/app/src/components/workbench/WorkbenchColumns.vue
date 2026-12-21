<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { useEventListener, useResizeObserver } from "@vueuse/core";
import ColumnHost from "./ColumnHost.vue";
import { createLayoutStorage } from "./layoutStorage";
import { holdClicked } from "@/lib/holdClicked";
import { COLUMNS_SAVE_ID_PREFIX } from "@/lib/storageKeys";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { useToursStore } from "@/stores/tours";
import { useWorkbenchStore, type ColumnId } from "@/stores/workbench";
import { useAgent } from "@/composables/useAgent";

/**
 * The 1–3 column research workbench (sources / agent / pdf). Route component for
 * `home` (`/`), `agent` (`/agent`) and `chat` (`/chat/:id`) — all three share
 * this instance, so navigating between them never remounts the columns.
 *
 * It keeps the agent column, the active chat and the URL in sync both ways:
 * opening the (empty) agent column addresses `/agent` so it can be bookmarked as
 * a direct link to the agent; `/chat/:id` loads that stored thread into the
 * column, and once a conversation is saved (its id appears) the URL becomes
 * `/chat/:id`. The default page (`/`) is a fresh workbench with the agent column
 * closed — arriving there resets a loaded chat.
 */

/** Minimum comfortable width (px) for an expanded column. Drives auto-collapse.
 *  320 let three columns share a laptop window at chat-unusable widths — a
 *  transcript needs room for a paragraph, not a sliver (2026-09-01). Below
 *  capacity the store collapses by KEEP_PREFERENCE, so it is the sources that
 *  yield to their rail, never the conversation pair. */
const MIN_COLUMN_WIDTH = 440;

/** How narrow a column may be DRAGGED (px) and still stand. The splitter
 *  speaks percent, so this is turned into a share of the group's width
 *  (minSize below): a fixed 15 % was 190 px on a laptop and 380 px on a wide
 *  screen, and the same drag stopped at a different place every time.
 *
 *  Dragged past half of it, the column FOLDS to its rail (2026-09-28) — on
 *  release, not under the pointer: dragging back out before letting go keeps
 *  it. Between half and the whole of it, the drag stops at the floor. */
const MIN_DRAG_WIDTH = 280;

/** Width of a collapsed column's icon rail plus its groove (w-12 + gap-1.5). */
const RAIL_WIDTH = 54;

/** The grab zone around a handle (px each side), wider than the 6 px groove.
 *  One object, not a literal in the template: the splitter re-registers a
 *  handle whenever this prop changes identity, and a fresh object on every
 *  render dropped the drag after its first step. */
const HANDLE_HIT_AREA = { fine: 8, coarse: 16 };

const { t } = useI18n();

/** Opening weights: beside the agent, the holdings start NARROW — the
 *  research is what the page is for, and the list is one drag away from any
 *  width. Only for that exact pair; every other combination splits evenly.
 *
 *  ALWAYS a number, never undefined: a panel that joins an existing group
 *  without a default is registered at size 0, which is below its minimum, so
 *  reka fires `collapse` on the very mount — a freshly opened column
 *  collapsed to its rail in the same tick and the opening looked like
 *  nothing at all (found in the second live review round, 2026-09-01). */
function defaultSize(id: string, ids: readonly string[]): number {
    if (ids.length === 2 && ids.includes("sources") && ids.includes("agent")) {
        return id === "sources" ? 32 : 68;
    }
    // The swarm beside its chat and the holdings (2026-09-26): the two
    // working columns share the room the pair above gives the chat, and
    // the list stays the narrow one it is beside the agent alone.
    if (ids.length === 3 && ids.includes("sources") && ids.includes("agent")
        && ids.includes("swarm")) {
        return id === "sources" ? 24 : 38;
    }
    return 100 / ids.length;
}
const workbench = useWorkbenchStore();
const tours = useToursStore();

/** The drag floor of a panel, as the percent the splitter wants: the pixel
 *  floor over the group's share of the region. Capped so every panel of the
 *  group can sit at its floor at once — otherwise the constraints could not be
 *  met and the splitter would ignore them. */
function minSize(ids: readonly string[]): number {
    const rails = workbench.openColumns.length - workbench.expandedColumns.length;
    const expanded = Math.max(1, workbench.expandedColumns.length);
    const free = Math.max(1, regionWidth.value - rails * RAIL_WIDTH);
    const groupWidth = (free * ids.length) / expanded;
    const pct = (MIN_DRAG_WIDTH / groupWidth) * 100;
    return Math.min(Math.max(pct, 10), 100 / ids.length - 1);
}

/** Widths are remembered per combination of columns, in this browser: the
 *  list dragged wide beside the chat is wide again after a reload, and wide
 *  again the next time the chat opens beside it. A layout with a folded panel
 *  is never kept (layoutStorage) — restored, it would fold that column again
 *  the moment it is opened. */
const layoutStorage = createLayoutStorage();

// --- Folding by dragging ------------------------------------------------------

/** A handle is being dragged. A panel that collapses meanwhile is only
 *  MARKED; the column folds when the pointer lets go. Folding under the
 *  pointer unmounted the group mid-drag (the column vanishing under the hand
 *  was the complaint of 2026-09-26), and it would take away the way back. */
const dragging = ref(false);
const foldPending = new Set<ColumnId>();

function onPanelCollapse(id: ColumnId) {
    if (dragging.value) foldPending.add(id);
    else workbench.collapseColumn(id);
}

function onPanelExpand(id: ColumnId) {
    foldPending.delete(id);
}

function onHandleDragging(active: boolean) {
    dragging.value = active;
    if (active) return;
    for (const id of [...foldPending]) workbench.collapseColumn(id);
    foldPending.clear();
}

// The panels, by column, for the double-click reset on a handle.
type PanelHandle = { resize: (size: number) => void };
const panels = new Map<ColumnId, PanelHandle>();
function bindPanel(id: ColumnId, el: unknown) {
    if (el) panels.set(id, el as PanelHandle);
    else panels.delete(id);
}

/** Double-click on a handle: the group goes back to its opening widths —
 *  the one way out of a layout dragged into a corner, without hunting for
 *  the exact spot the columns started from. Left to right, each resize
 *  hands its difference to the next panel, so the last one lands by itself. */
function resetGroup(ids: readonly ColumnId[]) {
    for (const id of ids.slice(0, -1)) {
        panels.get(id)?.resize(defaultSize(id, ids));
    }
}

// The welcome tour, once per browser. Here and not in the rail: the rail is on
// every route, and half of what the tour points at — the holdings column, the
// place the file opens in — only exists on the workbench. `nextTick` so the
// columns are painted before the tour looks for them.
onMounted(() => void nextTick(() => tours.request("welcome")));
const route = useRoute();
const router = useRouter();
const agent = useAgent();

// Split the open columns into ordered segments: maximal runs of expanded
// columns become resizable groups; collapsed columns become fixed icon rails.
//
// A group is keyed by its PLACE among the groups (`group-0`, `group-1`), never
// by the columns in it. Keyed by its ids, a group became a new group the
// moment a column joined it: opening a document beside the holdings and the
// chat tore down both and built them again — the list refetched behind
// skeletons, an opened project folded shut, the scroll position went to the
// top and the transcript jumped to its end (2026-11-06). The splitter takes a
// panel joining or leaving in its stride (each has a default size, see
// defaultSize) and looks the widths of the new combination up itself.
type Segment =
    | { type: "rail"; id: ColumnId; key: string }
    | { type: "group"; ids: ColumnId[]; key: string };

const segments = computed<Segment[]>(() => {
    const segs: Segment[] = [];
    let run: ColumnId[] = [];
    let groups = 0;
    const flush = () => {
        if (run.length) {
            segs.push({ type: "group", ids: run, key: `group-${groups++}` });
            run = [];
        }
    };
    for (const id of workbench.openColumns) {
        if (workbench.columns[id].collapsed) {
            flush();
            segs.push({ type: "rail", id, key: `rail-${id}` });
        } else {
            run.push(id);
        }
    }
    flush();
    return segs;
});

/** Whether this browser remembers widths for exactly these columns side by
 *  side — the splitter's own key inside the group's entry: the panel ids,
 *  sorted (reka `getPanelKey`). */
function remembered(ids: readonly ColumnId[]): boolean {
    const raw = layoutStorage.getItem(`${COLUMNS_SAVE_ID_PREFIX}${ids.join("-")}`);
    if (!raw) return false;
    try {
        const key = [...ids].sort((a, b) => a.localeCompare(b)).join(",");
        return !!(JSON.parse(raw) as Record<string, unknown>)[key];
    } catch {
        return false;
    }
}

// A column joined or left a group that stays mounted (see Segment). The
// splitter looks up remembered widths for the new combination itself; with
// none it falls back to the panels' default sizes — but the panels that were
// already there still hold the defaults of the OLD combination, and the
// newcomer got squeezed (sources 32 + agent 68 + document 33, normalised: the
// reader opened at a quarter of the width). So without remembered widths the
// group is put to its opening widths, the ones it had when it was rebuilt.
watch(
    () => segments.value.flatMap((seg) => (seg.type === "group" ? [seg.ids.join("-")] : [])),
    (now, before) => {
        now.forEach((key, i) => {
            const was = before?.[i];
            if (was === undefined || was === key) return;
            const ids = key.split("-") as ColumnId[];
            if (remembered(ids)) return;
            void nextTick(() => requestAnimationFrame(() => resetGroup(ids)));
        });
    },
);

// Responsive: keep at most as many expanded columns as comfortably fit.
const region = ref<HTMLElement | null>(null);
const maxColumns = ref(3);
const regionWidth = ref(1280);

useResizeObserver(region, (entries) => {
    const width = entries[0]?.contentRect.width ?? 0;
    if (width > 0) regionWidth.value = width;
    maxColumns.value = Math.max(1, Math.floor(width / MIN_COLUMN_WIDTH));
});

watch(
    [maxColumns, () => workbench.expandedColumns.length],
    () => workbench.ensureFit(maxColumns.value),
    { immediate: true },
);

// Remember which column the user is working in, so column-scoped shortcuts
// (Ctrl/Cmd+F) target the right one. Focus covers keyboard/tab moves; pointerdown
// covers clicks into non-focusable areas like the rendered PDF pages.
function markActiveColumn(e: Event) {
    const el = (e.target as HTMLElement | null)?.closest("[data-column]");
    const id = (el as HTMLElement | undefined)?.dataset.column as ColumnId | undefined;
    if (id) workbench.setActiveColumn(id);
}
useEventListener(region, "focusin", markActiveColumn);
useEventListener(region, "pointerdown", markActiveColumn, { capture: true });

// What was clicked stays in view when the click opens a column and its own
// column narrows under it (lib/holdClicked).
let releaseHold: (() => void) | null = null;
onMounted(() => {
    if (region.value) releaseHold = holdClicked(region.value);
});
onBeforeUnmount(() => releaseHold?.());

// --- Chat <-> URL sync ----------------------------------------------------

/** The `:id` route param as a string ("" on the default page). */
function routeChatId(): string {
    return typeof route.params.id === "string" ? route.params.id : "";
}

// URL → state: load the addressed chat, or reset to a fresh workbench on `/`.
watch(
    () => route.params.id,
    async (raw) => {
        const id = typeof raw === "string" ? raw : "";
        if (id) {
            if (id !== agent.chatId.value) {
                const ok = await agent.loadChat(id);
                if (!ok) void router.replace({ name: "home", query: route.query }); // unknown / not signed in
            }
        } else if (agent.chatId.value) {
            agent.newChat(); // arrived at the default page — drop the loaded chat
        }
    },
    { immediate: true },
);

// URL → state: `/agent` is a direct link to the agent — open its column (a fresh
// research, no chat loaded). Handled here rather than by the id watcher above so
// a cold load / shared link opens the column even with no chat.
watch(
    () => route.name,
    (name) => {
        if (name === "agent") workbench.openColumn("agent");
    },
    { immediate: true },
);

// URL → state: a search link (`?q=`) is a request for the holdings. They start
// open, but a narrow window folds them to their rail — a search link claims
// them, or the search would run unseen.
if (typeof route.query.q === "string" && route.query.q.trim()) {
    workbench.expandColumn("sources");
}

// State → URL: a saved chat (loaded or freshly persisted) addresses itself; a
// reset (new chat) drops back to `/agent` while its column stays open, else `/`.
//
// Every push below carries `route.query` along. The three routes share this
// component and the search column stays mounted across them, but `?q=` is
// read back off the URL (useSearchUrl): a push that named only the route
// dropped the query, and the list — fifty hits somebody had just quoted a
// passage out of — emptied itself the moment the agent column opened.
watch(
    () => agent.chatId.value,
    (id) => {
        if (id) {
            if (id !== routeChatId()) {
                void router.push({ name: "chat", params: { id }, query: route.query });
            }
        } else if (route.name === "chat") {
            void router.push({
                name: workbench.columns.agent.open ? "agent" : "home",
                query: route.query,
            });
        }
    },
);

// State → URL: reflect an open (chat-less) agent column as `/agent`, so it is a
// shareable direct link; closing it drops back to `/`.
//
// Closing is NOT conditional on there being no chat, and that was the bug: the
// guard deferred to the chat watcher above, which only fires when the ID
// CHANGES — and closing a column does not change it. So a conversation whose
// column had been shut went on being addressed at `/chat/<id>`, and the one
// address in the tool that says what is on the screen was naming a column that
// was not there.
//
// Closing the column therefore closes the conversation with it. That is not an
// extra decision: `/` already MEANS no chat loaded (the id watcher above drops
// it on arrival), and the brand mark in the rail has always done exactly this.
// Reopening from the rail starts a fresh research; a signed-in reader finds the
// old one under the history button.
watch(
    () => workbench.columns.agent.open,
    (open) => {
        if (!open) {
            if (route.name !== "home") {
                void router.push({ name: "home", query: route.query });
            }
            return;
        }
        // An open column with a chat in it is addressed by the chat watcher.
        if (agent.chatId.value) return;
        if (route.name !== "agent") {
            void router.push({ name: "agent", query: route.query });
        }
    },
);
</script>

<template>
    <!-- Every column is a sheet (.sheet) lying on the shell's desk, and the
         groove of desk between two sheets plus each sheet's own edge is what
         separates them — no border is drawn between columns (see index.css).
         The frame around the whole region belongs to the shell (Workbench),
         not here: it is the same inset on every route.
         data-column-reflow opens for a moment after a column is dismissed
         (store), letting the surviving panels transition into the freed width
         (index.css) — outside it, dragging the handles stays immediate. -->
    <div
        ref="region"
        data-workbench-region
        class="relative flex h-full min-w-0 gap-1.5"
        :data-column-reflow="workbench.reflowing ? '' : undefined"
    >
        <!-- The research view names itself only through its columns, so its
             top-level heading is for screen readers alone. Every other route
             carries a visible h1 of its own; this is the one that had none. -->
        <h1 class="sr-only">{{ t("rail.brand") }}</h1>

        <template
            v-for="segment in segments"
            :key="segment.key"
        >
            <!-- Collapsed column: ColumnHost renders WorkbenchColumn's icon rail -->
            <ColumnHost v-if="segment.type === 'rail'" :id="segment.id" />

            <!-- Run of expanded columns: one resizable group. -->
            <ResizablePanelGroup
                v-else
                direction="horizontal"
                class="min-w-0 flex-1"
                :style="{ flexGrow: segment.ids.length }"
                :auto-save-id="`${COLUMNS_SAVE_ID_PREFIX}${segment.ids.join('-')}`"
                :storage="layoutStorage"
            >
                <template v-for="(id, i) in segment.ids" :key="id">
                    <!-- A drag makes a column narrow down to MIN_DRAG_WIDTH;
                         past half of that it folds to its rail, once the
                         pointer lets go (onHandleDragging). The collapse is
                         to 0 in the splitter and to the rail in the store. -->
                    <ResizablePanel
                        :id="id"
                        :ref="(el) => bindPanel(id, el)"
                        :order="i"
                        :min-size="minSize(segment.ids)"
                        :default-size="defaultSize(id, segment.ids)"
                        collapsible
                        :collapsed-size="0"
                        class="min-w-0"
                        @collapse="onPanelCollapse(id)"
                        @expand="onPanelExpand(id)"
                    >
                        <ColumnHost :id="id" />
                    </ResizablePanel>
                    <!-- Inside a group the handle IS the groove: transparent in
                         every state (the hover cue is the capsule the handle
                         draws itself), so the desk shows through at the same
                         width as the gaps between segments. The grab zone is
                         wider than the groove (hitAreaMargins): a 6 px target
                         between two sheets had to be aimed at. -->
                    <ResizableHandle
                        v-if="i < segment.ids.length - 1"
                        with-handle
                        :hit-area-margins="HANDLE_HIT_AREA"
                        :aria-label="t('columns.resizeHandle')"
                        :hint="t('columns.resizeHandle')"
                        class="w-1.5 bg-transparent data-[state=hover]:bg-transparent
                               data-[state=drag]:bg-transparent"
                        @dblclick="resetGroup(segment.ids)"
                        @dragging="onHandleDragging"
                    />
                </template>
            </ResizablePanelGroup>
        </template>
    </div>
</template>
