<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { Building2, UserRound, LogOut, ChevronDown, ChevronUp } from "@lucide/vue";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogClose } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import PasswordField from "./PasswordField.vue";
import { useAuthStore } from "@/stores/auth";

/**
 * Account menu. Structure ported from mdeo-cloud's AccountDialog, adapted to
 * this app's primitives (the change-password section is an inline toggle instead of
 * a Collapsible component). Reads/writes through the shared auth store.
 */
const open = defineModel<boolean>("open", { default: false });

const { t } = useI18n();
const auth = useAuthStore();

const username = computed(() => auth.user?.displayName ?? auth.user?.username ?? t("auth.unknownUser"));
/** The groups this account is in, by name, with its role in each. */
const groups = computed(() =>
    [...(auth.user?.groups ?? [])].sort((a, b) => a.name.localeCompare(b.name)));

const passwordOpen = ref(false);
/** Signed in with a directory account (2026-11-06). */
const fromDirectory = computed(() => auth.user?.source === "directory");
const currentPassword = ref("");
const newPassword = ref("");
const confirmPassword = ref("");
const passwordError = ref<string>();
const passwordSuccess = ref<string>();
const isUpdating = ref(false);
const isLoggingOut = ref(false);

async function handlePasswordChange() {
    if (isUpdating.value) return;
    passwordError.value = undefined;
    passwordSuccess.value = undefined;

    if (!currentPassword.value || !newPassword.value) {
        passwordError.value = t("auth.errors.missingFields");
        return;
    }
    if (newPassword.value !== confirmPassword.value) {
        passwordError.value = t("auth.errors.passwordsMismatch");
        return;
    }

    isUpdating.value = true;
    try {
        const result = await auth.changePassword(currentPassword.value, newPassword.value);
        if (!result.success) {
            passwordError.value = result.error;
            return;
        }
        passwordSuccess.value = t("auth.account.passwordUpdated");
        currentPassword.value = "";
        newPassword.value = "";
        confirmPassword.value = "";
    } finally {
        isUpdating.value = false;
    }
}

async function handleLogout() {
    if (isLoggingOut.value) return;
    isLoggingOut.value = true;
    try {
        await auth.logout();
        open.value = false;
        // Start over from the sign-in card with nothing of this session left
        // in memory — the open chat, the projects, the search — for whoever
        // signs in next on this browser.
        window.location.reload();
    } finally {
        isLoggingOut.value = false;
    }
}
</script>

<template>
    <Dialog v-model:open="open">
        <DialogContent class="sm:max-w-md">
            <DialogHeader>
                <DialogTitle>{{ t("auth.account.title") }}</DialogTitle>
            </DialogHeader>

            <div class="space-y-5">
                <div class="flex items-center gap-4 rounded-xl border bg-muted/40 p-4">
                    <div class="rounded-lg bg-primary/10 p-3 text-primary">
                        <UserRound class="size-5" />
                    </div>
                    <div>
                        <p class="text-sm font-semibold text-foreground">{{ username }}</p>
                        <p class="text-xs text-muted-foreground">
                            {{ fromDirectory ? t("auth.account.signedInDirectory") : t("auth.account.signedIn") }}
                        </p>
                    </div>
                </div>

                <!-- Where this account belongs: which groups' projects it
                     reads, and in which it is an admin. -->
                <div class="grid gap-1.5" data-account-groups>
                    <p class="text-xs font-medium text-muted-foreground">{{ t("groups.yours") }}</p>
                    <p v-if="!groups.length" class="text-sm text-muted-foreground">
                        {{ t("groups.yoursNone") }}
                    </p>
                    <ul v-else class="divide-y rounded-[10px] border">
                        <li
                            v-for="g in groups"
                            :key="g.id"
                            class="flex items-center gap-2 px-3 py-1.5 text-sm"
                        >
                            <Building2 class="size-3.5 shrink-0 text-muted-foreground" />
                            <span class="min-w-0 flex-1 truncate">{{ g.name }}</span>
                            <span class="shrink-0 text-xs text-muted-foreground">
                                {{ t(`groups.roles.${g.role}`) }}
                            </span>
                        </li>
                    </ul>
                </div>

                <!-- A directory account's password is the directory's: there
                     is nothing to change here (2026-11-06). -->
                <div v-if="!fromDirectory">
                    <Button variant="outline" class="w-full" @click="passwordOpen = !passwordOpen">
                        <component :is="passwordOpen ? ChevronUp : ChevronDown" class="size-4" />
                        <span>{{ t("auth.account.changePassword") }}</span>
                    </Button>

                    <form v-if="passwordOpen" class="mt-4 space-y-4" @submit.prevent="handlePasswordChange">
                        <div class="grid gap-2">
                            <Label for="current-password">{{ t("auth.account.currentPassword") }}</Label>
                            <PasswordField
                                id="current-password"
                                v-model="currentPassword"
                                autocomplete="current-password"
                                placeholder="••••••••"
                            />
                        </div>
                        <div class="grid gap-2">
                            <Label for="new-password">{{ t("auth.account.newPassword") }}</Label>
                            <PasswordField id="new-password" v-model="newPassword" autocomplete="new-password" />
                        </div>
                        <div class="grid gap-2">
                            <Label for="confirm-password">{{ t("auth.account.confirmPassword") }}</Label>
                            <PasswordField
                                id="confirm-password"
                                v-model="confirmPassword"
                                autocomplete="new-password"
                                :placeholder="t('auth.account.confirmPlaceholder')"
                            />
                        </div>

                        <p v-if="passwordError" class="text-sm text-destructive">{{ passwordError }}</p>
                        <p
                            v-if="passwordSuccess"
                            class="rounded-lg border border-emerald-400/40 bg-emerald-400/10 px-4 py-2 text-sm text-emerald-600 dark:text-emerald-400"
                        >
                            {{ passwordSuccess }}
                        </p>

                        <Button type="submit" class="w-full" :disabled="isUpdating">
                            <span v-if="!isUpdating">{{ t("auth.account.updatePassword") }}</span>
                            <span v-else class="animate-pulse">{{ t("auth.account.updating") }}</span>
                        </Button>
                    </form>
                </div>

                <div class="flex flex-wrap justify-between gap-3">
                    <Button type="button" variant="destructive" class="flex-1" :disabled="isLoggingOut" @click="handleLogout">
                        <LogOut class="size-4" />
                        <span>{{ isLoggingOut ? t("auth.account.loggingOut") : t("auth.account.logout") }}</span>
                    </Button>
                    <DialogClose as-child>
                        <Button type="button" variant="ghost" class="flex-1">{{ t("actions.close") }}</Button>
                    </DialogClose>
                </div>
            </div>
        </DialogContent>
    </Dialog>
</template>
