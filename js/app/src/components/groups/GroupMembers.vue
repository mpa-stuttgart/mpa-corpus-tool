<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2, Network, ShieldCheck, X } from "@lucide/vue";
import { Button, TooltipButton } from "@/components/ui/button";
import {
    Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { TooltipHint } from "@/components/ui/tooltip";
import { useAuthStore } from "@/stores/auth";
import { useGroupsStore, type GroupDetail, type GroupRole } from "@/stores/groups";
import { addablePeople } from "./groupRules";

/**
 * Who is in one group, and as what (2026-10-15): the list of its members with
 * their role, and a row to add an existing account. One component for the
 * two places a group is staffed — the global admin's groups tab, and the
 * Mitglieder tab of the projects page for the admins of the group one reads
 * in. Members are existing accounts, picked by name (`/api/people`).
 *
 * A member may be a directory group (2026-11-06): it stands for everybody in
 * it, and under its row stand the people the tool knows to be in it — those
 * who have signed in since it came along. Who else is in it only the
 * directory knows.
 */
const props = defineProps<{ groupId: number }>();
const emit = defineEmits<{ changed: [detail: GroupDetail] }>();

const { t } = useI18n();
const auth = useAuthStore();
const store = useGroupsStore();

const detail = ref<GroupDetail | null>(null);
const loading = ref(false);
const working = ref(false);
const newMember = ref("");
const newRole = ref<GroupRole>("member");

async function load(): Promise<void> {
    const id = props.groupId;
    loading.value = true;
    try {
        const got = await store.detail(id);
        if (props.groupId === id) {
            detail.value = got;
            if (got) emit("changed", got);
        }
    } finally {
        loading.value = false;
    }
}

onMounted(() => {
    void store.loadPeople();
});
watch(() => props.groupId, () => {
    detail.value = null;
    newMember.value = "";
    void load();
}, { immediate: true });

const addable = computed(() => addablePeople(store.people, detail.value?.members ?? []));

async function addMember(): Promise<void> {
    if (!newMember.value || working.value) return;
    working.value = true;
    try {
        if (await store.setMember(props.groupId, newMember.value, newRole.value)) {
            newMember.value = "";
            newRole.value = "member";
            await load();
        }
    } finally {
        working.value = false;
    }
}

async function setRole(userId: string, role: unknown): Promise<void> {
    if ((role !== "member" && role !== "admin") || working.value) return;
    working.value = true;
    try {
        if (await store.setMember(props.groupId, userId, role)) await load();
    } finally {
        working.value = false;
    }
}

async function removeMember(userId: string): Promise<void> {
    if (working.value) return;
    working.value = true;
    try {
        if (await store.removeMember(props.groupId, userId)) await load();
    } finally {
        working.value = false;
    }
}

defineExpose({ detail, reload: load });
</script>

<template>
    <section class="grid gap-2">
        <h3 class="flex items-center gap-2 text-xs font-medium text-muted-foreground">
            {{ t("groups.membersTitle") }}
            <Loader2 v-if="working || loading" class="size-3.5 animate-spin" />
        </h3>
        <ul class="divide-y rounded-[10px] border" data-group-members>
            <li
                v-for="m in detail?.members ?? []"
                :key="m.user_id"
                class="flex flex-wrap items-center gap-2 px-3 py-1.5"
                :data-member-kind="m.kind ?? 'person'"
            >
                <span class="flex min-w-0 flex-1 items-center gap-1.5 truncate text-sm">
                    <TooltipHint v-if="m.kind === 'group'" :text="t('groups.directoryGroupHint')">
                        <Network
                            class="size-3.5 shrink-0 text-muted-foreground"
                            role="img"
                            :aria-label="t('users.directoryGroup')"
                        />
                    </TooltipHint>
                    {{ m.username }}
                    <span v-if="m.user_id === auth.user?.id" class="text-xs text-muted-foreground">
                        ({{ t("users.you") }})
                    </span>
                    <TooltipHint v-if="m.is_global_admin" :text="t('groups.globalAdminHint')">
                        <ShieldCheck
                            class="size-3.5 shrink-0 text-primary"
                            role="img"
                            :aria-label="t('groups.globalAdmin')"
                        />
                    </TooltipHint>
                </span>
                <Select
                    :model-value="m.role"
                    :disabled="working"
                    @update:model-value="setRole(m.user_id, $event)"
                >
                    <SelectTrigger
                        size="sm"
                        class="w-40 shrink-0"
                        :aria-label="t('groups.roleOf', { name: m.username })"
                    >
                        <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                        <SelectItem value="member">{{ t("groups.roles.member") }}</SelectItem>
                        <SelectItem value="admin">{{ t("groups.roles.admin") }}</SelectItem>
                    </SelectContent>
                </Select>
                <TooltipButton
                    variant="ghost"
                    size="icon-sm"
                    :tooltip="t('groups.removeMember', { name: m.username })"
                    :disabled="working"
                    @click="removeMember(m.user_id)"
                >
                    <X class="size-3.5" />
                </TooltipButton>
                <p
                    v-if="m.kind === 'group'"
                    class="w-full truncate pl-5 text-xs text-muted-foreground"
                    data-directory-members
                >
                    {{ m.members?.length
                        ? t("groups.directoryKnown", { names: m.members.map((p) => p.username).join(", ") })
                        : t("groups.directoryNobodyYet") }}
                </p>
            </li>
            <li
                v-if="detail && !detail.members.length"
                class="px-3 py-3 text-sm text-muted-foreground"
            >
                {{ t("groups.noMembers") }}
            </li>
        </ul>
        <!-- Add an existing account. -->
        <form class="flex items-center gap-2" @submit.prevent="addMember">
            <Select v-model="newMember">
                <SelectTrigger
                    class="min-w-0 flex-1"
                    data-group-add-member
                    :aria-label="t('groups.addMember')"
                >
                    <SelectValue :placeholder="t('groups.addMemberPlaceholder')" />
                </SelectTrigger>
                <SelectContent>
                    <SelectItem v-for="p in addable" :key="p.id" :value="p.id">
                        <span class="flex items-center gap-1.5">
                            <Network
                                v-if="p.kind === 'group'"
                                class="size-3.5 shrink-0 text-muted-foreground"
                                aria-hidden="true"
                            />
                            {{ p.username }}
                            <span v-if="p.kind === 'group'" class="text-xs text-muted-foreground">
                                · {{ t("users.directoryGroup") }}
                            </span>
                        </span>
                    </SelectItem>
                    <p
                        v-if="!addable.length"
                        class="px-2 py-1.5 text-xs text-muted-foreground"
                    >
                        {{ t("groups.nobodyLeft") }}
                    </p>
                </SelectContent>
            </Select>
            <Select v-model="newRole">
                <SelectTrigger class="w-40 shrink-0" :aria-label="t('groups.role')">
                    <SelectValue />
                </SelectTrigger>
                <SelectContent>
                    <SelectItem value="member">{{ t("groups.roles.member") }}</SelectItem>
                    <SelectItem value="admin">{{ t("groups.roles.admin") }}</SelectItem>
                </SelectContent>
            </Select>
            <Button type="submit" class="shrink-0" :disabled="!newMember || working">
                {{ t("groups.addMember") }}
            </Button>
        </form>
        <p class="text-xs text-muted-foreground">{{ t("groups.rolesHint") }}</p>
    </section>
</template>
