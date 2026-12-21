<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { Check, History, Loader2 } from "@lucide/vue";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import DictationButton from "@/components/DictationButton.vue";
import { appendDictation } from "@/composables/useSpeechInput";
import { useAgent } from "@/composables/useAgent";
import { currentGroupOf, useAuthStore } from "@/stores/auth";
import { useViewerStore } from "@/stores/viewer";
import { useWorkbenchStore } from "@/stores/workbench";
import { feedbackLocation, type FeedbackLocation } from "@/lib/feedbackLocation";

/**
 * Feedback from anywhere (2026-11-24): the rail's button opens this over
 * whatever page is showing. The person writes or dictates; the place they
 * were is taken when the dialog opens and sent along (`lib/feedbackLocation`),
 * and the dialog says what it sends, so nobody wonders what travelled with
 * their words. The global admin reads the notes under "Users and groups".
 *
 * A person reads back what they sent (2026-11-26): "My feedback" turns the
 * dialog to their notes, newest first, each with its page and whether it
 * has been dealt with (`GET /api/feedback/mine`); a draft waits meanwhile.
 */
const open = defineModel<boolean>("open", { default: false });

const { t, locale } = useI18n();
const route = useRoute();
const auth = useAuthStore();
const viewer = useViewerStore();
const workbench = useWorkbenchStore();
const agent = useAgent();

const text = ref("");
const location = ref<FeedbackLocation | null>(null);
const sending = ref(false);
const sent = ref(false);
const error = ref<string | null>(null);
const dictating = ref(false);
const dictationError = ref<string | null>(null);
const field = ref<InstanceType<typeof Textarea> | null>(null);

/** What a person sent, as `GET /api/feedback/mine` has it. */
interface MyFeedback {
    id: number;
    text: string;
    path: string | null;
    createdAt: string;
    doneAt: string | null;
}

/** Writing a note, or reading back the ones sent. */
const mode = ref<"write" | "mine">("write");
const mine = ref<MyFeedback[] | null>(null);
const mineLoading = ref(false);
const mineError = ref<string | null>(null);

async function showMine() {
    mode.value = "mine";
    mineLoading.value = true;
    mineError.value = null;
    try {
        const res = await fetch(`/api/feedback/mine?lang=${locale.value}`, { credentials: "include" });
        if (!res.ok) throw new Error(String(res.status));
        mine.value = ((await res.json()).feedback ?? []) as MyFeedback[];
    } catch {
        mineError.value = t("feedback.mine.failed");
    } finally {
        mineLoading.value = false;
    }
}

function backToWriting() {
    mode.value = "write";
    if (sent.value) writeAnother();
}

function fmtDate(iso: string | null): string {
    if (!iso) return "";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? "" : d.toLocaleString();
}

/** What the page shows right now — read once, as the dialog opens. */
function takeLocation(): FeedbackLocation {
    const group = currentGroupOf(auth.user);
    const target = viewer.target;
    return feedbackLocation({
        fullPath: route.fullPath,
        routeName: route.name,
        href: window.location.href,
        title: document.title,
        group: group ? { id: group.id, name: group.name } : null,
        chatId: agent.chatId.value,
        document: target
            ? {
                file: target.file,
                fileId: target.file_id ?? target.item?.file_id ?? null,
                place: viewer.showing?.label ?? null,
            }
            : null,
        columns: workbench.openColumns,
        viewport: { width: window.innerWidth, height: window.innerHeight },
        language: locale.value,
        userAgent: navigator.userAgent,
    });
}

watch(open, (isOpen) => {
    if (!isOpen) return;
    location.value = takeLocation();
    // A note that was sent is gone; an unsent draft stays for the next try.
    if (sent.value) text.value = "";
    sent.value = false;
    error.value = null;
    mode.value = "write";
}, { immediate: true });

/** The lines the dialog shows under "Sent along". */
const shownPlace = computed(() => {
    const loc = location.value;
    if (!loc) return [];
    const rows: { label: string; value: string }[] = [
        { label: t("feedback.where.page"), value: loc.path },
    ];
    if (loc.document) {
        rows.push({
            label: t("feedback.where.document"),
            value: loc.document.place ? `${loc.document.file} — ${loc.document.place}` : loc.document.file,
        });
    }
    if (loc.chat && !loc.path.includes(loc.chat)) {
        rows.push({ label: t("feedback.where.chat"), value: loc.chat });
    }
    if (loc.group?.name) rows.push({ label: t("feedback.where.group"), value: loc.group.name });
    return rows;
});

const canSend = computed(() => !!text.value.trim() && !sending.value && !dictating.value);

function acceptDictation(words: string) {
    text.value = appendDictation(text.value, words);
}

async function send() {
    if (!canSend.value || !location.value) return;
    sending.value = true;
    error.value = null;
    try {
        const res = await fetch(`/api/feedback?lang=${locale.value}`, {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text: text.value.trim(), location: location.value }),
        });
        if (!res.ok) {
            const data = await res.json().catch(() => ({}));
            error.value = typeof data?.detail === "string" ? data.detail : t("feedback.failed");
            return;
        }
        sent.value = true;
        text.value = "";
    } catch {
        error.value = t("feedback.failed");
    } finally {
        sending.value = false;
    }
}

