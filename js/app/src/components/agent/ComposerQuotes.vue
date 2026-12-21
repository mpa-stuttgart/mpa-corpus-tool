<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { FileText, TextQuote, X } from "@lucide/vue";
import { quoteHighlightTerms, quotePreview, type Quote } from "@/lib/quotes";
import { useViewerStore } from "@/stores/viewer";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Textarea } from "@/components/ui/textarea";

/**
 * The passages attached to the next question, as chips above the prompt field.
 *
 * A chip is the whole point of the feature: the passage is part of the question
 * without being pasted into it, so the field stays the user's own text. Clicking
 * a chip unfolds the passage (it is going to the model, so it must be readable
 * before it is sent), a PDF chip additionally offers the page it came from, and
 * the × takes it off again. Taking one off, or rewriting it, is the caller's
 * business: the list belongs to the composer.
 */
defineProps<{ quotes: Quote[] }>();

const emit = defineEmits<{
    remove: [quote: Quote];
    /** The passage's text rewritten by hand: the box that shows what goes
     *  out is the place to trim it. */
    edit: [quote: Quote, text: string];
}>();

const { t } = useI18n();
const viewer = useViewerStore();

const open = ref<Quote | null>(null);

function toggle(quote: Quote) {
    open.value = open.value === quote ? null : quote;
}

function remove(quote: Quote) {
    if (open.value === quote) open.value = null;
    emit("remove", quote);
}

/** Back to where the passage came from, with the passage marked there. */
function openSource(quote: Quote) {
    if (!quote.file) return;
    const terms = quoteHighlightTerms(quote.text);
    // The address where the viewer gave one — a quote out of any reader
    // carries it, and it is what opens a sheet at its sheet rather than a
    // report at its first page.
    if (quote.address?.item_type) viewer.openItem(quote.file, quote.address, terms);
    else viewer.openDocument(quote.file, terms, quote.address?.file_id);
}
</script>

<template>
    <div
        v-if="quotes.length"
        class="flex shrink-0 flex-col gap-1 px-2 pt-2"
    >
        <!-- Many passages wrap and, past a couple of rows, scroll — the composer
             must not grow away from the send button. -->
        <ScrollArea class="max-h-24">
            <div class="flex flex-wrap gap-1">
                <div
                    v-for="(quote, i) in quotes"
                    :key="i"
                    class="flex max-w-full items-center gap-1 rounded-md border bg-muted/50 py-0.5 pr-0.5 pl-1.5 text-xs"
                    :class="{ 'border-primary/40 bg-primary/10': open === quote }"
                >
                    <button
                        type="button"
                        class="flex min-w-0 items-center gap-1.5 py-0.5 text-left"
                        :aria-expanded="open === quote"
                        @click="toggle(quote)"
                    >
                        <TextQuote class="size-3.5 shrink-0 text-primary" />
                        <span class="shrink-0 font-medium">{{ quote.label }}</span>
                        <!-- The preview stands for the passage while it is
                             folded; open, the passage stands right below, and
                             the same words twice over each other read as
                             noise in a narrow column. -->
                        <span
                            v-if="open !== quote"
                            class="min-w-0 truncate text-muted-foreground"
                        >
                            {{ quotePreview(quote.text, 60) }}
                        </span>
                    </button>
                    <button
                        type="button"
                        class="shrink-0 rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
                        :aria-label="t('quote.remove')"
                        @click="remove(quote)"
                    >
                        <X class="size-3.5" />
                    </button>
                </div>
            </div>
        </ScrollArea>

        <!-- The unfolded passage: exactly what goes out with the question,
             and editable right here — what stands in this box is what is
             sent, so trimming a passage down to the two sentences that
             matter is a matter of deleting the rest. Raw text, not
             rendered: a rendered copy could not be edited and would show a
             second version of the thing. -->
        <div v-if="open" class="rounded-md border bg-muted/30 p-2">
            <Textarea
                :model-value="open.text"
                rows="4"
                class="max-h-40 min-h-16 resize-y bg-background text-xs"
                :aria-label="t('quote.editHint')"
                @update:model-value="emit('edit', open, String($event))"
            />
            <p class="mt-1 text-[11px] text-muted-foreground">
                {{ t("quote.editHint") }}
            </p>
            <button
                v-if="open.file"
                type="button"
                class="mt-1.5 flex items-center gap-1 text-[11px] font-medium text-primary hover:underline"
                @click="openSource(open)"
            >
                <FileText class="size-3" />
                {{ t("quote.openSource") }}
            </button>
        </div>
    </div>
</template>
