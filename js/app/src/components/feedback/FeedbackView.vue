<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { CircleCheck, Circle, Loader2, Megaphone, RefreshCw, Trash2 } from "@lucide/vue";
import { Button, TooltipButton } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import PageHeader from "@/components/shell/PageHeader.vue";
import PageShell from "@/components/shell/PageShell.vue";
import PeopleTabs from "@/components/users/PeopleTabs.vue";
import { useAuthStore } from "@/stores/auth";
import type { FeedbackLocation } from "@/lib/feedbackLocation";
import { askConfirm } from "@/lib/confirm";

/**
 * The global admin's list of feedback (`/admin/feedback`, 2026-11-24): every
 * note from the rail's dialog, the open ones first, each with who wrote it,
 * when, and where they were — the page as a link back into the tool, the
 * document and the chat where there was one. Closing a note is the only
 * state it has; deleting is for one sent by mistake.
 */
interface FeedbackNote {
    id: number;
    userId: string | null;
    username: string;
    text: string;
    location: FeedbackLocation;
    createdAt: string;
    doneAt: string | null;
    doneBy: string | null;
}

const { t, locale } = useI18n();
const router = useRouter();
const auth = useAuthStore();

watch(
    () => auth.ready && auth.user?.isAdmin,
    (ok) => {
        if (auth.ready && !ok) void router.push({ name: "home" });
    },
);

const notes = ref<FeedbackNote[]>([]);
const loading = ref(false);
const working = ref<number | null>(null);
const error = ref<string | null>(null);
const showDone = ref(false);

const openCount = computed(() => notes.value.filter((n) => !n.doneAt).length);
const shown = computed(() => (showDone.value ? notes.value : notes.value.filter((n) => !n.doneAt)));

async function detailOf(res: Response): Promise<string> {
    const data = await res.json().catch(() => ({}));
    return typeof data?.detail === "string" ? data.detail : t("feedback.admin.failed");
}

async function refresh() {
    loading.value = true;
    error.value = null;
    try {
        const res = await fetch(`/api/admin/feedback?lang=${locale.value}`, { credentials: "include" });
        if (!res.ok) {
            error.value = await detailOf(res);
            return;
        }
        notes.value = (await res.json()).feedback ?? [];
    } catch {
        error.value = t("feedback.admin.failed");
    } finally {
        loading.value = false;
    }
}

async function setDone(note: FeedbackNote, done: boolean) {
    working.value = note.id;
    error.value = null;
    try {
        const res = await fetch(`/api/admin/feedback/${note.id}?lang=${locale.value}`, {
            method: "PUT",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ done }),
        });
        if (!res.ok) {
            error.value = await detailOf(res);
            return;
        }
        const updated: FeedbackNote = (await res.json()).feedback;
        notes.value = notes.value.map((n) => (n.id === updated.id ? updated : n));
    } finally {
        working.value = null;
    }
}

async function remove(note: FeedbackNote) {
    if (!(await askConfirm({
        title: t("feedback.admin.deleteTitle"),
        message: t("feedback.admin.deleteConfirm", { name: note.username }),
        action: t("feedback.admin.delete"),
        destructive: true,
    }))) return;
    working.value = note.id;
    error.value = null;
    try {
        const res = await fetch(`/api/admin/feedback/${note.id}?lang=${locale.value}`, {
            method: "DELETE",
            credentials: "include",
        });
        if (!res.ok) {
            error.value = await detailOf(res);
            return;
        }
        notes.value = notes.value.filter((n) => n.id !== note.id);
    } finally {
        working.value = null;
    }
}

/** Go where the note was written. The path is the app's own, so the router
 *  takes it back as it came, under whatever base path this install has. */
function visit(note: FeedbackNote) {
    void router.push(note.location.path || "/");
}

function fmtTime(iso: string): string {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(locale.value);
}

function documentOf(loc: FeedbackLocation): string | null {
    if (!loc.document) return null;
    return loc.document.place ? `${loc.document.file} — ${loc.document.place}` : loc.document.file;
}

onMounted(refresh);
</script>

