<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import SourceGroup from "@/components/sources/SourceGroup.vue";
import { setDocDragData } from "@/lib/dragDoc";
import { groupSources, type AgentSource, type CitedGroup } from "@/stores/sources";
import { useSwarmStore } from "@/stores/swarm";
import { useViewerStore } from "@/stores/viewer";
import { useWorkbenchStore } from "@/stores/workbench";

/**
 * What the swarm found, as the sources list of an answer (2026-10-15): the
 * same documents with their places under them the sources column shows
 * beside an answer (SourceGroup), numbered as the column numbers the finds —
 * the answer's numbers once the swarm is merged. A place opens through the
 * viewer's one door, and the column stays beside the document.
 */
const { t } = useI18n();
const store = useSwarmStore();
const viewer = useViewerStore();
const workbench = useWorkbenchStore();

const groups = computed<CitedGroup[]>(() => groupSources(store.sources, []));
const openFile = computed(() =>
    workbench.columns.document.open ? (viewer.target?.file ?? null) : null);
const selectedNo = computed(() => {
    const file = openFile.value;
    if (!file) return null;
    return store.sources.find((s) => s.file === file && viewer.showingItem(s))?.no ?? null;
});

function openPlace(source: AgentSource) {
    store.openCited(source);
}
function openGroup(group: CitedGroup) {
    const first = group.places[0];
    if (first) openPlace(first);
}
function dragGroup(event: DragEvent, group: CitedGroup) {
    setDocDragData(event, { file: group.file, title: group.title });
}
function dragPlace(event: DragEvent, source: AgentSource) {
    setDocDragData(event, { file: source.file, title: source.title });
}
</script>

<template>
    <div class="min-h-0 flex-1 overflow-y-auto" data-swarm-sources :aria-label="t('agent.swarm.column.ledgerAria')">
        <p v-if="!groups.length" class="px-3 py-3 text-xs text-muted-foreground" data-swarm-sources-empty>
            {{ t("agent.swarm.column.ledgerEmpty") }}
        </p>
        <SourceGroup
            v-for="(group, index) in groups"
            :key="group.key"
            :group="group"
            :selected-no="selectedNo"
            :open-file="openFile"
            :divider="index < groups.length - 1"
            :start-open="groups.length === 1"
            @open="openGroup(group)"
            @open-place="openPlace"
            @drag-start="dragGroup($event, group)"
            @drag-place="dragPlace"
        />
    </div>
</template>
