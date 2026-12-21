<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronDown, ChevronRight, Star } from "@lucide/vue";
import FileTypeIcon from "@/components/plugins/FileTypeIcon.vue";
import { GUIDE, indent as indentAt } from "@/lib/tree";
import { useProjectTree, type LevelNode } from "@/composables/useProjectTree";
import type { FileNode } from "@/stores/projects";

/**
 * What a project holds, read-only: folders that open, files that do.
 *
 * The sibling of the admin page's `ProjectTreeNode` and deliberately not the
 * same component. That one is an editing surface — drop targets, rename, move,
 * delete — and this one is a reading surface inside a list that is already
 * dense. Sharing it would mean carrying every one of those affordances through
 * a `readonly` flag into a place where none of them belongs.
 *
 * One LEVEL per instance, read when it is drawn (2026-10-30): the root when
 * the project opens, a folder's entries when the folder opens
 * (`useProjectTree`). It was handed the whole tree, and the whole tree of a
 * mirrored directory took long enough to read as a hang.
 *
 * Folders start CLOSED. They started open once, on the argument that a closed
 * folder hides what the person expanded the project to see — which holds for a
 * three-level tree and fails for a project of thousands of files, where every
 * folder open is a list nobody finds anything in. The way to the file the
 * viewer shows is opened by whoever knows it (the list, from `/api/doc`'s
 * `ancestors`), so it is marked where it sits.
 *
 * Two rules of geometry, both about reading a tree in a narrow rail:
 *
 * - Every disclosure triangle sits in ONE column. The project's own chevron is
 *   a button (`px-3` of the row plus `p-1` of the button), so its 16px glyph
 *   starts at 16px — and that, not the row's padding, is where the first level
 *   has to start.
 * - An open folder draws a guide down its left, from the row that opened it to
 *   the last of its children. Indentation alone asks people to measure; a line
 *   lets them follow.
 *
 * Both measures come from `lib/tree`, which the admin page's tree reads too.
 */
const props = withDefaults(
    defineProps<{
        projectId: number;
        /** The folder this level lists; `null` for the project's root. */
        parentId?: number | null;
        depth?: number;
        primaryId?: number | null;
        /** The file the viewer currently shows, so the tree marks it. */
        openId?: number | null;
    }>(),
    { parentId: null, depth: 0, primaryId: null, openId: null },
);

const emit = defineEmits<{ open: [node: FileNode] }>();

const { t } = useI18n();
const tree = useProjectTree();

const entry = computed(() => tree.level(props.projectId, props.parentId));
const nodes = computed<LevelNode[]>(() => entry.value?.nodes ?? []);

/** Where the first level's icons start: the glyph of the project's own
 *  chevron, which is a button and therefore sits behind the row's padding AND
 *  the button's own. The step and the guide are the shared ones. */
const ROOT = 16;

const indent = computed(() => indentAt(ROOT, props.depth));
/** Where a level still being read says so: one step in, like its entries. */
const childIndent = computed(() => indentAt(ROOT, props.depth + 1));

function opened(node: LevelNode): boolean {
    return tree.isOpen(props.projectId, node.id);
}
/** A folder known to be empty has nothing to open. */
function opens(node: LevelNode): boolean {
    return node.child_count === undefined || node.child_count > 0;
}
</script>

<template>
    <ul>
        <li v-for="node in nodes" :key="node.id">
            <div
                class="group flex cursor-pointer items-center gap-2 py-1.5 pr-3 text-sm hover:bg-accent/50"
                :class="node.id === openId ? 'bg-accent' : ''"
                :style="{ paddingLeft: `${indent}px` }"
                role="button"
                :aria-expanded="node.is_folder && opens(node) ? opened(node) : undefined"
                :data-tree-file="node.is_folder ? undefined : node.id"
                @click="node.is_folder ? tree.toggle(projectId, node.id) : emit('open', node)"
            >
                <component
                    :is="opened(node) ? ChevronDown : ChevronRight"
                    v-if="node.is_folder"
                    class="size-4 shrink-0 text-muted-foreground"
                    :class="opens(node) ? undefined : 'opacity-40'"
                />
                <FileTypeIcon
                    v-else
                    :content-type="node.content_type"
                    :name="node.name"
                    class="size-4 shrink-0 text-muted-foreground"
                />
                <span
                    class="min-w-0 flex-1 truncate"
                    :class="node.is_folder ? 'font-medium' : ''"
                >
                    {{ node.name }}
                </span>
                <!-- The primary is the file the project stands for: the report
                     the row above already shows. Marked, not repeated. -->
                <Star
                    v-if="node.id === primaryId"
                    class="size-3.5 shrink-0 text-muted-foreground"
                    :aria-label="t('sources.tree.primary')"
                />
                <span
                    v-else-if="node.is_folder ? node.child_count : node.parts"
                    class="shrink-0 text-xs tabular-nums text-muted-foreground"
                >
                    {{ node.is_folder ? node.child_count : node.parts }}
                </span>
            </div>
            <div v-if="node.is_folder && opens(node) && opened(node)" class="relative">
                <span
                    class="pointer-events-none absolute inset-y-0 w-px -translate-x-1/2 bg-border"
                    :style="{ left: `${indent + GUIDE}px` }"
                    aria-hidden="true"
                />
                <p
                    v-if="tree.level(projectId, node.id)?.loading"
                    class="py-1 pr-3 text-xs text-muted-foreground"
                    :style="{ paddingLeft: `${childIndent}px` }"
                >
                    {{ t("sources.tree.loading") }}
                </p>
                <p
                    v-else-if="tree.level(projectId, node.id)?.error"
                    class="py-1 pr-3 text-xs text-destructive"
                    :style="{ paddingLeft: `${childIndent}px` }"
                >
                    {{ t("sources.tree.folderFailed") }}
                </p>
                <ProjectTree
                    v-else
                    :project-id="projectId"
                    :parent-id="node.id"
                    :depth="depth + 1"
                    :primary-id="primaryId"
                    :open-id="openId"
                    @open="emit('open', $event)"
                />
            </div>
        </li>
    </ul>
</template>
