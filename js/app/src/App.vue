<script setup lang="ts">
import { computed, ref } from "vue";
import { RouterView, useRoute, useRouter } from "vue-router";
import { TooltipProvider } from "@/components/ui/tooltip";
import Workbench from "@/components/workbench/Workbench.vue";
import LoginGate from "@/components/auth/LoginGate.vue";
import ConfirmHost from "@/components/shell/ConfirmHost.vue";
import { gateFor } from "@/lib/sessionGate";
import { useAuthStore } from "@/stores/auth";
import { useSettingsStore } from "@/stores/settings";

// Instantiating the settings store applies the persisted color theme (dark
// class) — here, and not only in the rail, because the sign-in card stands
// before the rail exists and has to wear the same theme.
useSettingsStore();

/**
 * The tool is behind a sign-in (2026-10-14): without a session the shell draws
 * the sign-in card and mounts nothing of the corpus behind it — the workbench,
 * the rail and everything they ask the server for start only once somebody is
 * signed in, and signing out (or a session that expired) brings the card back.
 * The rule is `gateFor` (lib/sessionGate.ts); the two pages open without an
 * account carry `meta.public` on their route and are drawn bare.
 */
const auth = useAuthStore();
const route = useRoute();
const router = useRouter();

const routed = ref(false);
void router.isReady().then(() => (routed.value = true));
void auth.checkAuth();

const gate = computed(() => gateFor({
    sessionChecked: auth.ready,
    routed: routed.value,
    signedIn: auth.isAuthenticated,
    publicRoute: route.meta.public === true,
}));
</script>

<template>
    <TooltipProvider :delay-duration="300">
        <Workbench v-if="gate === 'app'" />
        <!-- A page open without an account, drawn on the desk without the
             rail: the rail's buttons all lead behind the sign-in. -->
        <div
            v-else-if="gate === 'public'"
            class="flex h-screen w-screen overflow-hidden bg-desk p-1.5 text-foreground"
        >
            <main class="relative min-w-0 flex-1">
                <RouterView />
            </main>
        </div>
        <LoginGate v-else-if="gate === 'sign-in'" />
        <div v-else class="h-screen w-screen bg-desk" aria-busy="true" />
        <ConfirmHost />
    </TooltipProvider>
</template>
