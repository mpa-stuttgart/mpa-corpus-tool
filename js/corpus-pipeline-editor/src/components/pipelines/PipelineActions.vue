<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { CornerUpLeft, Plus, Trash2 } from "@lucide/vue";
import { Button, TooltipButton } from "../../ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "../../ui/dialog";
import { Input } from "../../ui/input";
import { Label } from "../../ui/label";
import { TooltipHint } from "../../ui/tooltip";
import { usePipelineStore } from "../../stores/pipelines";
import { editorScope } from "../../lib/scope";

/**
 * The two gestures that make and unmake a pipeline, kept together because they
 * are the same decision seen from both ends.
 *
 * Both ask in a dialog of the house, not in the browser's: `window.prompt` and
 * `window.confirm` render in the chrome's own typeface above the page, with
 * the OS's buttons and no room to say what the answer costs — and deleting a
 * pipeline costs a paragraph. A new one starts as a COPY of the one on screen
 * or EMPTY, and the copy is chosen when the dialog opens: what a copy shares is
 * reused rather than recomputed, and usually exactly one step is meant to
 * change. Empty is for a graph that has little to do with the one on screen.
 *
 * The primary pipeline and the last one are not deletable — the server refuses
 * both — so the button says why instead of answering with an error.
 *
 * A group with pipelines of its own has the third end of it (2026-12-01): back
 * to the default pipeline, which takes all of them and their runs. It stood
 * on the group page's Analysis tab, away from the pipelines it deletes.
 */
const props = defineProps<{ selected: number | null; busy?: boolean }>();
const emit = defineEmits<{ (e: "select", id: number): void }>();

const { t } = useI18n();
const store = usePipelineStore();

type Start = "copy" | "empty";

const creating = ref(false);
const deleting = ref(false);
const leaving = ref(false);
const working = ref(false);
const name = ref("");
const start = ref<Start>("copy");
const nameBox = ref<{ $el?: HTMLElement } | null>(null);

const pipeline = computed(
    () => store.pipelines.find((p) => p.id === props.selected) ?? null);

/** A group's own pipelines, in the group's scope — not the default one's. */
const mayInherit = computed(() => editorScope.value === null && !store.inherits
    && store.groupId != null && store.pipelines.length > 0);

/** The name a start opens with, so Enter alone is a working answer. */
function defaultName(from: Start): string {
    return from === "copy" && pipeline.value
        ? t("pipeline.newDefault", { name: pipeline.value.name })
        : t("pipeline.newFirst");
}
/** The two refusals the server makes, said before the click rather than after:
 *  a research reads the primary one, and an instance without any has no
 *  graph to seed from. */
const undeletable = computed(() => {
    if (!pipeline.value) return t("pipeline.remove.none");
    if (store.pipelines.length <= 1) return t("pipeline.remove.last");
    return pipeline.value.active ? t("pipeline.remove.primary") : null;
});

// The store's error line is shared with everything else on the page — a
// dialog that opens under someone else's failure would read as its own.
watch([creating, deleting, leaving], ([a, b, c]) => {
    if (a || b || c) store.error = null;
});

// Switching the start carries its own name along — unless the person has
// typed one, which is theirs to keep.
watch(start, (now, before) => {
    if (name.value === defaultName(before)) name.value = defaultName(now);
});

watch(creating, async (open) => {
    if (!open) return;
    start.value = "copy";
    name.value = defaultName("copy");
    await nextTick();
    const el = nameBox.value?.$el as HTMLInputElement | undefined;
    el?.focus();
    el?.select();
});

async function create(): Promise<void> {
    const trimmed = name.value.trim();
    if (!trimmed || working.value) return;
    working.value = true;
    try {
        const fresh = await store.create(trimmed, props.selected,
                                         start.value === "empty");
        if (!fresh) return;         // the store keeps the reason
        creating.value = false;
        emit("select", fresh.id);
    } finally {
        working.value = false;
    }
}

async function remove(): Promise<void> {
    const victim = pipeline.value;
    if (!victim || undeletable.value || working.value) return;
    working.value = true;
    try {
        if (!await store.remove(victim.id)) return;
        deleting.value = false;
        // Whatever the server still lists — the primary one first, because
        // that is the graph the machine is computing.
        const next = store.pipelines.find((p) => p.active) ?? store.pipelines[0];
        if (next) emit("select", next.id);
    } finally {
        working.value = false;
    }
}

async function inherit(): Promise<void> {
    if (!mayInherit.value || working.value) return;
    working.value = true;
    try {
        if (await store.inherit()) leaving.value = false;
    } finally {
        working.value = false;
    }
}
</script>

