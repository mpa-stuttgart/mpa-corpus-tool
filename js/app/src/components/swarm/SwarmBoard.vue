<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ArrowRight, StickyNote } from "@lucide/vue";
import type { NoteKind, SwarmNote } from "@/composables/useAgent";
import { noteRecipients } from "@/lib/swarmBoard";
import { useSwarmStore } from "@/stores/swarm";
import SwarmFindChip from "./SwarmFindChip.vue";

/**
 * The board of a swarm (2026-09-26): what the workers write for each other
 * while they run — one list, newest at the bottom, each note with who wrote
 * it, whom it is for, what it is, the places it names as chips that open,
 * and who has read it. Read, not written (2026-11-29): the person watches
 * the workers talk; the lead manages them.
 *
 * The board is the column's third tab beside the work and the sources: the
 * work says what a worker did, the sources what was found, the board what
 * the workers told each other — a plain list of messages (2026-10-15). A
 * swarm of one worker never has one, and the empty list says so.
 */
const { t, locale } = useI18n();
const store = useSwarmStore();

const notes = computed(() => store.notes);
const workers = computed(() => store.workers);

function sender(note: SwarmNote): string {
    return t("agent.swarm.board.worker", { n: note.from + 1 });
}
function recipient(note: SwarmNote): string {
    return note.to === null
        ? t("agent.swarm.board.toAll")
        : t("agent.swarm.board.toWorker", { n: note.to + 1 });
}
/** Who has taken the note: nobody yet, everyone it was for, or the names. */
function readers(note: SwarmNote): string {
    if (!note.readBy.length) return t("agent.swarm.board.unread");
    const expected = noteRecipients(note, workers.value);
    if (expected.length && expected.every((i) => note.readBy.includes(i))) {
        return t("agent.swarm.board.readAll");
    }
    const who = note.readBy.map((i) => t("agent.swarm.board.worker", { n: i + 1 })).join(", ");
    return t("agent.swarm.board.readBy", { who });
}
function clock(at: number): string {
    return new Date(at).toLocaleTimeString(locale.value, { hour: "2-digit", minute: "2-digit",
                                                           second: "2-digit" });
}

/** What a note is (2026-10-13): its pill's colour by kind — a
 *  contradiction in the warning red, an open question in amber, a finding
 *  quiet. */
const KIND_TONE: Record<NoteKind, string> = {
    finding: "bg-muted text-foreground/80",
    contradiction: "bg-destructive/10 text-destructive",
    open: "bg-accent-amber/15 text-accent-amber-ink",
};

/** What the empty list says: a swarm of one worker has no board. */
const emptyNote = computed(() =>
    store.swarm && workers.value.length < 2
        ? t("agent.swarm.board.closed") : t("agent.swarm.board.empty"));

// --- Following the tail --------------------------------------------------------
const list = ref<HTMLElement | null>(null);
const stuck = ref(true);
function onScroll() {
    const el = list.value;
    if (!el) return;
    stuck.value = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
}
function follow() {
    const el = list.value;
    if (el && stuck.value) el.scrollTop = el.scrollHeight;
}
onMounted(follow);
watch(() => notes.value.length, () => void nextTick(follow));
</script>

<template>
    <div class="flex min-h-0 flex-1 flex-col" data-swarm-board :aria-label="t('agent.swarm.board.aria')">
        <ol
            ref="list"
            class="min-h-0 flex-1 overflow-y-auto px-2 py-1.5 text-xs"
            @scroll.passive="onScroll"
        >
            <li v-if="!notes.length" class="py-2 text-muted-foreground" data-swarm-board-empty>
                {{ emptyNote }}
            </li>
            <li
                v-for="note in notes"
                :key="note.id"
                class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 py-1.5"
                data-board-note
                :data-note-id="note.id"
                :data-note-from="note.from"
                :data-note-to="note.to === null ? 'all' : note.to"
                :data-note-read="note.readBy.length"
            >
                <span class="flex h-5 items-center text-foreground" aria-hidden="true">
                    <StickyNote class="size-3.5" />
                </span>
                <div class="min-w-0">
                    <div class="flex flex-wrap items-baseline gap-x-1.5">
                        <span class="shrink-0 font-medium text-foreground" data-note-sender>
                            {{ sender(note) }}
                        </span>
                        <ArrowRight class="size-3 shrink-0 self-center text-muted-foreground" aria-hidden="true" />
                        <span class="shrink-0 text-muted-foreground" data-note-recipient>{{ recipient(note) }}</span>
                        <span v-if="note.step" class="shrink-0 tabular-nums text-muted-foreground">
                            · {{ t("agent.swarm.board.atStep", { n: note.step }) }}
                        </span>
                        <!-- What it is, and what it rests on (2026-10-13). -->
                        <span
                            class="inline-flex shrink-0 items-center rounded-[6px] px-1.5 py-px text-[10px] font-medium"
                            :class="KIND_TONE[note.kind]"
                            data-note-kind
                            :data-note-kind-value="note.kind"
                        >{{ t(`agent.swarm.board.kind.${note.kind}`) }}</span>
                        <span
                            v-if="note.basis"
                            class="shrink-0 text-[10px] text-muted-foreground"
                            data-note-basis
                            :data-note-basis-value="note.basis"
                        >{{ t(`agent.swarm.board.basis.${note.basis}`) }}</span>
                        <span class="ml-auto shrink-0 text-[10px] tabular-nums text-muted-foreground/70">
                            {{ clock(note.at) }}
                        </span>
                    </div>
                    <p v-if="note.text" class="mt-0.5 whitespace-pre-line break-words leading-snug text-foreground" data-note-text>
                        {{ note.text }}
                    </p>
                    <div v-if="note.finds.length" class="mt-0.5 flex flex-wrap items-center gap-1" data-note-finds>
                        <SwarmFindChip
                            v-for="find in note.finds"
                            :key="find.key"
                            :find="find"
                            :no="store.numbers.get(find.key)"
                            :showing="store.isShowing(find)"
                            @open="store.openFind"
                        />
                    </div>
                    <p class="mt-0.5 text-[10px] text-muted-foreground" data-note-readers>{{ readers(note) }}</p>
                </div>
            </li>
        </ol>
    </div>
</template>
