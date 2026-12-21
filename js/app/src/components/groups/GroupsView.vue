<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import {
    Check, FolderTree, Loader2, Pencil, Plus, RefreshCw, Trash2, UsersRound,
} from "@lucide/vue";
import { Button, TooltipButton } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import PageHeader from "@/components/shell/PageHeader.vue";
import PeopleTabs from "@/components/users/PeopleTabs.vue";
import { useAuthStore } from "@/stores/auth";
import { useGroupsStore, type GroupDetail, type GroupSummary } from "@/stores/groups";
import GroupDeleteDialog from "./GroupDeleteDialog.vue";
import GroupMembers from "./GroupMembers.vue";
import { deletable, deleteQuestion, moveTargets } from "./groupRules";
import { askConfirm } from "@/lib/confirm";

/**
 * The access groups (`/admin/groups`, 2026-10-14): which department's people
 * read and change which projects.
 *
 * Two sheets, the list and the one group picked from it. The global admin's
 * since 2026-10-15, the second tab of "Benutzer und Gruppen" (`PeopleTabs`):
 * every group, made, renamed, deleted and staffed here. A group's admin staffs
 * the group they read in on the projects page (`GroupMembers` there).
 * Members are existing accounts, picked by name (`/api/people`); accounts are
 * made on the users tab.
 *
 * The word for the thing comes from the catalogue (`groups.*`) and from
 * nowhere else: it may change.
 */
const { t, n } = useI18n();
const router = useRouter();
const route = useRoute();
const auth = useAuthStore();
const store = useGroupsStore();

// Leave if the session loses the right (demoted in another tab); the route
// guard blocks fresh entries.
watch(() => auth.ready && !!auth.user?.isAdmin, (ok) => {
    if (auth.ready && !ok) void router.push({ name: "home" });
});

const selectedId = ref<number | null>(null);
/** What `GroupMembers` last loaded for the picked group: its projects too. */
const detail = ref<GroupDetail | null>(null);
const working = ref(false);

const selected = computed<GroupSummary | null>(() =>
    store.groups.find((g) => g.id === selectedId.value) ?? null);

const members = ref<InstanceType<typeof GroupMembers> | null>(null);

/** A group asked for by link (`?group=`, the users page's detail panel). */
function askedFor(): number | null {
    const id = Number(route.query.group);
    return Number.isInteger(id) && store.groups.some((g) => g.id === id) ? id : null;
}

async function refresh(): Promise<void> {
    await store.load();
    if (selectedId.value === null) selectedId.value = askedFor();
    if (selectedId.value === null || !selected.value) {
        selectedId.value = store.groups[0]?.id ?? null;
    }
    await members.value?.reload();
}

onMounted(() => {
    void refresh();
});

function onMembers(got: GroupDetail): void {
    if (got.id === selectedId.value) detail.value = got;
}

function pick(group: GroupSummary): void {
    if (selectedId.value === group.id) return;
    selectedId.value = group.id;
    detail.value = null;
    renaming.value = false;
}

// --- creating ------------------------------------------------------------------
const creating = ref(false);
const newName = ref("");
const newDescription = ref("");

function startCreate(): void {
    creating.value = true;
    newName.value = "";
    newDescription.value = "";
}

async function create(): Promise<void> {
    const name = newName.value.trim();
    if (!name || working.value) return;
    working.value = true;
    try {
        const made = await store.create(name, newDescription.value);
        if (made) {
            creating.value = false;
            selectedId.value = made.id;
        }
    } finally {
        working.value = false;
    }
}

// --- renaming ------------------------------------------------------------------
const renaming = ref(false);
const editName = ref("");
const editDescription = ref("");

function startRename(): void {
    if (!selected.value) return;
    editName.value = selected.value.name;
    editDescription.value = selected.value.description ?? "";
    renaming.value = true;
}

async function saveRename(): Promise<void> {
    const group = selected.value;
    const name = editName.value.trim();
    if (!group || !name || working.value) return;
    working.value = true;
    try {
        const ok = await store.update(group.id, {
            name, description: editDescription.value.trim() || null,
        });
        if (ok) renaming.value = false;
    } finally {
        working.value = false;
    }
}

// --- deleting ------------------------------------------------------------------
const note = ref<string>();
/** The group whose projects need a new group, while the dialog asks where. */
const moving = ref<GroupSummary | null>(null);
const targets = computed(() => moving.value ? moveTargets(store.groups, moving.value) : []);

