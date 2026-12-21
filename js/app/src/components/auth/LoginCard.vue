<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import PasswordField from "./PasswordField.vue";
import { useAuthStore, type SignInMethod } from "@/stores/auth";
import { STORAGE_KEYS } from "@/lib/storageKeys";

/**
 * Sign-in / sign-up card. Structure ported from mdeo-cloud's LoginCard, adapted
 * to this app's primitives and the brand mark (favicon). One form toggles
 * between "login" and "signup"; on success it emits so the host (dialog) closes.
 *
 * Registering is offered only where the server says it is open
 * (`auth.registrationOpen`, from `GET /api/auth/methods`): off by default,
 * accounts are made by the global admin (2026-10-14).
 *
 * One tab per way in (2026-11-07, was one form for both): where local and
 * directory sign-in are both on, the person picks which account they type,
 * and the server asks only that way (`method`). The directory tab carries
 * what the installation calls the account (`MPA_DIRECTORY_LABEL`), else
 * "directory account". The tab last used is kept per browser; first time,
 * the directory, which is where most people have their account. With one
 * way on there are no tabs, and a directory-only card says which account.
 * Registering is always a local account.
 */
const emit = defineEmits<{ (e: "success"): void }>();

const { t } = useI18n();
const auth = useAuthStore();

type Mode = "login" | "signup";
const mode = ref<Mode>("login");
const isSignup = computed(() => mode.value === "signup");

const username = ref("");
const password = ref("");
const localError = ref<string>();
const shownError = computed(() => localError.value ?? auth.authError);

const directoryLabel = computed(
    () => auth.methods.directoryLabel || t("auth.login.directoryAccount"),
);
/** Both ways are on: the card shows a tab for each. */
const bothWays = computed(() => auth.methods.local && auth.methods.directory);

function remembered(): SignInMethod {
    try {
        return localStorage.getItem(STORAGE_KEYS.signInMethod) === "local" ? "local" : "directory";
    } catch {
        return "directory";
    }
}
const chosen = ref<SignInMethod>(remembered());
watch(chosen, (value) => {
    localError.value = undefined;
    auth.authError = undefined;
    try {
        localStorage.setItem(STORAGE_KEYS.signInMethod, value);
    } catch {
        // A private window keeps no choice; the card still works.
    }
});

/** The way this sign-in goes, or none where only one is on. */
const method = computed<SignInMethod | undefined>(() => {
    if (isSignup.value) return undefined;
    if (bothWays.value) return chosen.value;
    return auth.methods.directory ? "directory" : auth.methods.local ? "local" : undefined;
});

/** One line under the tabs (or the heading) on what to type. */
const accountHint = computed(() => {
    if (method.value === "directory") {
        return bothWays.value
            ? t("auth.login.hintDirectoryTab")
            : t("auth.login.hintDirectory", { label: directoryLabel.value });
    }
    return method.value === "local" && bothWays.value ? t("auth.login.hintLocal") : "";
});

const headerText = computed(() =>
    isSignup.value ? t("auth.signup.title") : t("auth.login.title"),
);
const submitLabel = computed(() =>
    isSignup.value ? t("auth.signup.submit") : t("auth.login.submit"),
);
const submittingLabel = computed(() =>
    isSignup.value ? t("auth.signup.submitting") : t("auth.login.submitting"),
);
const togglePrompt = computed(() =>
    isSignup.value ? t("auth.signup.togglePrompt") : t("auth.login.togglePrompt"),
);
const toggleAction = computed(() =>
    isSignup.value ? t("auth.signup.toggleAction") : t("auth.login.toggleAction"),
);

async function handleSubmit() {
    if (!username.value || !password.value) {
        localError.value = t("auth.errors.missingFields");
        return;
    }
    localError.value = undefined;
    const result = isSignup.value
        ? await auth.register(username.value, password.value)
        : await auth.login(username.value, password.value, method.value);
    if (result.success) emit("success");
}

function toggleMode() {
    mode.value = isSignup.value ? "login" : "signup";
    localError.value = undefined;
    auth.authError = undefined;
}
</script>

<template>
    <div class="w-full max-w-md space-y-6">
        <div class="rounded-xl border bg-card text-card-foreground shadow-sm">
            <div class="flex flex-col items-center gap-4 p-6 pb-0 text-center">
                <div class="flex items-center justify-center gap-3">
                    <img src="/favicon.svg" alt="" class="size-12" />
                    <p class="text-lg font-semibold tracking-wide text-foreground">
                        {{ t("app.title") }}
                    </p>
                </div>
                <h2 class="text-base font-semibold">{{ headerText }}</h2>
            </div>

            <div v-if="bothWays && !isSignup" class="px-6 pt-4" data-login-methods>
                <Tabs v-model="chosen">
                    <TabsList class="w-full" :aria-label="t('auth.login.methodsAria')">
                        <TabsTrigger value="directory" data-login-method="directory">
                            {{ directoryLabel }}
                        </TabsTrigger>
                        <TabsTrigger value="local" data-login-method="local">
                            {{ t("auth.login.localAccount") }}
                        </TabsTrigger>
                    </TabsList>
                </Tabs>
            </div>

            <div class="p-6 pt-4">
                <form class="space-y-4" @submit.prevent="handleSubmit">
                    <p v-if="accountHint" class="text-sm text-muted-foreground" data-login-hint>
                        {{ accountHint }}
                    </p>
                    <div class="grid gap-2">
                        <Label for="login-username">{{ t("auth.username") }}</Label>
                        <Input
                            id="login-username"
                            v-model="username"
                            type="text"
                            autocomplete="username"
                            :placeholder="t('auth.usernamePlaceholder')"
                        />
                    </div>

                    <div class="grid gap-2">
                        <Label for="login-password">{{ t("auth.password") }}</Label>
                        <PasswordField
                            id="login-password"
                            v-model="password"
                            :autocomplete="isSignup ? 'new-password' : 'current-password'"
                            :placeholder="t('auth.passwordPlaceholder')"
                        />
                    </div>

                    <p v-if="shownError" class="text-sm text-destructive">{{ shownError }}</p>

                    <Button type="submit" class="w-full" :disabled="auth.isAuthenticating">
                        <span v-if="!auth.isAuthenticating">{{ submitLabel }}</span>
                        <span v-else class="animate-pulse">{{ submittingLabel }}</span>
                    </Button>

                    <p
                        v-if="auth.registrationOpen || isSignup"
                        class="text-center text-sm text-muted-foreground"
                    >
                        {{ togglePrompt }}
                        <button
                            type="button"
                            class="font-semibold text-primary underline-offset-4 hover:underline"
                            @click="toggleMode"
                        >
                            {{ toggleAction }}
                        </button>
                    </p>
                </form>
            </div>
        </div>
    </div>
</template>
