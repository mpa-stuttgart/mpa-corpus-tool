<script setup lang="ts">
import { ref, watch, type Component } from "vue";
import { useI18n } from "vue-i18n";
import { Search, Trash2 } from "@lucide/vue";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import DictationButton from "@/components/DictationButton.vue";
import RelativeTime from "./RelativeTime.vue";
import { TooltipHint } from "@/components/ui/tooltip";
import { appendDictation } from "@/composables/useSpeechInput";

/**
 * A searchable list of the user's stored conversations — what the chat history
 * and the comparison history share: the search with dictation, the list, the
 * delete button per row. Which store fills it, which catalogue names it and
 * where a row leads stay with the two dialogs that use it.
 */
export interface HistoryEntry {
    id: string;
    title: string;
    updated_at: string;
}

const props = defineProps<{
    /** The icon beside the title. */
    icon: Component;
    /** The i18n catalogue of the dialog's words (`<catalog>.title`, …). */
    catalog: "chatHistory" | "comparisonHistory";
    entries: readonly HistoryEntry[];
    loading: boolean;
    refresh: () => Promise<void>;
    remove: (id: string) => Promise<void>;
    /** A tooltip on a row's title; without it the title has none (it would
     *  only repeat the row's own text). */
    titleHint?: (entry: HistoryEntry) => string;
}>();
const emit = defineEmits<{ select: [id: string] }>();
const open = defineModel<boolean>("open", { default: false });
const query = defineModel<string>("query", { required: true });

const { t } = useI18n();
const word = (key: string) => t(`${props.catalog}.${key}`);

let debounce: ReturnType<typeof setTimeout> | undefined;

// Refresh the list whenever the dialog opens, and on each search keystroke
// (debounced — the search is a backend substring match).
watch(open, (isOpen) => {
    if (isOpen) void props.refresh();
});
watch(query, () => {
    if (!open.value) return;
    clearTimeout(debounce);
    debounce = setTimeout(() => void props.refresh(), 250);
});

const deleting = ref<string | null>(null);
const dictationError = ref<string | null>(null);
function acceptDictation(text: string) {
    query.value = appendDictation(query.value, text);
}
async function removeEntry(id: string) {
    if (deleting.value) return;
    deleting.value = id;
    try {
        await props.remove(id);
    } finally {
        deleting.value = null;
    }
}
</script>

<template>
    <Dialog v-model:open="open">
        <!-- A *definite* height, not max-height: the ScrollArea viewport is
             height:100%, and inside an auto-height flex container that stays
             indefinite, so the list grew instead of scrolling. The fixed height
             also keeps the dialog from jumping while the search filters. -->
        <DialogContent class="flex h-[min(80vh,40rem)] flex-col overflow-hidden sm:max-w-lg">
            <DialogHeader>
                <DialogTitle class="flex items-center gap-2">
                    <component :is="icon" class="size-5" />
                    {{ word("title") }}
                </DialogTitle>
                <DialogDescription>{{ word("description") }}</DialogDescription>
            </DialogHeader>

            <div class="space-y-1">
                <div class="relative">
                    <Search
                        class="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                    />
                    <Input
                        v-model="query"
                        class="pr-10 pl-8"
                        :placeholder="word('searchPlaceholder')"
                        :aria-label="word('searchPlaceholder')"
                    />
                    <DictationButton
                        v-model:error="dictationError"
                        class="absolute top-1/2 right-0.5 -translate-y-1/2"
                        @text="acceptDictation"
                    />
                </div>
                <p v-if="dictationError" class="px-1 text-xs text-destructive">
                    {{ dictationError }}
                </p>
            </div>

            <ScrollArea class="min-h-0 flex-1">
                <p v-if="loading" class="px-1 py-6 text-center text-sm text-muted-foreground">
                    {{ word("loading") }}
                </p>
                <p
                    v-else-if="!entries.length"
                    class="px-1 py-6 text-center text-sm text-muted-foreground"
                >
                    {{ query.trim() ? word("noMatches") : word("empty") }}
                </p>
                <!-- pr-2: room for the overlay scrollbar, so it does not cover
                     the row's delete button. -->
                <ul v-else class="divide-y pr-2">
                    <li
                        v-for="entry in entries"
                        :key="entry.id"
                        class="group flex items-center gap-2"
                    >
                        <!-- No class on TooltipHint: its trigger renders the
                             child itself (as-child), so the flex sizing has to
                             stay on the button or the row loses its layout. -->
                        <TooltipHint v-if="titleHint" :text="titleHint(entry)">
                            <button
                                type="button"
                                class="min-w-0 flex-1 truncate py-2 text-left text-sm hover:text-primary"
                                @click="emit('select', entry.id)"
                            >
                                {{ entry.title }}
                            </button>
                        </TooltipHint>
                        <button
                            v-else
                            type="button"
                            class="min-w-0 flex-1 truncate py-2 text-left text-sm hover:text-primary"
                            @click="emit('select', entry.id)"
                        >
                            {{ entry.title }}
                        </button>
                        <TooltipHint :text="word('delete')">
                            <button
                                type="button"
                                class="shrink-0 rounded p-1 text-muted-foreground opacity-0 transition-opacity hover:text-destructive focus-visible:opacity-100 group-hover:opacity-100"
                                :disabled="deleting === entry.id"
                                :aria-label="word('delete')"
                                @click.stop="removeEntry(entry.id)"
                            >
                                <Trash2 class="size-3.5" />
                            </button>
                        </TooltipHint>
                        <RelativeTime
                            :date="entry.updated_at"
                            class="shrink-0 whitespace-nowrap text-xs tabular-nums text-muted-foreground"
                        />
                    </li>
                </ul>
            </ScrollArea>
        </DialogContent>
    </Dialog>
</template>
