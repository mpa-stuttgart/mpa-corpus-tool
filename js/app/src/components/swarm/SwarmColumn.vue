<script setup lang="ts">
import { computed, provide, toRaw } from "vue";
import { useI18n } from "vue-i18n";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import AgentSwarmHead from "@/components/agent/AgentSwarmHead.vue";
import { useAgent } from "@/composables/useAgent";
import { useSwarmView } from "@/composables/useSwarmView";
import { OPENS_BESIDE } from "@/lib/opensBeside";
import { SWARM_CONTROL } from "@/lib/swarmControl";
import { useSwarmStore } from "@/stores/swarm";
import SwarmBoard from "./SwarmBoard.vue";
import SwarmSources from "./SwarmSources.vue";
import SwarmWorkerList from "./SwarmWorkerList.vue";
import SwarmWorkerView from "./SwarmWorkerView.vue";

/**
 * The swarm column (2026-09-26; its shape since 2026-10-15: "The
 * swarm UI needs to be aligned more with the regular UI of an agent" — "A
 * worker looks like the agent"). The chat stays the conversation; here the
 * workers of its swarm can be watched while they run, and read afterwards —
 * in the chat's own visual language. Nothing here steers them (2026-11-29):
 * the lead agent decides how many workers run and when they end; the person
 * sees which there are and what each does.
 *
 *   1. the HEAD: the question, how many workers, how many sources, the
 *      swarm's state (AgentSwarmHead);
 *   2. the WORKERS, one row each in the style of the chat's step rows
 *      (SwarmWorkerList): state icon, task, state in a word; a click shows
 *      it below;
 *   3. the WORK of the shown worker, drawn exactly like a turn of the chat
 *      (SwarmWorkerView: its steps, where it took stock, its answer with
 *      citation pills) — or the swarm's SOURCES, as the sources list of an
 *      answer (SwarmSources), or its BOARD, what the workers told each
 *      other (SwarmBoard).
 *
 * The column shows the swarm the store holds (`stores/swarm`): the chat's
 * own message.
 */
const { t } = useI18n();
const store = useSwarmStore();
const agent = useAgent();

const step = computed(() => store.step);
const view = useSwarmView(step);
provide(SWARM_CONTROL, { threadId: () => store.threadId });
// A find opened from the column keeps the column beside the document.
provide(OPENS_BESIDE, "swarm");

const workers = computed(() => store.workers);
const shown = computed(() => store.shownWorker);

/** The question the swarm answers: the user turn before its message. */
const question = computed(() => {
    const msg = store.message;
    if (!msg) return "";
    const list = agent.messages.value;
    const at = list.findIndex((m) => toRaw(m) === toRaw(msg));
    for (let i = at - 1; i >= 0; i--) {
        const m = list[i];
        if (m.role === "user") return m.text;
    }
    return "";
});
</script>

<template>
    <div class="motion-column-in-right flex h-full min-w-0 flex-col text-xs" data-swarm-column>
        <!-- 1. The head. -->
        <AgentSwarmHead class="shrink-0" :view="view" :question="question" />

        <!-- 2. The workers. -->
        <div v-if="workers.length" class="max-h-[35%] shrink-0 overflow-y-auto border-t border-border px-1 py-1">
            <SwarmWorkerList
                :workers="workers"
                :selected="shown?.index ?? null"
                @select="store.select"
            />
        </div>

        <!-- 3. The shown worker's work, the sources, or the board. -->
        <Tabs v-model="store.tab" class="min-h-0 flex-1 gap-0 border-t border-border">
            <div class="flex shrink-0 items-center gap-2 px-2 py-1">
                <TabsList class="h-7" :aria-label="t('agent.swarm.column.tabsAria')">
                    <TabsTrigger value="work" class="h-6 px-2 text-xs" data-swarm-tab-work>
                        {{ t("agent.swarm.column.work") }}
                    </TabsTrigger>
                    <TabsTrigger value="sources" class="h-6 px-2 text-xs" data-swarm-tab-sources>
                        {{ t("agent.swarm.column.ledger") }}
                        <span class="tabular-nums text-muted-foreground">{{ store.findCount }}</span>
                    </TabsTrigger>
                    <TabsTrigger value="board" class="h-6 px-2 text-xs" data-swarm-tab-board>
                        {{ t("agent.swarm.board.tab") }}
                        <span class="tabular-nums text-muted-foreground">{{ store.notes.length }}</span>
                    </TabsTrigger>
                </TabsList>
            </div>
            <TabsContent value="work" class="flex min-h-0 flex-1 flex-col">
                <SwarmWorkerView
                    v-if="shown"
                    class="min-h-0 flex-1"
                    :w="shown"
                    :numbers="store.numbers"
                />
                <p v-else class="px-3 py-3 text-muted-foreground">{{ t("agent.swarm.column.workEmpty") }}</p>
            </TabsContent>
            <TabsContent value="sources" class="flex min-h-0 flex-1 flex-col">
                <SwarmSources />
            </TabsContent>
            <TabsContent value="board" class="flex min-h-0 flex-1 flex-col">
                <SwarmBoard />
            </TabsContent>
        </Tabs>
    </div>
</template>
