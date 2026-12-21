<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Building2, Loader2, UserRound, X } from "@lucide/vue";
import { Button, TooltipButton } from "@/components/ui/button";
import {
    Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
    Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { useAuthStore } from "@/stores/auth";
import { useGroupsStore } from "@/stores/groups";
import { useProjectsStore, type ProjectShare, type ProjectSummary } from "@/stores/projects";
import { shareTargets, shareValue, targetBody } from "./shareTargets";

/**
 * Who else may read or change a project, beyond the group that holds it.
 *
 * A share goes to one account or to one group, for reading or for writing —
 * writing being the files (upload, rename, delete), never the project itself:
 * deleting it and sharing it further stay with the group's admins. Only who
 * manages the project opens this (`permissions.manage`); the routes refuse
 * everybody else anyway.
 *
 * The list is the server's answer after every change, so what stands here is
 * what is in force, not what this dialog thinks it sent.
 */
const props = defineProps<{ project: ProjectSummary | null }>();
const open = defineModel<boolean>("open", { default: false });

const { t } = useI18n();
const auth = useAuthStore();
const groups = useGroupsStore();
const store = useProjectsStore();

const shares = ref<ProjectShare[]>([]);
const loading = ref(false);
const busy = ref(false);
const error = ref<string>();

const target = ref("");
const role = ref<"read" | "write">("read");

const targets = computed(() => shareTargets({
    people: groups.people,
    // Every group, not only the asker's: sharing is how a project reaches a
    // department one is not in.
    groups: groups.names,
    shares: shares.value,
    ownGroupId: props.project?.group?.id,
    selfId: auth.user?.id,
}));
const groupTargets = computed(() => targets.value.filter((x) => x.kind === "group"));
const personTargets = computed(() => targets.value.filter((x) => x.kind === "user"));

watch(open, async (isOpen) => {
    if (!isOpen || !props.project) return;
    error.value = undefined;
    target.value = "";
    role.value = "read";
    loading.value = true;
    try {
        const [list] = await Promise.all([
            store.shares(props.project.id),
            groups.loadPeople(),
            groups.loadNames(),
        ]);
        shares.value = list ?? [];
        if (list === null) error.value = store.error;
    } finally {
        loading.value = false;
    }
}, { immediate: true });

async function apply(value: string, as: "read" | "write"): Promise<void> {
    const project = props.project;
    const body = targetBody(value);
    if (!project || !body || busy.value) return;
    busy.value = true;
    error.value = undefined;
    try {
        const list = await store.share(project.id, body, as);
        if (list) {
            shares.value = list;
            if (value === target.value) target.value = "";
        } else {
            error.value = store.error;
        }
    } finally {
        busy.value = false;
    }
}

async function revoke(share: ProjectShare): Promise<void> {
    const project = props.project;
    if (!project || busy.value) return;
    busy.value = true;
    error.value = undefined;
    try {
        const list = await store.unshare(project.id, share.id);
        if (list) shares.value = list;
        else error.value = store.error;
    } finally {
        busy.value = false;
    }
}

function nameOf(share: ProjectShare): string {
    return share.user?.username ?? share.group?.name ?? "";
}

function changeRole(share: ProjectShare, value: unknown): void {
    const at = shareValue(share);
    if (!at || (value !== "read" && value !== "write") || value === share.role) return;
    void apply(at, value);
}
</script>

<template>
    <Dialog v-model:open="open">
        <DialogContent class="max-h-[90dvh] grid-rows-[auto_minmax(0,1fr)_auto] sm:max-w-lg">
            <DialogHeader>
                <DialogTitle>{{ t("projects.share.title", { name: project?.name ?? "" }) }}</DialogTitle>
                <DialogDescription>
                    {{ project?.group
                        ? t("projects.share.description", { group: project.group.name })
                        : t("projects.share.descriptionNoGroup") }}
                </DialogDescription>
            </DialogHeader>

            <ScrollArea class="-mx-6 min-h-0">
                <div class="grid gap-4 px-6">
                    <!-- Add: who, and how far. One picker for both kinds of
                         target, because a share goes to exactly one. -->
                    <div class="grid gap-1.5">
                        <Label class="text-xs text-muted-foreground">{{ t("projects.share.add") }}</Label>
                        <div class="flex items-center gap-2">
                            <Select v-model="target">
                                <SelectTrigger
                                    class="min-w-0 flex-1"
                                    data-share-target
                                    :aria-label="t('projects.share.target')"
                                >
                                    <SelectValue :placeholder="t('projects.share.target')" />
                                </SelectTrigger>
                                <SelectContent>
                                    <SelectGroup v-if="groupTargets.length">
                                        <SelectLabel>{{ t("groups.plural") }}</SelectLabel>
                                        <SelectItem v-for="x in groupTargets" :key="x.value" :value="x.value">
                                            <Building2 class="size-3.5 text-muted-foreground" />
                                            {{ x.label }}
                                        </SelectItem>
                                    </SelectGroup>
                                    <SelectGroup v-if="personTargets.length">
                                        <SelectLabel>{{ t("projects.share.people") }}</SelectLabel>
                                        <SelectItem v-for="x in personTargets" :key="x.value" :value="x.value">
                                            <UserRound class="size-3.5 text-muted-foreground" />
                                            {{ x.label }}
                                        </SelectItem>
                                    </SelectGroup>
                                    <p
                                        v-if="!targets.length"
                                        class="px-2 py-1.5 text-xs text-muted-foreground"
                                    >
                                        {{ t("projects.share.nobodyLeft") }}
                                    </p>
                                </SelectContent>
                            </Select>
                            <Select v-model="role">
                                <SelectTrigger class="w-32 shrink-0" :aria-label="t('projects.share.role')">
                                    <SelectValue />
                                </SelectTrigger>
                                <SelectContent>
                                    <SelectItem value="read">{{ t("projects.share.roles.read") }}</SelectItem>
                                    <SelectItem value="write">{{ t("projects.share.roles.write") }}</SelectItem>
                                </SelectContent>
                            </Select>
                            <Button
                                class="shrink-0"
                                :disabled="!target || busy"
                                @click="apply(target, role)"
                            >
                                {{ t("projects.share.submit") }}
                            </Button>
                        </div>
                        <p class="text-xs text-muted-foreground">{{ t("projects.share.roleHint") }}</p>
                    </div>

                    <!-- What is in force. -->
                    <div class="grid gap-1.5">
                        <Label class="text-xs text-muted-foreground">{{ t("projects.share.current") }}</Label>
                        <p v-if="loading" class="flex items-center gap-2 py-2 text-sm text-muted-foreground">
                            <Loader2 class="size-4 animate-spin" />
                            {{ t("projects.share.loading") }}
                        </p>
                        <p
                            v-else-if="!shares.length"
                            class="rounded-[10px] border border-dashed px-3 py-3 text-sm text-muted-foreground"
                        >
                            {{ t("projects.share.none") }}
                        </p>
                        <ul v-else class="divide-y rounded-[10px] border" data-share-list>
                            <li
                                v-for="share in shares"
                                :key="share.id"
                                class="flex items-center gap-2 px-3 py-1.5"
                            >
                                <component
                                    :is="share.group ? Building2 : UserRound"
                                    class="size-4 shrink-0 text-muted-foreground"
                                    role="img"
                                    :aria-label="share.group ? t('groups.singular') : t('projects.share.person')"
                                />
                                <span class="min-w-0 flex-1 truncate text-sm">{{ nameOf(share) }}</span>
                                <Select
                                    :model-value="share.role"
                                    :disabled="busy"
                                    @update:model-value="changeRole(share, $event)"
                                >
                                    <SelectTrigger
                                        size="sm"
                                        class="w-28 shrink-0"
                                        :aria-label="t('projects.share.roleOf', { name: nameOf(share) })"
                                    >
                                        <SelectValue />
                                    </SelectTrigger>
                                    <SelectContent>
                                        <SelectItem value="read">{{ t("projects.share.roles.read") }}</SelectItem>
                                        <SelectItem value="write">{{ t("projects.share.roles.write") }}</SelectItem>
                                    </SelectContent>
                                </Select>
                                <TooltipButton
                                    variant="ghost"
                                    size="icon-sm"
                                    :tooltip="t('projects.share.revoke')"
                                    :disabled="busy"
                                    @click="revoke(share)"
                                >
                                    <X class="size-3.5" />
                                </TooltipButton>
                            </li>
                        </ul>
                    </div>

                    <p v-if="error" class="text-sm text-destructive">{{ error }}</p>
                </div>
            </ScrollArea>

            <DialogFooter>
                <Button variant="ghost" @click="open = false">{{ t("actions.close") }}</Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>
</template>
