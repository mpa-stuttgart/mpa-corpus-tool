<script setup lang="ts">
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useI18n } from "vue-i18n";
import LoginCard from "./LoginCard.vue";

/**
 * Hosts the sign-in / sign-up card in a dialog, from the rail's user button.
 * Since 2026-10-14 the application itself is behind the sign-in (the shell
 * shows the card as the whole page, `LoginGate`), so this is only a fallback.
 */
const open = defineModel<boolean>("open", { default: false });
const { t } = useI18n();

function onSuccess() {
    open.value = false;
}
</script>

<template>
    <Dialog v-model:open="open">
        <DialogContent class="sm:max-w-md border-0 bg-transparent p-0 shadow-none">
            <DialogHeader class="sr-only">
                <DialogTitle>{{ t("auth.login.title") }}</DialogTitle>
            </DialogHeader>
            <LoginCard @success="onSuccess" />
        </DialogContent>
    </Dialog>
</template>