async function remove(): Promise<void> {
    const group = selected.value;
    if (!group || !deletable(group, store.groups, store.canCreate) || working.value) return;
    if (group.project_count) {
        // Its projects need a group to go to: the dialog asks which.
        moving.value = group;
        return;
    }
    const question = deleteQuestion(group);
    if (!(await askConfirm({
        title: t("confirm.deleteGroup.title"),
        message: t(question.key, question.values),
        action: t("confirm.deleteGroup.action"),
        destructive: true,
    }))) return;
    await removeInto(group, null);
}

async function removeInto(group: GroupSummary, targetId: number | null): Promise<void> {
    const target = store.groups.find((g) => g.id === targetId) ?? null;
    working.value = true;
    try {
        const moved = await store.remove(group.id, targetId);
        if (moved !== null) {
            note.value = moved
                ? t("groups.deletedMoved", { name: group.name, n: moved, target: target?.name ?? "" }, moved)
                : t("groups.deleted", { name: group.name });
            selectedId.value = null;
            detail.value = null;
            await refresh();
        }
    } finally {
        working.value = false;
    }
}

/** The projects page reads in one group; a project of another one moves the
 *  page there (`ProjectsView`, a 409 `other_group`). */
function openProject(id: number): void {
    void router.push({ name: "projects", query: { project: String(id) } });
}
</script>

