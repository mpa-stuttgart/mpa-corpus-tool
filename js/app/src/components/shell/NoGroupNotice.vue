<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import { RefreshCw, UsersRound } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import { useAuthStore } from "@/stores/auth";

/**
 * What a page that reads in a group shows to somebody in no group
 * (2026-11-06, lib/noGroup): that the account exists, that it belongs to no
 * group yet, and who can change that. The global admin, who may be in no
 * group and still administers every one, is pointed at the groups page.
 * "Check again" asks the server once more — being added does not reach an
 * open page by itself.
 */
const { t } = useI18n();
const auth = useAuthStore();

const name = computed(() => auth.user?.displayName ?? auth.user?.username ?? "");
const checking = ref(false);

async function checkAgain(): Promise<void> {
    if (checking.value) return;
    checking.value = true;
    try {
        await auth.checkAuth();
    } finally {
        checking.value = false;
    }
}
</script>

<template>
    <div class="sheet flex h-full w-full items-center justify-center px-4" data-no-group>
        <div class="grid max-w-md gap-4 text-center">
            <div class="mx-auto rounded-lg bg-primary/10 p-3 text-primary">
                <UsersRound class="size-5" />
            </div>
            <h1 class="text-base font-semibold">{{ t("noGroup.title") }}</h1>
            <p class="text-sm text-muted-foreground">{{ t("noGroup.body", { name }) }}</p>
            <p v-if="auth.user?.isAdmin" class="text-sm text-muted-foreground" data-no-group-admin>
                {{ t("noGroup.admin") }}
            </p>
            <div class="flex flex-wrap justify-center gap-2">
                <Button variant="outline" size="sm" :disabled="checking" @click="checkAgain">
                    <RefreshCw class="size-4" :class="{ 'animate-spin': checking }" />
                    {{ t("noGroup.checkAgain") }}
                </Button>
                <Button v-if="auth.user?.isAdmin" size="sm" as-child>
                    <RouterLink :to="{ name: 'admin-groups' }">{{ t("noGroup.toGroups") }}</RouterLink>
                </Button>
            </div>
        </div>
    </div>
</template>
