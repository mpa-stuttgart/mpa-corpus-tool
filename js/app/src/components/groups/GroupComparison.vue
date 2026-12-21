<script setup lang="ts">
import { ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2 } from "@lucide/vue";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useGroupsStore } from "@/stores/groups";

/**
 * Whether the group's members may compare its data states side by side
 * (2026-12-14). Its admins always may; this opens the comparison tool to the
 * members too, and closing it again takes it back from them. Saved as it is
 * switched. On the tab Settings of the group page (`GroupSettings`), first
 * after the name: below the search rings it was lost.
 */
const props = defineProps<{ groupId: number }>();

const { t } = useI18n();
const store = useGroupsStore();

const members = ref<boolean | null>(null);
const busy = ref(false);
const error = ref<string>();

watch(() => props.groupId, async (id) => {
    members.value = null;
    const got = await store.comparison(id);
    if (props.groupId !== id) return;
    members.value = got;
    error.value = got === null ? store.error : undefined;
}, { immediate: true });

async function flip(on: boolean): Promise<void> {
    busy.value = true;
    try {
        const got = await store.saveComparison(props.groupId, on);
        if (got !== null) members.value = got;
        error.value = got === null ? store.error : undefined;
    } finally {
        busy.value = false;
    }
}
</script>

<template>
    <section class="grid gap-2" data-group-comparison>
        <h3 class="flex items-center gap-2 text-xs font-medium text-muted-foreground">
            {{ t("groups.comparison.title") }}
            <Loader2 v-if="busy || members === null" class="size-3.5 animate-spin" />
        </h3>
        <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
                <Label for="group-comparison-members">{{ t("groups.comparison.label") }}</Label>
                <p class="mt-0.5 text-xs text-muted-foreground">{{ t("groups.comparison.hint") }}</p>
            </div>
            <Switch
                id="group-comparison-members"
                :model-value="!!members"
                :disabled="members === null || busy"
                :aria-label="t('groups.comparison.label')"
                @update:model-value="flip(Boolean($event))"
            />
        </div>
        <p v-if="error" class="text-sm text-destructive" role="alert">{{ error }}</p>
    </section>
</template>
