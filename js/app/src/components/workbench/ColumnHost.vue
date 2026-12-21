<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { FileWarning, FolderOpen, ListTree, Plus } from "@lucide/vue";
import { useRouter } from "vue-router";
import WorkbenchColumn from "./WorkbenchColumn.vue";
import ColumnStub from "./ColumnStub.vue";
import { COLUMN_META } from "./columns";
import { useToursStore } from "@/stores/tours";
import type { TourId } from "@/lib/tour/tours";
import SidebarRailButton from "@/components/sidebar/SidebarRailButton.vue";
import SourcesBrowser from "@/components/sources/SourcesBrowser.vue";
import SourcesActions from "@/components/sources/SourcesActions.vue";
import { Button, TooltipButton } from "@/components/ui/button";
// The columns load their contents on demand, so a tab that outlived a
// deployment finds their chunks renamed. Loaded through the helper, that
// fetches the page again instead of leaving an empty column behind.
import { defineDeployAwareAsyncComponent } from "@/lib/staleBundle";

// A citation is opened by the plugin that owns what it points at, in the same
// column — same place on the screen, whoever renders it. Reports included:
// since the reader moved into the PDF plugin there is no other kind of viewer
// in this column, and nothing here imports a decoder for any format.
const ItemViewer = defineDeployAwareAsyncComponent(
    () => import("@/components/plugins/ItemViewer.vue"),
);
const PluginViewer = defineDeployAwareAsyncComponent(
    () => import("@/components/plugins/PluginViewer.vue"),
);
// The agent chat drags in the remark/rehype markdown pipeline — its own chunk,
// downloaded only when the agent column first opens.
const AgentChat = defineDeployAwareAsyncComponent(
    () => import("@/components/agent/AgentChat.vue"),
);
// The swarm column (2026-09-26): the running research of a swarm, beside the
// chat — loaded on first open, like the chats.
const SwarmColumn = defineDeployAwareAsyncComponent(
    () => import("@/components/swarm/SwarmColumn.vue"));
import { useWorkbenchStore, type ColumnId } from "@/stores/workbench";
import { useSwarmStore } from "@/stores/swarm";
import type { FileNode } from "@/stores/projects";
import { useViewerStore } from "@/stores/viewer";
import { useSourcesStore } from "@/stores/sources";
import { factLine } from "@/lib/facts";
import { loadDocInfo, type DocInfo } from "@/lib/reportFile";
import { useAgent } from "@/composables/useAgent";
import { useWorkbenchSurface } from "@/plugins/workbenchSurface";

const props = defineProps<{ id: ColumnId }>();

const { t } = useI18n();
const workbench = useWorkbenchStore();
const viewer = useViewerStore();
const sources = useSourcesStore();
const agent = useAgent();
const swarmStore = useSwarmStore();

/** Whether this column's conversation is producing right now — the header
 *  mark pulses on it (the agent's mark while the research runs, the swarm's
 *  while its workers run).
 *  One answer for all of them, because a reader with several columns open
 *  asks the same question of each: which of you is running. */
const busy = computed(() => {
    if (props.id === "agent") return agent.streaming.value;
    if (props.id === "swarm") return swarmStore.running;
    return false;
});

/** The empty state of a column: what is missing, and what fills it. */
const emptyTitle = computed(() => t(`columns.${props.id}.empty.title`));
const emptyHint = computed(() => t(`columns.${props.id}.empty.hint`));
const emptyIcon = computed(() => COLUMN_META[props.id].icon);

/**
 * The SUBJECT of this column — the first line of its header.
 *
 * Every column names what it is holding, not which kind of column it is: the
 * conversation by its title, the open file by its name, the holdings by which of their two lists is showing.
 * The kind is what the icon beside it says, and it said it already.
 *
 * `undefined` keeps the static column name, which is the right answer for the
 * holdings (they are the holdings) and for a column with nothing open yet.
 */
const columnTitle = computed<string | undefined>(() => {
    switch (props.id) {
        case "sources":
            // "Bestand" vs "Quellen dieser Antwort" — the two lists this column
            // shows, named where its neighbours name theirs.
            return sources.effectiveMode === "sources"
                ? t("columns.sources.cited")
                : undefined;
        case "agent":
            // A saved conversation has a title (generated from the first
            // question); a fresh one says so rather than repeating the icon.
            return agent.chatTitle.value || t("columns.agent.fresh");
        case "document":
            return viewer.target?.file ?? viewer.fileTarget?.name ?? undefined;
    }
    return undefined;
});

