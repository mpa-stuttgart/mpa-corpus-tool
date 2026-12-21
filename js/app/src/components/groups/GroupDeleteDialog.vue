<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Button } from "@/components/ui/button";
import {
    Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import {
    Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import type { GroupSummary } from "@/stores/groups";
import { deleteQuestion } from "./groupRules";

/**
 * Deleting a group that still holds projects (2026-11-13): there is no
 * default group to catch them, so the person names where they go. An empty
 * group needs no dialog; the page asks its plain confirmation.
 */
const props = defineProps<{
    open: boolean;
    group: GroupSummary | null;
    /** The groups the projects may move to (`moveTargets`). */
    targets: GroupSummary[];
}>();
const emit = defineEmits<{
    "update:open": [open: boolean];
    confirm: [target: number];
}>();

const { t } = useI18n();
const target = ref<string>("");

// A fresh choice each time it opens: a target picked for another group is
// not this one's answer.
watch(() => props.open, (open) => {
    if (open) target.value = "";
});

const question = computed(() => {
    if (!props.group) return "";
    const q = deleteQuestion(props.group);
    return q.plural === undefined ? t(q.key, q.values) : t(q.key, q.values, q.plural);
});

function submit(): void {
    if (!target.value) return;
    emit("confirm", Number(target.value));
    emit("update:open", false);
}
</script>

<template>
    <Dialog :open="open" @update:open="emit('update:open', $event)">
        <DialogContent class="sm:max-w-md" data-group-delete-dialog>
            <DialogHeader>
                <DialogTitle>{{ t("confirm.deleteGroup.title") }}</DialogTitle>
                <DialogDescription>{{ question }}</DialogDescription>
            </DialogHeader>
            <div class="grid gap-1.5">
                <Label class="text-xs text-muted-foreground">{{ t("groups.moveTo") }}</Label>
                <Select v-model="target">
                    <SelectTrigger class="w-full" :aria-label="t('groups.moveTo')">
                        <SelectValue :placeholder="t('groups.moveToPlaceholder')" />
                    </SelectTrigger>
                    <SelectContent>
                        <SelectItem v-for="g in targets" :key="g.id" :value="String(g.id)">
                            {{ g.name }}
                        </SelectItem>
                    </SelectContent>
                </Select>
            </div>
            <DialogFooter>
                <Button variant="ghost" @click="emit('update:open', false)">
                    {{ t("actions.cancel") }}
                </Button>
                <Button variant="destructive" :disabled="!target" @click="submit">
                    {{ t("confirm.deleteGroup.action") }}
                </Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>
</template>
