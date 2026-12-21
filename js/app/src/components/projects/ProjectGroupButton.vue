<script setup lang="ts">
import { computed, ref, useTemplateRef } from "vue";
import { unrefElement } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { Building2, Check } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipHint, TooltipTrigger } from "@/components/ui/tooltip";
import type { CreatableGroup, ProjectSummary } from "@/stores/projects";
import { askConfirm } from "@/lib/confirm";

/**
 * Which group holds a project, in the project's header — and, for whoever may
 * move it, the way to another group.
 *
 * Moving needs both ends: managing this project, and administering the group
 * it goes to (`creatable_groups` is the list of the second). Where there is no
 * other group to go to, the name is only a name.
 */
const props = defineProps<{
    project: ProjectSummary;
    /** The groups the asker administers. */
    groups: CreatableGroup[];
    canMove: boolean;
}>();
const emit = defineEmits<{ move: [groupId: number] }>();

const { t } = useI18n();
const open = ref(false);
/** The trigger, handed to the popover as its reference: under `<Tooltip>` the
 *  trigger anchors the tooltip (the nearest popper context wins), and a
 *  popover without an anchor is placed off-screen. */
const trigger = useTemplateRef("trigger");
const anchor = computed(() => unrefElement(trigger) ?? undefined);

const name = computed(() => props.project.group?.name ?? t("groups.none"));
const others = computed(() => props.groups.filter((g) => g.id !== props.project.group?.id));
const movable = computed(() => props.canMove && others.value.length > 0);

async function pick(group: CreatableGroup): Promise<void> {
    open.value = false;
    if (!(await askConfirm({
        title: t("confirm.moveProject.title"),
        message: t("projects.group.moveConfirm", {
            name: props.project.name, group: group.name }),
        action: t("confirm.moveProject.action"),
    }))) return;
    emit("move", group.id);
}
</script>

<template>
    <Popover v-if="movable" v-model:open="open">
        <Tooltip>
            <TooltipTrigger as-child>
                <PopoverTrigger as-child>
                    <Button
                        ref="trigger"
                        variant="ghost"
                        size="sm"
                        data-project-group
                        class="h-7 max-w-44 gap-1.5 px-2 text-xs text-muted-foreground"
                    >
                        <Building2 class="size-3.5 shrink-0" />
                        <span class="truncate">{{ name }}</span>
                    </Button>
                </PopoverTrigger>
            </TooltipTrigger>
            <TooltipContent v-if="!open">{{ t("projects.group.moveTooltip") }}</TooltipContent>
        </Tooltip>
        <PopoverContent :reference="anchor" align="end" class="w-64 p-1">
            <p class="px-2 pt-1.5 pb-1 text-xs text-muted-foreground">{{ t("projects.group.moveTo") }}</p>
            <ul>
                <li>
                    <div class="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-muted-foreground">
                        <Check class="size-3.5 shrink-0" />
                        <span class="truncate">{{ name }}</span>
                    </div>
                </li>
                <li v-for="g in others" :key="g.id">
                    <button
                        type="button"
                        class="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent"
                        @click="pick(g)"
                    >
                        <span class="size-3.5 shrink-0" />
                        <span class="truncate">{{ g.name }}</span>
                    </button>
                </li>
            </ul>
        </PopoverContent>
    </Popover>
    <TooltipHint v-else :text="t('projects.group.heldBy', { group: name })">
        <span
            data-project-group
            class="flex max-w-44 shrink-0 items-center gap-1.5 px-2 text-xs text-muted-foreground"
        >
            <Building2 class="size-3.5 shrink-0" />
            <span class="truncate">{{ name }}</span>
        </span>
    </TooltipHint>
</template>
