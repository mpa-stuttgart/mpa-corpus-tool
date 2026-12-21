<script setup lang="ts">
import { computed, inject } from "vue";
import { useI18n } from "vue-i18n";
import { Folder } from "@lucide/vue";
import TreeNameInput from "./TreeNameInput.vue";
import { fileTreeKey } from "./treeContext";
import { indent as indentAt } from "@/lib/tree";

/**
 * A folder while it is still only a name.
 *
 * The last `window.prompt` on this page was here: a dialog in the middle of
 * the screen asking for a name, with no sign of WHERE the folder would end up.
 * The row answers that by existing — it stands in the group it will belong to,
 * at the level it will sit at, and it is the same field a rename uses, because
 * naming a thing and renaming it are the same act at different times.
 *
 * It is always the LAST row of its group. A folder that does not exist yet has
 * no place among its siblings to defend, and the one it gets on the next
 * listing is the one the order gives it.
 */
const props = defineProps<{
    depth: number;
    /** The names of the group it is joining. */
    taken: string[];
}>();

const { t } = useI18n();
const tree = inject(fileTreeKey)!;

/** The admin tree has no row above it to line up with — see
 *  {@link ProjectTreeNode}. */
const ROOT = 4;

const indent = computed(() => indentAt(ROOT, props.depth));
</script>

<template>
    <div
        class="relative flex items-center gap-2 rounded-md py-1.5 pr-2 text-sm"
        :style="{ paddingLeft: `${indent}px` }"
    >
        <Folder class="text-muted-foreground size-4 shrink-0" />
        <TreeNameInput
            name=""
            :taken="taken"
            :placeholder="t('projects.folder.placeholder')"
            @submit="tree.create($event)"
            @cancel="tree.create()"
        />
    </div>
</template>
