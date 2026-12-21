<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAuthStore } from "@/stores/auth";

/**
 * The comparison tool's working modes, one row in every header of it: the
 * live comparison, the question catalogs, and the methods the answers are
 * retrieved from. It was a pair written out twice (direct and catalogs, each
 * page knowing the other's route); a third tab made that three copies of a
 * routing table, so the table lives here.
 *
 * The catalogues and the methods are the global admin's; a group's admin or
 * member compares directly and sees no tabs at all (2026-12-14).
 */
export type CompareTab = "direct" | "catalogs" | "methods";

const props = defineProps<{ current: CompareTab }>();

const { t } = useI18n();
const router = useRouter();
const auth = useAuthStore();

const ROUTES: Record<CompareTab, string> = {
    direct: "compare",
    catalogs: "compare-catalogs",
    methods: "compare-methods",
};

function go(value: string | number) {
    const tab = String(value) as CompareTab;
    if (tab !== props.current && ROUTES[tab]) void router.push({ name: ROUTES[tab] });
}
</script>

<template>
    <Tabs v-if="auth.user?.isAdmin" :model-value="current" @update:model-value="go">
        <TabsList class="inline-flex h-8 items-center gap-1 rounded-full bg-muted p-0.5">
            <TabsTrigger value="direct" class="rounded-full px-3 py-1.5 text-xs">
                {{ t("evalLab.tabs.direct") }}
            </TabsTrigger>
            <TabsTrigger value="catalogs" class="rounded-full px-3 py-1.5 text-xs">
                {{ t("evalLab.tabs.catalogs") }}
            </TabsTrigger>
            <TabsTrigger value="methods" class="rounded-full px-3 py-1.5 text-xs">
                {{ t("evalLab.tabs.methods") }}
            </TabsTrigger>
        </TabsList>
    </Tabs>
</template>