/** What the holdings list is holding: the count that came back, at the level it
 *  was counted. Both halves come from the list itself (see the store). In
 *  sources mode it is the list's own structure — documents, the places in
 *  them, and how many of the documents the person attached. */
const holdingsSubtitle = computed<string | undefined>(() => {
    if (sources.effectiveMode === "sources") {
        const docs = sources.groups.length;
        const places = sources.agentSources.length;
        const given = sources.promptSources.length;
        if (!docs) return undefined;
        const parts = [t("columns.sources.documents", { n: docs }, docs)];
        if (places) parts.push(t("columns.sources.places", { n: places }, places));
        if (given) parts.push(t("columns.sources.given", { n: given }, given));
        return parts.join(" · ");
    }
    const listing = sources.listing;
    if (!listing) return undefined;
    // A listing row is a project (`list_documents`), so is what it counts.
    const key = listing.docLevel ? "columns.sources.projects" : "columns.sources.hits";
    return t(key, { n: listing.count }, listing.count);
});

/** A collapsed citations list remains visible as a count on its rail. It is
 *  deliberately the output count, not the attached-input count: the badge
 *  answers how many places support the current answer. */
const sourcesRailCount = computed<number | undefined>(() => {
    if (props.id !== "sources" || sources.effectiveMode !== "sources") return undefined;
    return sources.agentSources.length || undefined;
});
const sourcesRailLabel = computed<string | undefined>(() => {
    const count = sourcesRailCount.value;
    if (!count) return undefined;
    return `${t("columns.sources.cited")} — ${t("columns.sources.citedCount", { count }, count)}`;
});

/** A collapsed swarm column keeps saying how many workers run, on its rail:
 *  the one number that says whether there is anything to come back to. */
const swarmRailCount = computed<number | undefined>(() => {
    if (props.id !== "swarm" || !swarmStore.running) return undefined;
    return swarmStore.runningWorkers || undefined;
});
const swarmRailLabel = computed<string | undefined>(() => {
    const count = swarmRailCount.value;
    if (!count) return undefined;
    return t("columns.swarm.railLabel", { count }, count);
});
const railCount = computed(() => sourcesRailCount.value ?? swarmRailCount.value);
const railLabel = computed(() => sourcesRailLabel.value ?? swarmRailLabel.value);

/** What the swarm column holds: how many directions are under way, or how
 *  the swarm ended and what it brought. */
const swarmSubtitle = computed<string | undefined>(() => {
    const swarm = swarmStore.swarm;
    if (!swarm) return t("columns.swarm.none");
    const sources = t("agent.swarm.sources", { count: swarmStore.findCount }, swarmStore.findCount);
    switch (swarm.status) {
        case "waiting":
            return t("columns.swarm.waiting");
        case "active":
        case "finishing": {
            const running = swarmStore.runningWorkers;
            const line = t("columns.swarm.running", { count: running }, running);
            return swarm.status === "finishing" ? `${t("columns.swarm.finishing")} · ${line}` : line;
        }
        case "done":
            return t("columns.swarm.merged", { sources });
        default:
            return `${t("columns.swarm.interrupted")} · ${sources}`;
    }
});

const pdfSubtitle = computed(() => {
    if (props.id !== "document") return undefined;
    // What a PLUGIN's viewer says it is showing wins over the report metadata:
    // it is about the open PLACE rather than about the file, which is what a
    // header above an open document is for. The built-in reader reports the
    // same thing by way of its scroll position; a plugin's viewer had no way
    // to say anything at all, so this line used to show the file and nothing
    // else however deep into it a person had navigated.
    const at = viewer.showing?.label;
    if (at) {
        // A viewer labels a place as "<file>, S. n" — the form a quote chip
        // needs, where the file is not in sight. Under a header whose title is
        // that file, the file was said twice on two lines; only the place
        // stays here.
        const name = viewer.target?.file ?? viewer.fileTarget?.name;
        return name && at.startsWith(`${name}, `) ? at.slice(name.length + 2) : at;
    }
    const info = viewer.docInfo;
    if (!info) return undefined;
    // The facts this corpus declares NAME a report, in its own order and its
    // own words. It was four of the MPA's picked here, one of them prefixed
    // with "MPA " in a string — a header that says nothing on any other
    // archive's corpus.
    return factLine(info.facts) || undefined;
});