<template>
    <div class="flex h-full min-h-0 w-full flex-col">
        <PageHeader
            :icon="UsersRound"
            :title="t('rail.usersAndGroups')"
            :note="t('groups.count', { n: store.groups.length }, store.groups.length)"
        >
            <PeopleTabs current="groups" />
            <template #actions>
                <TooltipButton
                    v-if="store.canCreate"
                    size="icon-sm"
                    variant="ghost"
                    data-group-create
                    :tooltip="t('groups.create')"
                    @click="startCreate()"
                >
                    <Plus />
                </TooltipButton>
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    :tooltip="t('groups.refresh')"
                    @click="refresh()"
                >
                    <RefreshCw />
                </TooltipButton>
            </template>
        </PageHeader>

        <div class="flex min-h-0 flex-1 gap-1.5">
            <!-- The list. -->
            <section class="sheet flex w-72 shrink-0 flex-col" data-groups-list>
                <form
                    v-if="creating"
                    class="grid gap-2 border-b p-3"
                    @submit.prevent="create"
                >
                    <Label for="group-new-name" class="text-xs text-muted-foreground">
                        {{ t("groups.name") }}
                    </Label>
                    <Input
                        id="group-new-name"
                        v-model="newName"
                        :placeholder="t('groups.namePlaceholder')"
                        autofocus
                    />
                    <Input v-model="newDescription" :placeholder="t('groups.descriptionPlaceholder')" />
                    <div class="flex justify-end gap-2">
                        <Button type="button" variant="ghost" size="sm" @click="creating = false">
                            {{ t("actions.cancel") }}
                        </Button>
                        <Button type="submit" size="sm" :disabled="!newName.trim() || working">
                            {{ t("groups.createSubmit") }}
                        </Button>
                    </div>
                </form>
                <ScrollArea class="min-h-0 flex-1">
                    <p
                        v-if="store.loading && !store.groups.length"
                        class="p-4 text-sm text-muted-foreground"
                    >
                        {{ t("groups.loading") }}
                    </p>
                    <p v-else-if="!store.groups.length" class="p-4 text-sm text-muted-foreground">
                        {{ t("groups.empty") }}
                    </p>
                    <ul class="p-1">
                        <li v-for="g in store.groups" :key="g.id">
                            <button
                                type="button"
                                class="w-full rounded-md px-2 py-1.5 text-left text-sm"
                                :class="g.id === selectedId
                                    ? 'bg-accent text-accent-foreground'
                                    : 'hover:bg-muted/60'"
                                :data-group-id="g.id"
                                @click="pick(g)"
                            >
                                <span class="flex min-w-0 items-center gap-1.5">
                                    <span class="block truncate font-medium">{{ g.name }}</span>
                                </span>
                                <span class="block truncate text-xs text-muted-foreground">
                                    {{ t("groups.members", { n: n(g.member_count) }, g.member_count) }}
                                    ·
                                    {{ t("groups.projects", { n: n(g.project_count) }, g.project_count) }}
                                </span>
                            </button>
                        </li>
                    </ul>
                </ScrollArea>
            </section>

            <!-- The group picked from it. -->
            <section class="sheet flex min-w-0 flex-1 flex-col" data-group-detail>
                <p v-if="store.error" class="border-b px-4 py-2 text-xs text-destructive">
                    {{ store.error }}
                </p>
                <p v-if="note" class="border-b px-4 py-2 text-xs text-muted-foreground">{{ note }}</p>

                <div
                    v-if="!selected"
                    class="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground"
                >
                    {{ t("groups.pick") }}
                </div>
                <template v-else>
                    <!-- Name, description, and what the global admin may do
                         to the group itself. -->
                    <div class="flex items-start gap-2 border-b px-4 py-3">
                        <form
                            v-if="renaming"
                            class="grid min-w-0 flex-1 gap-2"
                            @submit.prevent="saveRename"
                        >
                            <Input v-model="editName" :aria-label="t('groups.name')" />
                            <Input
                                v-model="editDescription"
                                :aria-label="t('groups.description')"
                                :placeholder="t('groups.descriptionPlaceholder')"
                            />
                            <div class="flex gap-2">
                                <Button type="submit" size="sm" :disabled="!editName.trim() || working">
                                    <Check class="size-3.5" />
                                    {{ t("groups.save") }}
                                </Button>
                                <Button type="button" variant="ghost" size="sm" @click="renaming = false">
                                    {{ t("actions.cancel") }}
                                </Button>
                            </div>
                        </form>
                        <div v-else class="min-w-0 flex-1">
                            <h2 class="truncate text-base font-medium">{{ selected.name }}</h2>
                            <p class="truncate text-xs text-muted-foreground">
                                {{ selected.description || t("groups.noDescription") }}
                            </p>
                        </div>
                        <Loader2 v-if="working" class="mt-1 size-4 animate-spin text-muted-foreground" />
                        <template v-if="store.canCreate && !renaming">
                            <TooltipButton
                                variant="ghost"
                                size="icon-sm"
                                :tooltip="t('groups.rename')"
                                @click="startRename()"
                            >
                                <Pencil class="size-3.5" />
                            </TooltipButton>
                            <TooltipButton
                                variant="ghost"
                                size="icon-sm"
                                data-group-delete
                                :tooltip="deletable(selected, store.groups, store.canCreate)
                                    ? t('groups.delete') : t('groups.lastHoldsProjects')"
                                :disabled="!deletable(selected, store.groups, store.canCreate) || working"
                                @click="remove()"
                            >
                                <Trash2 class="size-3.5" />
                            </TooltipButton>
                        </template>
                    </div>

                    <ScrollArea class="min-h-0 flex-1">
                        <div class="grid gap-6 p-4">
                            <!-- Who is in it. -->
                            <GroupMembers ref="members" :group-id="selected.id" @changed="onMembers" />

                            <!-- What it holds. -->
                            <section class="grid gap-2">
                                <h3 class="text-xs font-medium text-muted-foreground">
                                    {{ t("groups.projectsTitle") }}
                                </h3>
                                <p
                                    v-if="detail && !detail.projects.length"
                                    class="rounded-[10px] border border-dashed px-3 py-3 text-sm text-muted-foreground"
                                >
                                    {{ t("groups.noProjects") }}
                                </p>
                                <ul v-else class="divide-y rounded-[10px] border">
                                    <li v-for="p in detail?.projects ?? []" :key="p.id">
                                        <button
                                            type="button"
                                            class="flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-accent/50"
                                            @click="openProject(p.id)"
                                        >
                                            <FolderTree class="size-3.5 shrink-0 text-muted-foreground" />
                                            <span class="truncate">{{ p.name }}</span>
                                        </button>
                                    </li>
                                </ul>
                            </section>
                        </div>
                    </ScrollArea>
                </template>
            </section>
        </div>
        <GroupDeleteDialog
            :open="moving !== null"
            :group="moving"
            :targets="targets"
            @update:open="(open) => { if (!open) moving = null; }"
            @confirm="(target) => { const g = moving; moving = null; if (g) void removeInto(g, target); }"
        />
    </div>
</template>
