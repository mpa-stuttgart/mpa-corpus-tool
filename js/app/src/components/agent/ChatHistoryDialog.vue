<script setup lang="ts">
import { useRouter } from "vue-router";
import { MessagesSquare } from "@lucide/vue";
import HistoryDialog from "./HistoryDialog.vue";
import { useChatHistoryStore } from "@/stores/chatHistory";

/**
 * Agent chat history browser (signed-in feature). Lists the user's past
 * research threads, searchable by title and message content, and loads one back
 * into the agent column on click. Opened from the top group of the sidebar rail.
 */
const open = defineModel<boolean>("open", { default: false });

const router = useRouter();
const history = useChatHistoryStore();

async function openChat(id: string) {
    // Address the chat; the workbench route loads it (and redirects home if it
    // turns out to be gone).
    await router.push({ name: "chat", params: { id } });
    open.value = false;
}
</script>

<template>
    <HistoryDialog
        v-model:open="open"
        v-model:query="history.query"
        :icon="MessagesSquare"
        catalog="chatHistory"
        :entries="history.chats"
        :loading="history.loading"
        :refresh="() => history.refresh()"
        :remove="(id) => history.deleteChat(id)"
        @select="openChat"
    />
</template>