/**
 * The STATE line under the subject — what this column is holding right now.
 *
 * Left empty rather than filled with a restatement of the title: a second line
 * that says the same thing as the first is a line of noise on every column at
 * once. The agent's says what it is doing while it works, and what it is the
 * rest of the time — a conversation that reads "Agent" over "Agent" says
 * nothing twice.
 */
const columnSubtitle = computed<string | undefined>(() => {
    switch (props.id) {
        case "sources":
            return holdingsSubtitle.value;
        case "agent":
            return agent.streaming.value
                ? t("columns.agent.working")
                : t("columns.agent.local");
        case "swarm":
            return swarmSubtitle.value;
        case "document":
            return pdfSubtitle.value;
    }
    return undefined;
});

/** What this column can do for whichever viewer is drawn in it. */
const workbenchSurface = useWorkbenchSurface();

/**
 * The open REPORT as a file a viewer can be given.
 *
 * A citation names a report by filename — that is what it has always named and
 * what the agent writes — and everything that opens one needs the id, because
 * the one door to a byte is `/api/content/{id}`. `/api/doc` resolves the two,
 * and the store fetches it for the header anyway.
 *
 * Which costs one round trip before the reader starts on the first open of a
 * document, where the built-in reader used to start on the filename alone. The
 * answer is cached per filename, so it is the first open only — and the price
 * of the alternative is every surface that can open a report carrying an id it
 * mostly does not have.
 */
const citedFile = computed(() => {
    const info = viewer.docInfo;
    if (!info) return null;
    return { id: info.id, name: info.filename,
             mediaType: info.content_type, version: info.content_version };
});

/** The same thing in the shape the tree hands over, for the viewer that takes
 *  a file rather than a cited item. */
const reportNode = computed(() => {
    const file = citedFile.value;
    if (!file || !viewer.target) return null;
    return { id: file.id, name: file.name, filename: file.name,
             content_type: file.mediaType, content_version: file.version,
             is_folder: false } as unknown as FileNode;
});

/**
 * Where the open file sits, for "reveal in file tree" (2026-10-30): its
 * project and the folders above it, from `/api/doc` — the cited report's
 * answer is in the store already, a file opened from a tree is asked by id.
 * A chat upload has no project, and no button.
 */
const openFileInfo = ref<DocInfo | null>(null);
watch(
    () => props.id === "document"
        ? (viewer.fileTarget?.id ?? (viewer.target ? viewer.docInfo?.id : undefined))
        : undefined,
    async (fileId) => {
        openFileInfo.value = null;
        if (fileId == null) return;
        try {
            const info = await loadDocInfo("", fileId);
            if (info?.id === fileId) openFileInfo.value = info;
        } catch {
            // Nothing to reveal while the file cannot be looked up.
        }
    },
    { immediate: true },
);
const canRevealInTree = computed(() => openFileInfo.value?.project_id != null);

/**
 * The same file on its project's page, for whoever administers the project
 * (2026-11-03): the global admin and the admins of its group, the people the
 * project page is there for. Everybody else is not offered a page they have
 * no business on — `can_manage` is the server's answer, not a guess.
 */
const router = useRouter();
const canOpenProject = computed(() =>
    openFileInfo.value?.project_id != null && openFileInfo.value.can_manage === true);
function openInProject() {
    const info = openFileInfo.value;
    if (!info || info.project_id == null) return;
    void router.push({ name: "projects",
                       query: { project: String(info.project_id), file: String(info.id) } });
}
function revealInTree() {
    const info = openFileInfo.value;
    if (!info || info.project_id == null) return;
    sources.revealInTree({
        fileId: info.id,
        projectId: info.project_id,
        projectName: info.project_name,
        ancestors: info.ancestors,
    });
}

// Start a fresh agent chat; from the collapsed strip, expand the column first.
function newAgentChat() {
    workbench.expandColumn("agent");
    agent.newChat();
}

/**
 * The action is offered only when there is a conversation for it to drop.
 * On an empty column it starts what is already on screen: the click does
 * nothing, and a button that does nothing reads as one that is broken.
 */
const canStartNewChat = computed(() => props.id === "agent" && agent.hasMessages.value);
/**
 * Which tour a column introduces itself with, the first time it opens.
 *
 * Here rather than inside each component: this is the one place that knows a
 * column has just come into existence, and "the column is on screen" is
 * exactly the trigger these want. The holdings are not in the
 * list — that column is open from the first paint, so its tour waits for
 * somebody to reach for the search. Nor is the agent: its chat is loaded on
 * demand and starts its own, once its composer is really there.
 */