/** Ctrl/Cmd+Enter sends: a note is prose, so a plain Enter is a new line. */
function onKeydown(event: KeyboardEvent) {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        void send();
    }
}

function writeAnother() {
    sent.value = false;
    void nextTick(() => (field.value?.$el as HTMLElement | undefined)?.focus());
}
</script>

<template>
    <Dialog v-model:open="open">
        <DialogContent class="sm:max-w-lg" data-feedback-dialog>
            <DialogHeader>
                <DialogTitle>{{ mode === "mine" ? t("feedback.mine.title") : t("feedback.title") }}</DialogTitle>
                <DialogDescription>
                    {{ mode === "mine" ? t("feedback.mine.description") : t("feedback.description") }}
                </DialogDescription>
            </DialogHeader>

            <!-- What this person sent before. -->
            <div v-if="mode === 'mine'" class="max-h-[60vh] min-h-24 overflow-y-auto" data-feedback-mine>
                <p v-if="mineLoading && !mine" class="text-sm text-muted-foreground">{{ t("feedback.mine.loading") }}</p>
                <p v-else-if="mineError" class="text-sm text-destructive">{{ mineError }}</p>
                <p v-else-if="!mine?.length" class="text-sm text-muted-foreground">{{ t("feedback.mine.empty") }}</p>
                <ul v-else class="grid gap-2">
                    <li v-for="note in mine" :key="note.id" class="grid gap-1 rounded-[10px] border px-3 py-2">
                        <p class="flex items-center gap-2 text-xs text-muted-foreground">
                            <span>{{ fmtDate(note.createdAt) }}</span>
                            <span
                                class="rounded-[6px] px-1.5 py-px text-[10px] font-medium"
                                :class="note.doneAt ? 'bg-muted text-muted-foreground' : 'bg-primary/10 text-primary'"
                                :data-feedback-state="note.doneAt ? 'done' : 'open'"
                            >{{ note.doneAt
                                ? t("feedback.mine.done", { date: fmtDate(note.doneAt) })
                                : t("feedback.mine.open") }}</span>
                        </p>
                        <p class="whitespace-pre-wrap break-words text-sm">{{ note.text }}</p>
                        <p v-if="note.path" class="truncate font-mono text-xs text-muted-foreground">
                            {{ t("feedback.mine.from", { path: note.path }) }}
                        </p>
                    </li>
                </ul>
            </div>

            <div v-else-if="sent" class="flex items-start gap-2 rounded-[10px] border px-3 py-3 text-sm" data-feedback-sent>
                <Check class="mt-0.5 size-4 shrink-0 text-primary" />
                <p>{{ t("feedback.thanks") }}</p>
            </div>

            <div v-else class="grid gap-3">
                <div class="relative">
                    <Textarea
                        ref="field"
                        v-model="text"
                        class="min-h-32 resize-y pr-10"
                        maxlength="10000"
                        :placeholder="t('feedback.placeholder')"
                        :aria-label="t('feedback.title')"
                        data-feedback-text
                        @keydown="onKeydown"
                    />
                    <DictationButton
                        v-model:active="dictating"
                        v-model:error="dictationError"
                        class="absolute top-1.5 right-1.5"
                        @text="acceptDictation"
                    />
                </div>
                <p v-if="dictationError" class="px-1 text-xs text-destructive">{{ dictationError }}</p>

                <!-- What travels with the words, said before it travels. -->
                <div class="grid gap-1 rounded-[10px] bg-muted/50 px-3 py-2 text-xs" data-feedback-location>
                    <p class="text-muted-foreground">{{ t("feedback.where.title") }}</p>
                    <p v-for="row in shownPlace" :key="row.label" class="flex min-w-0 gap-2">
                        <span class="shrink-0 text-muted-foreground">{{ row.label }}</span>
                        <span class="min-w-0 truncate font-mono">{{ row.value }}</span>
                    </p>
                </div>

                <p v-if="error" class="text-sm text-destructive">{{ error }}</p>
            </div>

            <DialogFooter>
                <template v-if="mode === 'mine'">
                    <Button variant="ghost" data-feedback-back @click="backToWriting">{{ t("feedback.mine.back") }}</Button>
                    <Button @click="open = false">{{ t("feedback.close") }}</Button>
                </template>
                <template v-else>
                    <Button variant="ghost" class="sm:mr-auto" data-feedback-show-mine @click="showMine">
                        <History class="mr-1 size-4" />
                        {{ t("feedback.mine.show") }}
                    </Button>
                    <template v-if="sent">
                        <Button variant="ghost" @click="writeAnother">{{ t("feedback.another") }}</Button>
                        <Button @click="open = false">{{ t("feedback.close") }}</Button>
                    </template>
                    <template v-else>
                        <Button variant="ghost" @click="open = false">{{ t("feedback.cancel") }}</Button>
                        <Button :disabled="!canSend" data-feedback-send @click="send">
                            <Loader2 v-if="sending" class="mr-1 size-4 animate-spin" />
                            {{ t("feedback.send") }}
                        </Button>
                    </template>
                </template>
            </DialogFooter>
        </DialogContent>
    </Dialog>
</template>
