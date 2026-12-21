<script setup lang="ts">
import { watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { SlidersHorizontal } from "@lucide/vue";
import { ScrollArea } from "@/components/ui/scroll-area";
import PageHeader from "@/components/shell/PageHeader.vue";
import PageShell from "@/components/shell/PageShell.vue";
import PeopleTabs from "@/components/users/PeopleTabs.vue";
import HoldingsEditor from "@/components/groups/HoldingsEditor.vue";
import SearchRings from "@/components/groups/SearchRings.vue";
import ModelOffer from "./ModelOffer.vue";
import { useAuthStore } from "@/stores/auth";

/**
 * What the installation sets for every group that sets nothing itself
 * (`/admin/installation`, 2026-12-01): the description of its holdings, which
 * the standard pipeline's prompts carry, and the search rings every group
 * without its own searches with. The global admin's, a tab beside the
 * accounts, the groups and the feedback. Until then both stood on the group
 * page under whichever group the admin read in, as if they were that group's.
 * Since 2026-12-16 also which models the pickers offer (`ModelOffer`), an
 * installation's choice and no group's.
 */
const { t } = useI18n();
const router = useRouter();
const auth = useAuthStore();

watch(
    () => auth.ready && auth.user?.isAdmin,
    (ok) => {
        if (auth.ready && !ok) void router.push({ name: "home" });
    },
);
</script>

<template>
    <PageShell>
        <template #header>
            <PageHeader :icon="SlidersHorizontal" :title="t('rail.usersAndGroups')">
                <PeopleTabs current="installation" />
            </PageHeader>
        </template>

        <ScrollArea class="min-h-0 flex-1">
            <div class="mx-auto grid max-w-4xl gap-6 p-4" data-installation>
                <HoldingsEditor :group-id="null" />
                <SearchRings :group-id="null" />
                <ModelOffer />
            </div>
        </ScrollArea>
    </PageShell>
</template>
