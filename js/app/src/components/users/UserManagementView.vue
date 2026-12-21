<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { Loader2, Network, RefreshCw, ShieldCheck, Trash2, UserPlus, UsersRound } from "@lucide/vue";
import { Button, TooltipButton } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import PasswordField from "@/components/auth/PasswordField.vue";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Switch } from "@/components/ui/switch";
import SearchInput from "@/components/search/SearchInput.vue";
import PageHeader from "@/components/shell/PageHeader.vue";
import PeopleTabs from "./PeopleTabs.vue";
import UserDetail from "./UserDetail.vue";
import { useAdminStore, type AdminUser } from "@/stores/admin";
import { useAuthStore } from "@/stores/auth";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * Admin user management page (`/admin/users`). Lists every account, grants or
 * revokes admin, and deletes accounts — the same reach as the admin `/api/admin/users*`
 * endpoints. The server enforces the safety rails (the last admin cannot be
 * demoted/deleted, and an admin cannot delete their own account here); this
 * view surfaces the resulting message. Admin-only (route guard + rail gating).
 *
 * Since 2026-11-06 the list also holds the accounts made at a directory sign-in
 * and the directory groups those people brought along ("Verzeichnisgruppe",
 * never "Gruppe": that word is the tool's own groups). A directory group is
 * added to a group like a person, so it stands in this list like one; it has
 * no admin switch (global admin is a person's) and says how many of its
 * people have signed in. A filter shows one kind at a time.
 *
 * A click on a row opens that account in a sheet to the right
 * (`UserDetail`, 2026-11-26): the tool's groups it is in and what the
 * directory sign-ins said about it. Which one is open stands in the query
 * (`?user=`), so a link can open it and the list keeps the whole width
 * while none is.
 */
const { t } = useI18n();
const router = useRouter();
const route = useRoute();
const admin = useAdminStore();
const auth = useAuthStore();

// Leave if the session loses admin (e.g. demoted in another tab); the route
// guard blocks fresh entries.
watch(
    () => auth.ready && auth.user?.isAdmin,
    (ok) => {
        if (auth.ready && !ok) void router.push({ name: "home" });
    },
);

const users = ref<AdminUser[]>([]);
const loading = ref(false);
const working = ref<string | null>(null);

// Client-side filter over the (fully loaded) user list, like the documents list.
const query = ref("");
type KindFilter = "all" | "person" | "group";
const kindFilter = ref<KindFilter>("all");
/** Whether there is anything from a directory — the kind filter is noise
 *  on an installation without one. */
const hasDirectory = computed(() => users.value.some((u) => u.source === "directory"));
const filteredUsers = computed(() => {
    const q = query.value.trim().toLowerCase();
    return users.value.filter((u) => {
        if (kindFilter.value !== "all" && (u.kind ?? "person") !== kindFilter.value) return false;
        if (!q) return true;
        return u.username.toLowerCase().includes(q)
            || (u.displayName ?? "").toLowerCase().includes(q);
    });
});

function isGroup(u: AdminUser): boolean {
    return u.kind === "group";
}

/** The second line of a row: where the account comes from and, for a
 *  directory account, when it was last seen. */
function subline(u: AdminUser): string {
    if (isGroup(u)) {
        return t("users.directoryGroupLine", { n: u.memberCount ?? 0 }, u.memberCount ?? 0);
    }
    if (u.source === "directory") {
        const seen = u.lastSeen ? fmtDate(u.lastSeen) : "";
        return seen ? t("users.directoryPersonSeen", { date: seen }) : t("users.directoryPerson");
    }
    return fmtDate(u.createdAt) ? t("users.created", { date: fmtDate(u.createdAt) }) : "";
}

// --- the account picked from the list (2026-11-26) -----------------------------
const selectedId = computed(() =>
    typeof route.query.user === "string" && route.query.user ? route.query.user : null);
const detailPanel = ref<InstanceType<typeof UserDetail> | null>(null);

function pick(id: string | null): void {
    if (id === selectedId.value) return;
    const query = { ...route.query };
    if (id) query.user = id;
    else delete query.user;
    void router.replace({ query });
}

async function refresh() {
    loading.value = true;
    admin.error = undefined;
    try {
        users.value = await admin.listUsers();
        await detailPanel.value?.reload();
    } finally {
        loading.value = false;
    }
}

onMounted(() => {
    void refresh();
    // Whether accounts may still be made here (local sign-in on).
    void auth.checkMethods();
});

// --- a new account (2026-10-14) ----------------------------------------------
// Registration is off; until an identity provider makes the accounts, the
// global admin does, here: a name, a first password the person changes
// themselves, and whether it is an admin. It joins no group — that is the
// groups page.
const creating = ref(false);
const newName = ref("");
const newPassword = ref("");
const newAdmin = ref(false);
const created = ref<string>();

function startCreate() {
    creating.value = !creating.value;
    newName.value = "";
    newPassword.value = "";
    newAdmin.value = false;
    created.value = undefined;
}

async function createAccount() {
    if (!newName.value.trim() || !newPassword.value || working.value) return;
    working.value = "new";
    created.value = undefined;
    try {
        const user = await admin.createUser(newName.value.trim(), newPassword.value, newAdmin.value);
        if (user) {
            created.value = t("users.createdAccount", { name: user.username });
            newName.value = "";
            newPassword.value = "";
            newAdmin.value = false;
            await refresh();
        }
    } finally {
        working.value = null;
    }
}

async function toggleAdmin(u: AdminUser, value: boolean) {
    working.value = u.id;
    admin.error = undefined;
    try {
        if (await admin.setUserAdmin(u.id, value)) await refresh();
    } finally {
        working.value = null;
    }
}

async function remove(u: AdminUser) {
    if (working.value) return;
    working.value = u.id;
    admin.error = undefined;
    try {
        if (await admin.deleteUser(u.id)) {
            if (selectedId.value === u.id) pick(null);
            await refresh();
        }
    } finally {
        working.value = null;
    }
}

function fmtDate(iso: string): string {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString();
}
</script>

<template>
    <div class="flex h-full min-h-0 w-full flex-col">
        <PageHeader
            :icon="UsersRound"
            :title="t('rail.usersAndGroups')"
            :note="t('users.count', { n: users.length })"
        >
            <PeopleTabs current="users" />
            <template #actions>
                <TooltipButton
                    v-if="auth.methods.local"
                    size="icon-sm"
                    variant="ghost"
                    data-user-create
                    :tooltip="t('users.create')"
                    @click="startCreate()"
                >
                    <UserPlus />
                </TooltipButton>
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    :tooltip="t('users.refresh')"
                    @click="refresh()"
                >
                    <RefreshCw />
                </TooltipButton>
            </template>
        </PageHeader>

        <div class="flex min-h-0 flex-1 gap-1.5">
            <!-- The list: the whole width until an account is picked. -->
            <section class="sheet flex min-h-0 min-w-0 flex-1 flex-col" data-users-list>
                <form
                    v-if="creating && auth.methods.local"
                    class="flex flex-wrap items-center gap-2 border-b px-3 py-2"
                    data-user-create-form
                    @submit.prevent="createAccount"
                >
                    <Input
                        v-model="newName"
                        class="w-48"
                        autocomplete="off"
                        :aria-label="t('auth.username')"
                        :placeholder="t('auth.username')"
                    />
                    <PasswordField
                        id="new-account-password"
                        v-model="newPassword"
                        class="w-56"
                        autocomplete="new-password"
                        :placeholder="t('users.initialPassword')"
                    />
                    <label class="flex items-center gap-1.5 text-xs text-muted-foreground">
                        <Checkbox v-model="newAdmin" />
                        {{ t("users.admin") }}
                    </label>
                    <Button type="submit" size="sm" :disabled="!newName.trim() || !newPassword || working === 'new'">
                        {{ t("users.createSubmit") }}
                    </Button>
                    <p v-if="created" class="w-full text-xs text-muted-foreground">{{ created }}</p>
                </form>
                <div class="flex flex-wrap items-center gap-2 border-b px-3 py-2">
                    <SearchInput v-model="query" class="min-w-48 flex-1" :placeholder="t('users.searchPlaceholder')" />
                    <div v-if="hasDirectory" class="flex gap-1" role="group" :aria-label="t('users.kindFilter')" data-user-kind-filter>
                        <Button
                            v-for="k in (['all', 'person', 'group'] as const)"
                            :key="k"
                            size="sm"
                            :variant="kindFilter === k ? 'secondary' : 'ghost'"
                            :aria-pressed="kindFilter === k"
                            @click="kindFilter = k"
                        >
                            {{ t(`users.kinds.${k}`) }}
                        </Button>
                    </div>
                </div>
                <p v-if="admin.error" class="px-4 py-2 text-xs text-destructive">{{ admin.error }}</p>

                <ScrollArea class="min-h-0 flex-1">
                    <p
                        v-if="loading && !users.length"
                        class="px-4 py-8 text-center text-sm text-muted-foreground"
                    >
                        {{ t("users.loading") }}
                    </p>
                    <p v-else-if="!users.length" class="px-4 py-8 text-center text-sm text-muted-foreground">
                        {{ t("users.empty") }}
                    </p>
                    <p v-else-if="!filteredUsers.length" class="px-4 py-8 text-center text-sm text-muted-foreground">
                        {{ t("users.noMatches") }}
                    </p>
                    <ul v-else class="divide-y">
                        <li
                            v-for="u in filteredUsers"
                            :key="u.id"
                            class="group flex items-center gap-3 px-4 py-2.5"
                            :class="u.id === selectedId ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/50'"
                            :data-user-row="u.id"
                        >
                            <!-- The name picks the account; the switch and the
                                 bin beside it act on the row. -->
                            <button
                                type="button"
                                class="flex min-w-0 flex-1 items-center gap-3 rounded text-left"
                                data-user-pick
                                :aria-current="u.id === selectedId ? 'true' : undefined"
                                @click="pick(u.id)"
                            >
                                <Network
                                    v-if="isGroup(u)"
                                    class="size-4 shrink-0 text-muted-foreground"
                                    role="img"
                                    :aria-label="t('users.directoryGroup')"
                                />
                                <span class="min-w-0 flex-1">
                                    <span class="flex items-center gap-1.5 truncate text-sm font-medium">
                                        {{ u.username }}
                                        <span
                                            v-if="u.displayName && u.displayName !== u.username"
                                            class="truncate text-xs font-normal text-muted-foreground"
                                        >{{ u.displayName }}</span>
                                        <span v-if="u.id === auth.user?.id" class="text-xs text-muted-foreground">
                                            ({{ t("users.you") }})
                                        </span>
                                        <span
                                            v-if="u.source === 'directory'"
                                            class="shrink-0 rounded-[6px] bg-muted px-1.5 py-px text-[10px] font-medium text-muted-foreground"
                                            data-user-source="directory"
                                        >{{ isGroup(u) ? t("users.directoryGroup") : t("users.directory") }}</span>
                                    </span>
                                    <span v-if="subline(u)" class="block truncate text-xs text-muted-foreground">
                                        {{ subline(u) }}
                                    </span>
                                </span>
                            </button>
                            <label v-if="!isGroup(u)" class="flex items-center gap-1.5 text-xs text-muted-foreground">
                                <ShieldCheck v-if="u.isAdmin" class="size-3.5 text-primary" />
                                {{ t("users.admin") }}
                                <!-- The label beside it reads "Admin" for every row, and
                                     a <label> cannot name a button — so the switch says
                                     WHOSE rights it flips, or a list of them is a list
                                     of identical unnamed switches. -->
                                <Switch
                                    :model-value="u.isAdmin"
                                    :disabled="working === u.id"
                                    :aria-label="t('users.adminToggle', { name: u.username })"
                                    @update:model-value="toggleAdmin(u, $event)"
                                />
                            </label>
                            <TooltipHint
                                :text="u.id === auth.user?.id ? t('users.selfHint') : t('users.delete')"
                            >
                                <button
                                    type="button"
                                    class="shrink-0 rounded p-1 text-muted-foreground opacity-0 transition-opacity hover:text-destructive focus-visible:opacity-100 group-hover:opacity-100 disabled:opacity-40"
                                    :disabled="working === u.id || u.id === auth.user?.id"
                                    :aria-label="t('users.delete')"
                                    @click="remove(u)"
                                >
                                    <Loader2 v-if="working === u.id" class="size-3.5 animate-spin" />
                                    <Trash2 v-else class="size-3.5" />
                                </button>
                            </TooltipHint>
                        </li>
                    </ul>
                </ScrollArea>
            </section>

            <!-- The account picked from it. -->
            <UserDetail
                v-if="selectedId"
                ref="detailPanel"
                :user-id="selectedId"
                @close="pick(null)"
                @pick="pick"
            />
        </div>
    </div>
</template>
