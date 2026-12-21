<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { pendingConfirm } from "@/lib/confirm";

/** The one dialog every `askConfirm` is answered in (`lib/confirm.ts`).
 *  Closing it any other way — Escape, the X, a click beside it — is "no". */
const { t } = useI18n();

function onOpen(open: boolean): void {
    if (!open) pendingConfirm.value?.answer(false);
}
</script>

<template>
    <Dialog :open="pendingConfirm !== null" @update:open="onOpen">
        <DialogContent v-if="pendingConfirm" class="sm:max-w-md" data-confirm-dialog>
            <DialogHeader>
                <DialogTitle>{{ pendingConfirm.title }}</DialogTitle>
                <DialogDescription v-if="pendingConfirm.message" class="leading-relaxed">
                    {{ pendingConfirm.message }}
                </DialogDescription>
            </DialogHeader>
            <DialogFooter>
                <Button variant="ghost" @click="pendingConfirm.answer(false)">
                    {{ t("actions.cancel") }}
                </Button>
                <Button
                    :variant="pendingConfirm.destructive ? 'destructive' : 'default'"
                    data-confirm-yes
                    @click="pendingConfirm.answer(true)"
                >
                    {{ pendingConfirm.action }}
                </Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>
</template>
