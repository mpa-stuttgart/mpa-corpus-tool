<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { FileText, LoaderCircle, Network, Paperclip, Square, TextQuote } from "@lucide/vue";
import DictationButton from "@/components/DictationButton.vue";
import AgentContextMeter from "./AgentContextMeter.vue";
import AgentProgressHint from "./AgentProgressHint.vue";
import ComposerInput from "./ComposerInput.vue";
import ComposerQuotes from "./ComposerQuotes.vue";
import FilterBar from "@/components/filters/FilterBar.vue";
import DataStateSelect from "./DataStateSelect.vue";
import ModelSelect from "./ModelSelect.vue";
import { TooltipButton } from "@/components/ui/button";
import { useAgent } from "@/composables/useAgent";
import {
    addComposerQuote,
    addComposerReference,
    clearComposerQuotes,
    clearComposerReferences,
    registerComposerReference,
    removeComposerQuote,
    updateComposerQuote,
    useComposer,
} from "@/composables/useComposer";
import { appendDictation } from "@/composables/useSpeechInput";
import { hasDocDragData, readDocDragData } from "@/lib/dragDoc";
import { runningSwarm } from "@/lib/agentStream";
import { pastedFiles } from "@/lib/pastedFiles";
import { hasQuoteDragData, readQuoteDragData } from "@/lib/dragQuote";
import { useAgentStore } from "@/stores/agent";
import { useSettingsStore } from "@/stores/settings";
import { canCompare, useAuthStore } from "@/stores/auth";

/**
 * The composer: a growing prompt textarea (with the `#` document-reference menu
 * and inline reference marking, see {@link ComposerInput}) over a row of
 * upward-opening filter badges, the LLM picker and — while a turn runs — the
 * abort button. There is no send button: Enter sends (2026-09-26, the
 * arrow said nothing the key did not already do).
 * Prompt, filter selection, model and references live in {@link useComposer} so
 * they persist while the chat moves the composer between its centered (empty)
 * and docked (conversation) placements; a hand-off from the sources browser
 * seeds them once via the store's draft, and a report dropped on the box
 * appends a reference through the same shared state.
 *
 * `docked` (default) frames it with the top divider and padding of a bottom bar;
 * unset it for the centered empty-state placement, where the chat lays it out.
 */
withDefaults(defineProps<{ docked?: boolean }>(), { docked: true });

const { t } = useI18n();
const agent = useAgent();
const agentStore = useAgentStore();
const settings = useSettingsStore();
const { prompt, filters, model, references, quotes, focusNonce, submit } =
    useComposer();

const composer = ref<InstanceType<typeof ComposerInput> | null>(null);

// Which pipeline result the research reads from (2026-12-14): in the
// composer for whoever may compare in the group, where switching between
// two results is the work; everybody else keeps it in the settings.
const auth = useAuthStore();
const offersDataState = computed(() => canCompare(auth.user));

// --- Research with subagents: a switch (2026-11-29) -----------------------
//
// "This button should serve as a toggle, and then the subagents are managed
// completely by the main agent." On, every turn sent from here lets the lead
// agent delegate: whether, to how many workers and in how many waves is its
// call, as in other chat assistants. Nothing to plan or approve; the swarm
// column shows the workers it sends. Only the person turns it on — nothing
// lights it up by itself — and it stays as set, across follow-ups and
// reloads (useAgent.setSubagents).
const subagentsOn = computed(() => agent.subagents.value);
function toggleSubagents() {
    agent.setSubagents(!subagentsOn.value);
}

// Adopt a hand-off draft (search input's "ask agent" button): prompt + filters
// arrive pre-filled. Consumed once, then cleared so it does not re-seed.
function adoptDraft() {
    const draft = agentStore.draft;
    if (!draft) return;
    prompt.value = draft.prompt;
    filters.value = draft.filters;
    agentStore.clearDraft();
    void composer.value?.focus();
}

onMounted(adoptDraft);
watch(() => agentStore.draft, adoptDraft);

// Focus request after a reference was appended elsewhere (a dropped report).
watch(focusNonce, () => void composer.value?.focus());

// "New chat" empties the conversation — drop a half-typed prompt with its
// references and quoted passages (the filter selection and model stay as
// reusable context).
watch(
    () => agent.hasMessages.value,
    (has, had) => {
        if (had && !has) {
            prompt.value = "";
            clearComposerReferences();
            clearComposerQuotes();
        }
    },
);

const awaiting = computed(() => agent.awaitingAnswer.value);

/**
 * The paperclip: a desktop file into the chat. A file some plugin claims (PDF,
 * Office, a picture) is STORED and comes back as a `#` reference; it belongs
 * to this chat, is not in the holdings, and is analysed when the agent needs
 * it — page by page, its figures, as far as the question goes.
 * Plain text is its own content and rides along as a quote chip, as before
 * (`stored: false`). Storing needs a sign-in; the server says so, and that
 * sentence is what the composer shows. A drop and a paste (Ctrl+V of a
 * screenshot) end up here too.
 */
