<script setup lang="ts">
import { computed } from "vue";
import { useClipboard } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { Check } from "@lucide/vue";
import { TooltipHint } from "@/components/ui/tooltip";
import { toSrgb } from "./useTokenValues";
import type { TokenSpec } from "./tokens";

const props = defineProps<{
    token: TokenSpec;
    /** The token's computed value in the current theme, as read from the document. */
    value: string;
}>();

// Reports and documents outside this app carry the same colours but live in
// tools that have never heard of oklch, so the hex is the value worth copying.
const hex = computed(() => toSrgb(props.value));
// A translucent token is shown as "#FFFFFF · 10 %", but only the hex belongs
// on the clipboard — nothing that takes a colour would accept the rest.
const copyValue = computed(() => hex.value.split(" ")[0]);

const { copy, copied } = useClipboard({ copiedDuring: 1200 });
const { t } = useI18n();
</script>

<template>
    <div class="flex items-start gap-3 border-b py-2.5 last:border-b-0">
        <!-- The chip is painted through the token, not through a repeated
             literal: whatever index.css says is what shows up here. -->
        <div
            class="mt-0.5 size-9 shrink-0 rounded-md border"
            :style="{ background: `var(${token.name})` }"
        />
        <div class="min-w-0 flex-1">
            <p class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <code class="font-mono text-xs font-medium">{{ token.name }}</code>
                <code class="font-mono text-[11px] text-muted-foreground">{{ token.utility }}</code>
            </p>
            <p class="mt-0.5 text-xs leading-relaxed text-muted-foreground">{{ t(token.useKey) }}</p>
        </div>
        <TooltipHint :text="t('styleguide.copyHex')">
            <button
                type="button"
                class="hidden shrink-0 rounded-md px-1.5 py-1 text-right transition-colors hover:bg-accent sm:block"
                @click="copy(copyValue)"
            >
                <span class="flex items-center justify-end gap-1 font-mono text-[11px]">
                    <Check v-if="copied" class="size-3 text-house-in" />
                    {{ hex || "—" }}
                </span>
                <span class="block font-mono text-[10px] text-muted-foreground">{{ value }}</span>
            </button>
        </TooltipHint>
    </div>
</template>