<template>
    <!-- Icon only, like every other control on this header: the tooltip is
         also the accessible name (see TooltipButton). -->
    <TooltipButton
        size="icon-sm"
        variant="ghost"
        :disabled="busy"
        :tooltip="t('pipeline.add')"
        @click="creating = true"
    >
        <Plus class="size-4" />
    </TooltipButton>

    <!-- The tooltip hangs on the SPAN, not on the button: a disabled button
         dispatches no pointer events, and the whole point of this hint is the
         sentence saying why the button is disabled. Hence a plain Button here
         rather than TooltipButton, whose trigger is the button itself. -->
    <TooltipHint :text="undeletable ?? t('pipeline.remove.action')">
        <span class="inline-flex">
            <Button
                size="icon-sm"
                variant="ghost"
                :disabled="busy || !!undeletable"
                :aria-label="t('pipeline.remove.action')"
                @click="deleting = true"
            >
                <Trash2 class="size-4" />
            </Button>
        </span>
    </TooltipHint>

    <TooltipButton
        v-if="mayInherit"
        size="icon-sm"
        variant="ghost"
        data-editor-inherit
        :disabled="busy"
        :tooltip="t('pipeline.inherit.action')"
        @click="leaving = true"
    >
        <CornerUpLeft class="size-4" />
    </TooltipButton>

    <Dialog v-model:open="creating">
        <DialogContent class="max-w-md">
            <DialogHeader>
                <DialogTitle>{{ t("pipeline.add") }}</DialogTitle>
                <DialogDescription>{{ t("pipeline.newStart") }}</DialogDescription>
            </DialogHeader>

            <form class="grid gap-2" @submit.prevent="create">
                <!-- Native radios: arrow keys and the group's name come free. -->
                <fieldset class="grid gap-1.5" :disabled="working">
                    <legend class="sr-only">{{ t("pipeline.newStart") }}</legend>
                    <label
                        v-for="option in (['copy', 'empty'] as const)"
                        :key="option"
                        class="flex cursor-pointer items-start gap-2.5 rounded-md border px-3 py-2 transition"
                        :class="start === option
                            ? 'border-accent-blue/50 bg-accent-blue/10'
                            : 'border-border hover:bg-muted/60'"
                    >
                        <input
                            v-model="start"
                            type="radio"
                            name="new-pipeline-start"
                            :value="option"
                            class="mt-0.5 size-3.5 accent-accent-blue"
                        />
                        <span class="grid gap-0.5">
                            <span class="text-sm font-medium">
                                {{ option === "empty"
                                    ? t("pipeline.newEmpty")
                                    : pipeline
                                        ? t("pipeline.newCopy", { name: pipeline.name })
                                        : t("pipeline.newCopyPrimary") }}
                            </span>
                            <span class="text-xs text-muted-foreground">
                                {{ option === "empty"
                                    ? t("pipeline.newEmptyHint")
                                    : t("pipeline.newCopyHint") }}
                            </span>
                        </span>
                    </label>
                </fieldset>

                <Label for="new-pipeline-name" class="mt-2 text-xs">
                    {{ t("pipeline.newName") }}
                </Label>
                <Input
                    id="new-pipeline-name"
                    ref="nameBox"
                    v-model="name"
                    autocomplete="off"
                    :disabled="working"
                />
            </form>

            <p v-if="store.error" class="text-xs text-destructive">{{ store.error }}</p>

            <DialogFooter>
                <Button variant="outline" :disabled="working" @click="creating = false">
                    {{ t("pipeline.cancel") }}
                </Button>
                <Button :disabled="working || !name.trim()" @click="create">
                    {{ t("pipeline.newCreate") }}
                </Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>

    <Dialog v-model:open="deleting">
        <DialogContent class="max-w-md">
            <DialogHeader>
                <DialogTitle>
                    {{ t("pipeline.remove.title", { name: pipeline?.name ?? "" }) }}
                </DialogTitle>
                <DialogDescription>
                    {{ t("pipeline.remove.hint") }}
                </DialogDescription>
            </DialogHeader>

            <p v-if="store.error" class="text-xs text-destructive">{{ store.error }}</p>

            <DialogFooter>
                <Button variant="outline" :disabled="working" @click="deleting = false">
                    {{ t("pipeline.cancel") }}
                </Button>
                <Button variant="destructive" :disabled="working" @click="remove">
                    <Trash2 class="size-4" />
                    {{ t("pipeline.remove.action") }}
                </Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>

    <Dialog v-model:open="leaving">
        <DialogContent class="max-w-md">
            <DialogHeader>
                <DialogTitle>{{ t("pipeline.inherit.title") }}</DialogTitle>
                <DialogDescription>
                    {{ t("pipeline.inherit.hint", { n: store.pipelines.length }, store.pipelines.length) }}
                </DialogDescription>
            </DialogHeader>

            <p v-if="store.error" class="text-xs text-destructive">{{ store.error }}</p>

            <DialogFooter>
                <Button variant="outline" :disabled="working" @click="leaving = false">
                    {{ t("pipeline.cancel") }}
                </Button>
                <Button variant="destructive" :disabled="working" @click="inherit">
                    <CornerUpLeft class="size-4" />
                    {{ t("pipeline.inherit.action") }}
                </Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>
</template>