const fileInput = ref<HTMLInputElement | null>(null);
const attaching = ref(0);

interface AttachResponse {
    stored?: boolean;
    name?: string;
    file?: string;
    text?: string;
    truncated?: boolean;
    detail?: string;
}

async function attachFiles(files: FileList | File[] | null) {
    if (!files) return;
    for (const file of Array.from(files).slice(0, 5)) {
        attaching.value++;
        try {
            const form = new FormData();
            form.append("file", file);
            const res = await fetch(
                `/api/agent/attachment?lang=${settings.language}`,
                { method: "POST", credentials: "include", body: form });
            const data: AttachResponse = await res.json().catch(() => ({}));
            if (!res.ok) {
                attachError.value = data?.detail
                    || t("agent.attach.failed", { name: file.name });
                continue;
            }
            if (data.stored && data.file) {
                addComposerReference({ file: data.file, title: data.name ?? file.name });
                continue;
            }
            addComposerQuote({
                text: data.text ?? "",
                kind: "upload",
                label: data.truncated
                    ? t("agent.attach.truncatedLabel", { name: data.name ?? file.name })
                    : (data.name ?? file.name),
                file: data.name ?? file.name,
            });
        } catch {
            attachError.value = t("agent.attach.failed", { name: file.name });
        } finally {
            attaching.value--;
        }
    }
}
const attachError = ref<string | null>(null);
watch(attachError, (v) => {
    if (v) setTimeout(() => { attachError.value = null; }, 6000);
});

/**
 * The microphone: a dictated sentence, transcribed in the house.
 *
 * It sits FIRST in the control row, before the paperclip — the row reads from
 * inside out (dictate, attach), and speaking is the
 * innermost thing there is: it is not a capability the answer uses, it is how
 * the question got written.
 *
 * Appended, never replacing: dictation is how a sentence joins a half-typed
 * question. Recording wears the destructive tint; the recording goes to the
 * house speech service.
 */
const dictationActive = ref(false);
const dictationError = ref<string | null>(null);
function acceptDictation(text: string) {
    prompt.value = appendDictation(prompt.value, text);
}

function submitPrompt() {
    if (dictationActive.value) return;
    submit();
}
/** A screenshot or a copied file pasted into the box. A paste of text is
 *  left to the textarea. */
function onPaste(event: ClipboardEvent) {
    const files = pastedFiles(event.clipboardData, t("agent.attach.pastedName"));
    if (!files.length) return;
    event.preventDefault();
    void attachFiles(files);
}

function onPickFiles(e: Event) {
    const input = e.target as HTMLInputElement;
    void attachFiles(input.files);
    input.value = "";
}

/** A drag straight from the desktop — files, not a corpus row. */
function dragHasOsFiles(event: DragEvent): boolean {
    return Array.from(event.dataTransfer?.types ?? []).includes("Files");
}

// Something typed while the research runs is a course correction, not a new
// question: Enter hands it to the running turn, which keeps its evidence and
// works on (useComposer.submit -> useAgent.steerNow); the placeholder says so.
// The abort button stands beside the box the whole time the turn runs —
// stopping must never depend on what is typed.

/**
 * A swarm runs under the live turn. Then an interjection does more than it
 * says elsewhere: it aborts the stream, and the resume ends the swarm — every
 * worker after its current step, the partial results merged — before the
 * research carries on with it. Said before sending, in the placeholder; a
 * single worker is not steered from the page (2026-11-29), the lead runs them.
 */
const swarmLive = computed(() => {
    const list = agent.messages.value;
    const last = list[list.length - 1];
    return last?.role === "agent" && runningSwarm(last) !== null;
});

const placeholder = computed(() => {
    if (agent.streaming.value && agent.canSteer.value) {
        return swarmLive.value ? t("agent.steerPlaceholderSwarm") : t("agent.steerPlaceholder");
    }
    return awaiting.value ? t("agent.answerPlaceholder") : t("agent.promptPlaceholder");
});

/*
 * The data state a research retrieves against used to be a picker right here,
 * between the filters and the model (2026-09-02: it belongs in the
 * settings). A switch beside the field reads as a property of THIS question,
 * and it is not — it is which corpus the whole application answers from, so it
 * is chosen once, in the settings, and every chat follows it. The comparison
 * lab keeps its own per-column picker: there the point is to hold two at once.
 */

/** The context sheet is open: the ring stays while it is, so a turn that
 *  ends under a reader's eyes does not pull the account away. */
const ctxOpen = ref(false);
const ctxShown = computed(() =>
    !!agent.contextFill.value?.budget && (agent.streaming.value || ctxOpen.value));

