<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { GitBranch } from "@lucide/vue";
import type { ForkOrigin } from "@/stores/chatHistory";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * The "forked from …" divider in a forked conversation. Placed right after the
 * branch-point message: everything above is inherited from the origin chat, this
 * fork's own turns follow below. The origin title links back to that chat.
 */
defineProps<{ forkOf: ForkOrigin }>();

const { t } = useI18n();
</script>

<template>
    <div class="flex items-center gap-2 text-xs text-muted-foreground">
        <span class="h-px flex-1 bg-border" aria-hidden="true" />
        <GitBranch class="size-3.5 shrink-0" aria-hidden="true" />
        <span class="min-w-0">
            {{ t("agent.fork.notice") }}
            <TooltipHint :text="forkOf.title">
                <RouterLink
                    :to="{ name: 'chat', params: { id: forkOf.id } }"
                    class="font-medium text-foreground underline-offset-2 hover:underline"
                    >{{ forkOf.title || t("agent.fork.untitled") }}</RouterLink
                >
            </TooltipHint>
        </span>
        <span class="h-px flex-1 bg-border" aria-hidden="true" />
    </div>
</template>
