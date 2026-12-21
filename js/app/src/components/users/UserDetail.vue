<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { Network, ShieldCheck, UsersRound, X } from "@lucide/vue";
import { TooltipButton } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useAdminStore, type AccountGroup, type AdminUserDetail } from "@/stores/admin";

/**
 * The account picked on the users page (2026-11-26), in a sheet to the right
 * of the list: where it comes from, the tool's groups it is in, and what the
 * directory sign-ins said about it.
 *
 * The directory is read only as the person signing in, so a directory
 * group's people are those whose own last sign-in put them in it, each with
 * that date, and a person's directory groups are those of their last
 * sign-in — a record of sign-ins, never a live answer. A person is in a
 * group of the tool directly or through a directory group; both are said.
 * A name picks that account here; a group opens on the groups tab.
 */
const props = defineProps<{ userId: string }>();
const emit = defineEmits<{ close: []; pick: [id: string] }>();

const { t } = useI18n();
const router = useRouter();
const admin = useAdminStore();

const detail = ref<AdminUserDetail | null>(null);
const loading = ref(false);
/** Set when the account is gone (deleted in another tab). */
const missing = ref(false);

async function load(): Promise<void> {
    const id = props.userId;
    loading.value = true;
    try {
        const got = await admin.userDetail(id);
        if (id !== props.userId) return;
        detail.value = got;
        missing.value = got === null;
    } finally {
        loading.value = false;
    }
}

watch(() => props.userId, () => {
    detail.value = null;
    missing.value = false;
    void load();
}, { immediate: true });

defineExpose({ reload: load });

const isGroup = computed(() => detail.value?.kind === "group");
const fromDirectory = computed(() => detail.value?.source === "directory");

function fmtDate(iso: string | null | undefined): string {
    if (!iso) return "";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString();
}

/** The date of a person's last sign-in, said once over their groups. */
const signedIn = computed(() =>
    fmtDate(detail.value?.directoryGroups?.[0]?.seenAt ?? detail.value?.lastSeen));

/** How an account is in a group: its role, and through what. */
function membershipLine(g: AccountGroup): string {
    const role = t(`groups.roles.${g.role}`);
    if (!g.via.length) return role;
    const names = g.via.map((v) => v.username).join(", ");
    return g.direct
        ? t("users.detail.alsoVia", { role, names })
        : t("users.detail.via", { role, names });
}

function openGroup(id: number): void {
    void router.push({ name: "admin-groups", query: { group: String(id) } });
}
</script>