const COLUMN_TOURS: Partial<Record<ColumnId, TourId>> = {
    document: "document",
};

const tours = useToursStore();
onMounted(() => {
    const tour = COLUMN_TOURS[props.id];
    if (tour) void nextTick(() => tours.request(tour));
});

</script>

<template>
    <WorkbenchColumn
        :id="id"
        :title-override="columnTitle"
        :subtitle="columnSubtitle"
        :busy="busy"
        :collapsed-badge="railCount"
        :collapsed-badge-label="railLabel"
    >
        <!-- Expanded header actions (the PDF search lives among the viewer's
             own controls, not here). -->
        <template #actions>
            <SourcesActions v-if="id === 'sources'" />
            <TooltipButton
                v-if="canRevealInTree"
                variant="ghost"
                size="icon-sm"
                :tooltip="t('columns.document.revealInTree')"
                side="bottom"
                data-reveal-in-tree
                @click="revealInTree"
            >
                <ListTree class="size-4" />
            </TooltipButton>
            <TooltipButton
                v-if="canOpenProject"
                variant="ghost"
                size="icon-sm"
                :tooltip="t('columns.document.openInProject')"
                side="bottom"
                data-open-in-project
                @click="openInProject"
            >
                <FolderOpen class="size-4" />
            </TooltipButton>
            <TooltipButton
                v-if="canStartNewChat"
                variant="ghost"
                size="icon-sm"
                :tooltip="t('actions.newChat')"
                side="bottom"
                @click="agent.newChat()"
            >
                <Plus class="size-4" />
            </TooltipButton>
        </template>

        <!-- Collapsed vertical action subset (expands the column on use) -->
        <template #collapsed-actions>
            <SidebarRailButton
                v-if="canStartNewChat"
                :tooltip="t('actions.newChat')"
                @click="newAgentChat"
            >
                <Plus />
            </SidebarRailButton>
        </template>

        <SourcesBrowser v-if="id === 'sources'" />
        <AgentChat v-else-if="id === 'agent'" />
        <!-- The swarm column draws the swarm the store holds; without one the
             empty state below says what fills it. -->
        <SwarmColumn v-else-if="id === 'swarm' && swarmStore.step" />
        <ItemViewer
            v-else-if="id === 'document' && viewer.pluginTarget && citedFile"
            :item="viewer.pluginTarget"
            :file="citedFile"
            :surface="workbenchSurface"
        />
        <!-- A file of a project's tree: whoever claims its media type draws it,
             and the empty state says so where nobody does. -->
        <PluginViewer
            v-else-if="id === 'document' && viewer.fileTarget"
            :file="viewer.fileTarget"
            :surface="workbenchSurface"
        />
        <!-- A report opened without a citation into a particular part. Same
             component, same plugin: what used to be the built-in reader is now
             whoever claims `application/pdf`. -->
        <PluginViewer
            v-else-if="id === 'document' && reportNode"
            :file="reportNode"
            :surface="workbenchSurface"
        />
        <!-- A target whose file could not be looked up. Three honest states
             instead of the empty one, which claims nothing was opened: still
             asking; the index does not know it; the backend could not be
             reached (a rollout, a dropped connection) — with the way back. -->
        <div
            v-else-if="id === 'document' && viewer.target && viewer.docLookup === 'unreachable'"
            class="flex h-full flex-col items-center justify-center gap-3 px-6 text-center"
            data-document-unreachable
        >
            <FileWarning class="size-6 text-muted-foreground/50" aria-hidden="true" />
            <p class="text-sm font-medium text-muted-foreground">
                {{ t("columns.document.unreachable.title") }}
            </p>
            <p class="max-w-[26rem] text-xs leading-relaxed text-muted-foreground/80">
                {{ t("columns.document.unreachable.hint") }}
            </p>
            <Button size="sm" variant="outline" @click="viewer.retryMeta()">
                {{ t("columns.document.unreachable.retry") }}
            </Button>
        </div>
        <ColumnStub
            v-else-if="id === 'document' && viewer.target && viewer.docLookup === 'unknown'"
            :icon="emptyIcon"
            :title="t('columns.document.unknown.title')"
            :hint="t('columns.document.unknown.hint')"
        />
        <ColumnStub
            v-else-if="id === 'document' && viewer.target"
            :icon="emptyIcon"
            :title="t('columns.document.loading')"
        />
        <ColumnStub v-else :icon="emptyIcon" :title="emptyTitle" :hint="emptyHint" />
    </WorkbenchColumn>
</template>