// --- Drop a report to reference it, or a passage to quote ------------------
// A report dragged out of the sources browser (see lib/dragDoc) can be dropped
// anywhere on the composer box to add it as a `#` reference — the same shared
// state the mention menu writes to. It is the one way a report row reaches
// the chat; the row has no button for it.
//
// A PASSAGE (see lib/dragQuote) — a selection dragged out of a report or out
// of the conversation — lands as the same chip a viewer's `cite` makes. The
// two are the two things lib/quotes distinguishes: a
// reference points at a whole report and the agent opens it with its own tools,
// a quote carries the wording and the place it came from.
const dropActive = ref(false);
/** Whether what hovers is a passage — the hint names what will happen, and the
 *  two are not the same thing: a report is added as a reference the agent goes
 *  and opens, a passage is quoted into the question itself. */
const dropIsQuote = ref(false);

/** What this box takes: a report, a passage, or files from the desktop. */
function wantsDrop(event: DragEvent): boolean {
    return hasDocDragData(event) || hasQuoteDragData(event) || dragHasOsFiles(event);
}

function onDragEnter(event: DragEvent) {
    if (!wantsDrop(event)) return;
    event.preventDefault();
    dropActive.value = true;
    dropIsQuote.value = hasQuoteDragData(event);
}
function onDragOver(event: DragEvent) {
    if (!wantsDrop(event)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
    dropActive.value = true;
    dropIsQuote.value = hasQuoteDragData(event);
}
function onDragLeave(event: DragEvent) {
    // Ignore leave events into a child element — only clear when the pointer
    // actually leaves the composer box.
    const box = event.currentTarget as HTMLElement;
    if (event.relatedTarget instanceof Node && box.contains(event.relatedTarget)) return;
    dropActive.value = false;
}
function onDrop(event: DragEvent) {
    dropActive.value = false;
    const quote = readQuoteDragData(event);
    if (quote) {
        // Before the report branch: a passage drag also carries `text/plain`
        // for the world outside, and a quote is the more specific answer.
        event.preventDefault();
        addComposerQuote(quote);
        return;
    }
    const doc = readDocDragData(event);
    if (doc) {
        event.preventDefault();
        addComposerReference(doc);
        return;
    }
    if (event.dataTransfer?.files?.length) {
        event.preventDefault();
        void attachFiles(event.dataTransfer.files);
    }
}
</script>

<template>
    <!-- Docked, the composer keeps its natural height and the timeline above it
         gives way. Centered (empty chat) there is nothing above to give way, so
         it is a shrinking flex column instead: a long prompt scrolls inside the
         field rather than pushing the heading and the suggestions off the
         column. -->
    <!-- Centered: `min-h-fit`, not `min-h-0`. The field may give way (it caps at
         max-h-80 and scrolls inside), but the box must never be squeezed below
         its own content — at 200 % text that is what put the control row on top
         of the prompt and the suggestions on top of both. The column around it
         already scrolls, so growing is the safe direction. -->
    <!-- `relative` for the progress strip below, which hangs over the timeline
         on `bottom-full` rather than taking a row of its own: while a research
         runs, what it says has to be readable without the composer moving. -->
    <div
        class="relative"
        :class="docked ? 'shrink-0 border-t p-2' : 'flex min-h-fit flex-col'"
    >
        <!-- What the running research is doing, and — when it says nothing in
             the holdings carries the question — the offer to ask outside the
             house. Hovering, dismissible, and standing still: see
             AgentProgressHint. -->
        <AgentProgressHint />

        <!-- Claude-style composer box: text on top, controls inside, below it.
             A follow-up can be typed while the agent runs: Enter then steers
             the running turn, and the only button in the row is abort. -->
        <!-- Docked, the box keeps the transcript's measure (chat-measure,
             index.css): same edges as the conversation above it, and both
             follow the column when a neighbour closes. The bar around it (the
             border-t) still spans the column. -->
        <div
            class="relative flex min-h-0 flex-col rounded-xl border border-input bg-transparent shadow-xs transition-[color,box-shadow] focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/50 dark:bg-input/30"
            :class="{
                'chat-measure': docked,
                'border-ring ring-3 ring-ring/50': dropActive,
            }"
            @dragenter="onDragEnter"
            @dragover="onDragOver"
            @dragleave="onDragLeave"
            @drop="onDrop"
            @paste="onPaste"
        >
            <!-- Overlay hint while something is dragged over — does not
                 intercept the drop (pointer-events-none). It names what will
                 happen, and a report and a passage are not the same thing:
                 one is attached for the agent to open, the other is quoted
                 into the question. -->
            <div
                v-if="dropActive"
                class="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-xl bg-background/80 text-sm font-medium text-foreground"
            >
                <span class="flex items-center gap-2">
                    <component :is="dropIsQuote ? TextQuote : FileText" class="size-4" />
                    {{ t(dropIsQuote ? "composer.dropQuote" : "composer.drop") }}
                </span>
            </div>

            <!-- Passages selected in the reader or the conversation, as chips:
                 they are part of the question, but not in the user's own text. -->
            <p v-if="attachError" class="shrink-0 px-1 text-xs text-destructive">
                {{ attachError }}
            </p>
            <p v-if="dictationError" class="shrink-0 px-1 text-xs text-destructive">
                {{ dictationError }}
            </p>
            <ComposerQuotes
                :quotes="quotes"
                @remove="removeComposerQuote"
                @edit="updateComposerQuote"
            />

            <ComposerInput
                ref="composer"
                v-model="prompt"
                data-tour="agent.composer"
                :placeholder="placeholder"
                :references="references"
                @register-reference="registerComposerReference"
                @submit="submitPrompt()"
            />

            <!-- Filters left, controls right — and both groups may wrap. The
                 composer is as narrow as its column, and a docked column can be
                 a third of the window: a row that no longer fits has to become
                 two rows, never a row whose buttons leave the box (they used to
                 slide over the filter "+" and out past the right edge). -->
            <div class="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1.5 px-2 pb-2">
                <!-- Filters and `#` references narrow a search of the report
                     holdings. -->
                <div class="min-w-0 flex-1 basis-24">
                    <FilterBar
                        v-model="filters"
                        compact
                        menu-placement="top"
                        @reference="composer?.insertTrigger()"
                    />
                </div>

                <!-- One group, so the controls wrap together and stay right-
                     aligned instead of scattering one by one. `min-w-0` is what
                     lets it wrap INSIDE at all: without it the group keeps its
                     content width as its minimum and hangs out of the box. -->
                <div class="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-1">
                    <DataStateSelect v-if="offersDataState" />
                    <ModelSelect v-model="model" />
                    <!-- Research with subagents: a switch, always here
                         (2026-11-29). On, the lead agent may hand parts of
                         the research to subagents and decides itself how
                         many; the tooltip says which state it is in. -->
                    <TooltipButton
                        variant="ghost"
                        size="icon-sm"
                        class="shrink-0"
                        :class="subagentsOn
                            ? 'bg-primary/10 text-primary hover:bg-primary/15 hover:text-primary'
                            : 'text-muted-foreground/75 hover:text-foreground'"
                        data-subagents-toggle
                        :data-subagents="subagentsOn ? 'on' : 'off'"
                        :aria-pressed="subagentsOn"
                        :tooltip="subagentsOn ? t('agent.subagents.on') : t('agent.subagents.off')"
                        @click="toggleSubagents"
                    >
                        <Network class="size-4" />
                    </TooltipButton>
                    <!-- The LOCAL model's context window, live per round —
                         beside the model it belongs to, so nobody reads it as
                         a property of the chat. -->
                    <AgentContextMeter
                        v-if="ctxShown && agent.contextFill.value"
                        v-model:open="ctxOpen"
                        :fill="agent.contextFill.value"
                    />

                    <!-- The microphone: dictate the question. The recording
                         goes to the house speech service. -->
                    <DictationButton
                        v-model:active="dictationActive"
                        v-model:error="dictationError"
                        @text="acceptDictation"
                    />

                    <!-- The paperclip: a desktop file into the chat —
                         stored and analysed like a report and referenced
                         with `#`, or (plain text) quoted. Drag & drop onto
                         the composer does the same. -->
                    <input
                        ref="fileInput"
                        type="file"
                        multiple
                        accept=".pdf,.docx,.pptx,.xlsx,.txt,.md,.markdown,.csv,.json,.log,.png,.jpg,.jpeg,.tif,.tiff,.webp,.bmp,.gif,.svg,.svgz"
                        class="hidden"
                        @change="onPickFiles"
                    />
                    <TooltipButton
                        variant="ghost"
                        size="icon-sm"
                        data-tour="agent.attach"
                        :tooltip="t('agent.attach.tooltip')"
                        :disabled="attaching > 0"
                        @click="fileInput?.click()"
                    >
                        <LoaderCircle v-if="attaching > 0" class="size-4 animate-spin" />
                        <Paperclip v-else class="size-4" />
                    </TooltipButton>

                    <!-- No send button: Enter sends, and steers while the agent
                         runs (2026-09-26). What stays is the one thing
                         the key does not do — stopping the turn. -->
                    <TooltipButton
                        v-if="agent.streaming.value"
                        variant="outline"
                        size="icon-sm"
                        :tooltip="t('agent.abort')"
                        @click="agent.abort()"
                    >
                        <Square class="size-4" />
                    </TooltipButton>
                </div>
            </div>
        </div>
    </div>
</template>