<template>
    <section class="sheet flex w-[22rem] shrink-0 flex-col" data-user-detail>
        <div class="flex items-start gap-2 border-b px-4 py-3">
            <Network v-if="isGroup" class="mt-1 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <div class="min-w-0 flex-1">
                <h2 class="truncate text-base font-medium">{{ detail?.username ?? "…" }}</h2>
                <p
                    v-if="detail && detail.displayName !== detail.username"
                    class="truncate text-xs text-muted-foreground"
                >{{ detail.displayName }}</p>
            </div>
            <TooltipButton
                variant="ghost"
                size="icon-sm"
                data-user-detail-close
                :tooltip="t('users.detail.close')"
                @click="emit('close')"
            >
                <X class="size-3.5" />
            </TooltipButton>
        </div>

        <p v-if="missing" class="p-4 text-sm text-muted-foreground">{{ t("users.detail.gone") }}</p>
        <p v-else-if="!detail && loading" class="p-4 text-sm text-muted-foreground">{{ t("users.loading") }}</p>

        <ScrollArea v-else-if="detail" class="min-h-0 flex-1">
            <div class="grid gap-5 p-4">
                <!-- What the account is. -->
                <dl class="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                    <dt class="text-muted-foreground">{{ t("users.detail.kind") }}</dt>
                    <dd>
                        {{ isGroup ? t("users.directoryGroup")
                            : fromDirectory ? t("users.directoryPerson") : t("users.detail.local") }}
                    </dd>
                    <dt class="text-muted-foreground">{{ t("users.detail.createdAt") }}</dt>
                    <dd>{{ fmtDate(detail.createdAt) }}</dd>
                    <template v-if="fromDirectory && fmtDate(detail.lastSeen)">
                        <dt class="text-muted-foreground">
                            {{ isGroup ? t("users.detail.lastSeenGroup") : t("users.detail.lastSeen") }}
                        </dt>
                        <dd>{{ fmtDate(detail.lastSeen) }}</dd>
                    </template>
                    <template v-if="detail.isAdmin">
                        <dt class="text-muted-foreground">{{ t("users.admin") }}</dt>
                        <dd class="flex items-center gap-1">
                            <ShieldCheck class="size-3.5 text-primary" />{{ t("users.detail.globalAdmin") }}
                        </dd>
                    </template>
                </dl>

                <!-- The tool's groups it is in. -->
                <section class="grid gap-2" data-user-detail-groups>
                    <h3 class="text-xs font-medium text-muted-foreground">{{ t("users.detail.groups") }}</h3>
                    <p
                        v-if="!detail.groups.length"
                        class="rounded-[10px] border border-dashed px-3 py-3 text-sm text-muted-foreground"
                    >{{ t("users.detail.noGroups") }}</p>
                    <ul v-else class="divide-y rounded-[10px] border">
                        <li v-for="g in detail.groups" :key="g.id">
                            <button
                                type="button"
                                class="flex w-full items-start gap-2 px-3 py-1.5 text-left hover:bg-accent/50"
                                :data-user-detail-group="g.id"
                                @click="openGroup(g.id)"
                            >
                                <UsersRound class="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
                                <span class="min-w-0">
                                    <span class="block truncate text-sm">{{ g.name }}</span>
                                    <span class="block truncate text-xs text-muted-foreground">
                                        {{ membershipLine(g) }}
                                    </span>
                                </span>
                            </button>
                        </li>
                    </ul>
                </section>

                <!-- What the directory sign-ins said. -->
                <section v-if="isGroup" class="grid gap-2" data-user-detail-members>
                    <h3 class="text-xs font-medium text-muted-foreground">{{ t("users.detail.members") }}</h3>
                    <p class="text-xs text-muted-foreground">{{ t("users.detail.membersNote") }}</p>
                    <p
                        v-if="!detail.members?.length"
                        class="rounded-[10px] border border-dashed px-3 py-3 text-sm text-muted-foreground"
                    >{{ t("users.detail.noMembers") }}</p>
                    <ul v-else class="divide-y rounded-[10px] border">
                        <li v-for="m in detail.members" :key="m.id">
                            <button
                                type="button"
                                class="flex w-full items-baseline gap-2 px-3 py-1.5 text-left hover:bg-accent/50"
                                @click="emit('pick', m.id)"
                            >
                                <span class="min-w-0 flex-1 truncate text-sm">
                                    {{ m.username }}
                                    <span
                                        v-if="m.displayName !== m.username"
                                        class="text-xs text-muted-foreground"
                                    >{{ m.displayName }}</span>
                                </span>
                                <span class="shrink-0 text-xs text-muted-foreground">
                                    {{ t("users.detail.seenAt", { date: fmtDate(m.seenAt) }) }}
                                </span>
                            </button>
                        </li>
                    </ul>
                </section>
                <section v-else-if="fromDirectory" class="grid gap-2" data-user-detail-directory-groups>
                    <h3 class="text-xs font-medium text-muted-foreground">
                        {{ signedIn
                            ? t("users.detail.directoryGroupsAt", { date: signedIn })
                            : t("users.detail.directoryGroups") }}
                    </h3>
                    <p
                        v-if="!detail.directoryGroups?.length"
                        class="rounded-[10px] border border-dashed px-3 py-3 text-sm text-muted-foreground"
                    >{{ t("users.detail.noDirectoryGroups") }}</p>
                    <ul v-else class="divide-y rounded-[10px] border">
                        <li v-for="g in detail.directoryGroups" :key="g.id">
                            <button
                                type="button"
                                class="flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-accent/50"
                                @click="emit('pick', g.id)"
                            >
                                <Network class="size-3.5 shrink-0 text-muted-foreground" />
                                <span class="truncate">{{ g.username }}</span>
                            </button>
                        </li>
                    </ul>
                </section>
            </div>
        </ScrollArea>
    </section>
</template>