<template>
    <PageShell>
        <template #header>
            <PageHeader
                :icon="Megaphone"
                :title="t('rail.usersAndGroups')"
                :note="t('feedback.admin.count', { n: openCount })"
            >
                <PeopleTabs current="feedback" />
                <template #actions>
                    <TooltipButton
                        size="icon-sm"
                        variant="ghost"
                        :tooltip="t('feedback.admin.refresh')"
                        @click="refresh()"
                    >
                        <RefreshCw />
                    </TooltipButton>
                </template>
            </PageHeader>
        </template>

        <div class="flex flex-wrap items-center gap-1 border-b px-3 py-2" role="group" :aria-label="t('feedback.admin.filter')">
            <Button
                size="sm"
                :variant="!showDone ? 'secondary' : 'ghost'"
                :aria-pressed="!showDone"
                @click="showDone = false"
            >
                {{ t("feedback.admin.open") }}
            </Button>
            <Button
                size="sm"
                :variant="showDone ? 'secondary' : 'ghost'"
                :aria-pressed="showDone"
                @click="showDone = true"
            >
                {{ t("feedback.admin.all") }}
            </Button>
        </div>
        <p v-if="error" class="px-4 py-2 text-xs text-destructive">{{ error }}</p>

        <ScrollArea class="min-h-0 flex-1">
            <p v-if="loading && !notes.length" class="px-4 py-8 text-center text-sm text-muted-foreground">
                {{ t("feedback.admin.loading") }}
            </p>
            <p v-else-if="!shown.length" class="px-4 py-8 text-center text-sm text-muted-foreground">
                {{ showDone ? t("feedback.admin.empty") : t("feedback.admin.noneOpen") }}
            </p>
            <ul v-else class="divide-y">
                <li
                    v-for="note in shown"
                    :key="note.id"
                    class="group flex items-start gap-3 px-4 py-3"
                    :class="note.doneAt ? 'text-muted-foreground' : undefined"
                    :data-feedback-note="note.id"
                >
                    <div class="min-w-0 flex-1">
                        <p class="flex flex-wrap items-baseline gap-x-2 text-xs text-muted-foreground">
                            <span class="font-medium text-foreground">{{ note.username }}</span>
                            <span>{{ fmtTime(note.createdAt) }}</span>
                            <span v-if="note.location.group?.name">{{ note.location.group.name }}</span>
                            <span v-if="note.doneAt">
                                {{ t("feedback.admin.closedBy", { name: note.doneBy ?? "", at: fmtTime(note.doneAt) }) }}
                            </span>
                        </p>
                        <p class="mt-1 text-sm whitespace-pre-wrap break-words">{{ note.text }}</p>
                        <div class="mt-1.5 grid gap-0.5 text-xs">
                            <p class="flex min-w-0 gap-2">
                                <span class="shrink-0 text-muted-foreground">{{ t("feedback.where.page") }}</span>
                                <button
                                    type="button"
                                    class="min-w-0 truncate text-left font-mono text-primary underline-offset-2 hover:underline"
                                    @click="visit(note)"
                                >
                                    {{ note.location.path }}
                                </button>
                            </p>
                            <p v-if="documentOf(note.location)" class="flex min-w-0 gap-2">
                                <span class="shrink-0 text-muted-foreground">{{ t("feedback.where.document") }}</span>
                                <span class="min-w-0 truncate font-mono">{{ documentOf(note.location) }}</span>
                            </p>
                            <p v-if="note.location.chat" class="flex min-w-0 gap-2">
                                <span class="shrink-0 text-muted-foreground">{{ t("feedback.where.chat") }}</span>
                                <span class="min-w-0 truncate font-mono">{{ note.location.chat }}</span>
                            </p>
                            <p v-if="note.location.viewport || note.location.userAgent" class="flex min-w-0 gap-2">
                                <span class="shrink-0 text-muted-foreground">{{ t("feedback.where.browser") }}</span>
                                <span class="min-w-0 truncate font-mono">
                                    {{ [note.location.viewport, note.location.userAgent].filter(Boolean).join(" · ") }}
                                </span>
                            </p>
                        </div>
                    </div>
                    <TooltipButton
                        size="icon-sm"
                        variant="ghost"
                        :disabled="working === note.id"
                        :tooltip="note.doneAt ? t('feedback.admin.reopen') : t('feedback.admin.close')"
                        :aria-pressed="!!note.doneAt"
                        @click="setDone(note, !note.doneAt)"
                    >
                        <Loader2 v-if="working === note.id" class="animate-spin" />
                        <CircleCheck v-else-if="note.doneAt" class="text-primary" />
                        <Circle v-else />
                    </TooltipButton>
                    <TooltipButton
                        size="icon-sm"
                        variant="ghost"
                        class="opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 hover:text-destructive"
                        :disabled="working === note.id"
                        :tooltip="t('feedback.admin.delete')"
                        @click="remove(note)"
                    >
                        <Trash2 />
                    </TooltipButton>
                </li>
            </ul>
        </ScrollArea>
    </PageShell>
</template>
