import { ref } from "vue";
import { emptyFilterState, type FilterState } from "@/lib/filters";
import {
    baseLabel,
    GAP,
    liveReferences,
    tokenFor,
    uniqueLabel,
    type DocRef,
} from "@/lib/references";
import { composeQuotedPrompt, sameQuote, type Quote } from "@/lib/quotes";
import { useSettingsStore } from "@/stores/settings";
import { useWorkbenchStore } from "@/stores/workbench";
import { useAgent, type SendOptions } from "./useAgent";

/**
 * Shared composer state: the prompt, the active filter selection, the chosen
 * model, the document references (`#` mentions) currently in the prompt and the
 * passages quoted into it. Held at module scope (the same singleton pattern as
 * {@link useAgent}) so it survives the composer being re-mounted when the agent
 * column switches between its empty (centered) and conversation (bottom-docked)
 * layouts.
 *
 * The prompt, references and quotes clear on send; the filter selection and
 * model persist as reusable context across turns and across a "new chat".
 */
const prompt = ref("");
const filters = ref<FilterState>(emptyFilterState());
const model = ref<string>("");
// References the user has inserted (menu pick or a dropped report). A reference is
// only *sent* while its `#label` token is still in the prompt (liveReferences),
// so this list may hold entries the user has since edited away — harmless.
const references = ref<DocRef[]>([]);
// Passages the user selected in a PDF or in the chat and handed over as context.
// Unlike a reference they are not a `#` token in the text: they ride along as
// chips above the field and are folded in front of the question on send (see
// lib/quotes) — the point of the whole feature is that the passage does NOT have
// to be pasted into the prompt to be part of it.
const quotes = ref<Quote[]>([]);
// Bumped to ask the mounted composer to focus its textarea (e.g. after a
// report was dropped on it).
const focusNonce = ref(0);

/**
 * Add a document reference to the prompt (used when a report row is dropped
 * on the composer — the `#` menu inserts inline via the composer itself).
 * Appends a `#label` token to the prompt, reveals the agent column and asks it
 * to focus. A document already referenced is not added twice.
 */
export function addComposerReference(doc: {
    file: string;
    title?: string | null;
    mpa_no?: string | null;
    doc_type?: string | null;
}): void {
    useWorkbenchStore().openColumn("agent");
    focusNonce.value++;
    if (references.value.some((r) => r.file === doc.file)) return;
    const label = uniqueLabel(
        baseLabel(doc),
        references.value.map((r) => r.label),
    );
    const ref: DocRef = { ...doc, label };
    references.value = [...references.value, ref];
    const sep = prompt.value === "" || /\s$/.test(prompt.value) ? "" : " ";
    prompt.value = `${prompt.value}${sep}${tokenFor(ref)}${GAP}`;
}

/** Register a reference the composer inserted inline (via the `#` menu). */
export function registerComposerReference(ref: DocRef): void {
    if (!references.value.some((r) => r.file === ref.file && r.label === ref.label)) {
        references.value = [...references.value, ref];
    }
}

/** Drop every reference (on "new chat"). */
export function clearComposerReferences(): void {
    references.value = [];
}

/**
 * Attach a selected passage to the next question (the floating "add to chat"
 * button over a selection in the PDF reader or in the conversation). Reveals the
 * agent column and focuses it, like the sources browser's hand-off; the same
 * passage from the same place is not attached twice.
 */
export function addComposerQuote(quote: Quote): void {
    useWorkbenchStore().openColumn("agent");
    focusNonce.value++;
    if (!quote.text.trim()) return;
    if (quotes.value.some((q) => sameQuote(q, quote))) return;
    quotes.value = [...quotes.value, quote];
}

/** Detach a quote again (the chip's ×). */
export function removeComposerQuote(quote: Quote): void {
    quotes.value = quotes.value.filter((q) => q !== quote && !sameQuote(q, quote));
}

/** Rewrite the text of an attached passage. What goes to the model is what
 *  stands in the chip, and the part a person wants asked about is often two
 *  sentences of a longer passage. Rewritten in place: the open chip is found
 *  by identity, and a new object would close the editor on the first
 *  keystroke. */
export function updateComposerQuote(quote: Quote, text: string): void {
    const target = quotes.value.find((q) => q === quote);
    if (target) target.text = text;
}

/** Drop the filter selection — its values are one group's vocabulary, and a
 *  move to another group leaves them naming nothing there. */
export function clearComposerFilters(): void {
    filters.value = emptyFilterState();
}

/** Drop every quote (on "new chat"). */
export function clearComposerQuotes(): void {
    quotes.value = [];
}

export function useComposer() {
    const settings = useSettingsStore();
    const agent = useAgent();

    // Seed the model from the persisted default until the user picks one.
    if (!model.value) model.value = settings.defaultLlm;

    /**
     * Send `text` (or the current prompt) as a turn, then clear the prompt,
     * references and quotes. Mirrors the send button's guard: nothing goes out
     * while streaming, and an empty prompt only submits when answering a
     * clarifying question or when at least one passage is attached. Only
     * references whose token is still in the text are sent.
     *
     * Attached passages are folded in front of the question here, so every path
     * below carries them.
     */
    /** What a turn from this box carries besides its text. */
    function frame(value: string): SendOptions {
        const liveRefs = liveReferences(value, references.value);
        const refs = liveRefs.map((r) => r.file);
        return {
            filters: filters.value,
            model: model.value,
            // The data state comes from the settings, not from a picker beside
            // the field (2026-09-02): which corpus the application answers from
            // is one choice for the whole application, not one per question.
            runId: settings.dataStateRunId,
            references: refs.length ? refs : undefined,
            // Full doc records for the sources list's "referenced" section + storage
            // (the backend still receives only the filenames above).
            referenceDocs: liveRefs.length ? liveRefs : undefined,
        };
    }

    function clearBox() {
        prompt.value = "";
        references.value = [];
        quotes.value = [];
    }

    async function submit(text?: string) {
        const typed = text ?? prompt.value;
        const attached = quotes.value;
        const value = composeQuotedPrompt(typed, attached);
        // Typed while the research runs: it is a course correction, not a new
        // question. It reaches the running turn and the agent works on with what
        // it has (see useAgent.steerNow) — waiting for a long run to end before
        // being allowed to say "wrong direction" is what made a low round cap
        // look necessary in the first place.
        if (agent.streaming.value) {
            if (agent.canSteer.value && agent.steerNow(value)) clearBox();
            return;
        }
        if (value.trim() === "" && !agent.awaitingAnswer.value) return;

        const opts = frame(value);
        clearBox();
        await agent.send(value, opts);
    }

    return { prompt, filters, model, references, quotes, focusNonce, submit };
}
