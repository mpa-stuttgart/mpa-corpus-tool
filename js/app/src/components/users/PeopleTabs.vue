<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

/**
 * The global admin's accounts and groups: one rail entry, two tabs
 * (2026-10-15), one row in both headers — like the comparison tool's modes
 * (`CompareTabs`). The feedback people send from the rail is the third
 * (2026-11-24): what the people who use the tool say about it. What the
 * installation sets for every group is the fourth (2026-12-01). What every group uses, side by side, the fifth
 * (2026-12-16, `UsageView`).
 */
export type PeopleTab = "users" | "groups" | "feedback" | "installation" | "usage";

const props = defineProps<{ current: PeopleTab }>();

const { t } = useI18n();
const router = useRouter();

const ROUTES: Record<PeopleTab, string> = {
    users: "admin-users",
    groups: "admin-groups",
    feedback: "admin-feedback",
    installation: "admin-installation",
    usage: "admin-usage",
};

function go(value: string | number) {
    const tab = String(value) as PeopleTab;
    if (tab !== props.current && ROUTES[tab]) void router.push({ name: ROUTES[tab] });
}
</script>

<template>
    <Tabs :model-value="current" @update:model-value="go">
        <TabsList class="inline-flex h-8 items-center gap-1 rounded-full bg-muted p-0.5">
            <TabsTrigger value="users" class="rounded-full px-3 py-1.5 text-xs">
                {{ t("users.tabs.users") }}
            </TabsTrigger>
            <TabsTrigger value="groups" class="rounded-full px-3 py-1.5 text-xs">
                {{ t("users.tabs.groups") }}
            </TabsTrigger>
            <TabsTrigger value="feedback" class="rounded-full px-3 py-1.5 text-xs">
                {{ t("users.tabs.feedback") }}
            </TabsTrigger>
            <TabsTrigger value="installation" class="rounded-full px-3 py-1.5 text-xs">
                {{ t("users.tabs.installation") }}
            </TabsTrigger>
            <TabsTrigger value="usage" class="rounded-full px-3 py-1.5 text-xs">
                {{ t("users.tabs.usage") }}
            </TabsTrigger>
        </TabsList>
    </Tabs>
</template>
