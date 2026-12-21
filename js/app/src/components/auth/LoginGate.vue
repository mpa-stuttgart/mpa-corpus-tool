<script setup lang="ts">
import { onMounted } from "vue";
import LoginCard from "./LoginCard.vue";
import { useAuthStore } from "@/stores/auth";

/**
 * What the application is without a session: the sign-in card, centred on the
 * desk, and nothing of the corpus behind it (2026-10-14). Whether the card
 * offers to register is the server's answer and is asked here, where the card
 * is the whole page.
 */
const auth = useAuthStore();
onMounted(() => void auth.checkMethods());
</script>

<template>
    <main
        data-login-gate
        class="flex min-h-screen w-screen items-center justify-center bg-desk px-4 py-10 text-foreground"
    >
        <LoginCard />
    </main>
</template>
