<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2 } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import {
    Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { planDrop, projectNameFor, type DropMode } from "./dropImport";
import { useProjectsStore, type UploadResult } from "@/stores/projects";

/**
 * Files dropped onto the project list, on their way to becoming projects.
 *
 * The drop said WHAT; this asks the one thing it could not say — whether
 * several files are one project or one each. Twelve reports of one job and
 * twelve jobs arrive as the same gesture, and neither answer is right often
 * enough to be assumed. One file skips the question and goes straight to its
 * name, prefilled with its own: a drop that says what it wants should not have
 * to be typed out again.
 *
 * What the answer becomes is {@link planDrop}, next door — the shape is here,
 * the decision is there, and the decision is what is worth a test.
 *
 * A mass import is many creates and many uploads, so it reports how far it has
 * got and stays open when something failed: a dialog that closes on a drop of
 * two hundred files leaves nobody anywhere to read which eleven of them the
 * server refused.
 */
const props = defineProps<{ files: File[] }>();
const emit = defineEmits<{
    close: [];
    /** The first project the drop made — what the page opens on. */
    created: [id: number];
}>();

const { t } = useI18n();
const store = useProjectsStore();

const mode = ref<DropMode>("each");
const name = ref("");
const busy = ref(false);
const done = ref(0);
const failed = ref<UploadResult[]>([]);
const error = ref<string>();

const open = computed(() => props.files.length > 0);
const plan = computed(() => planDrop(props.files, mode.value, name.value));

/** What the name field falls back to, which is what an empty one means. */
const fallback = computed(() =>
    props.files.length ? projectNameFor(props.files[0]) : "");

// A fresh drop is a fresh question. One file has none — it is its own project,
// under its own name.
watch(() => props.files, (files) => {
    if (!files.length) return;
    mode.value = files.length > 1 ? "each" : "one";
    name.value = files.length === 1 ? projectNameFor(files[0]) : "";
    done.value = 0;
    failed.value = [];
    error.value = undefined;
});

const LISTED = 6;
const listed = computed(() => props.files.slice(0, LISTED));
const rest = computed(() => Math.max(0, props.files.length - LISTED));

async function create(): Promise<void> {
    const projects = plan.value;
    if (!projects.length || busy.value) return;
    busy.value = true;
    done.value = 0;
    failed.value = [];
    error.value = undefined;

    let first: number | null = null;
    for (const project of projects) {
        const made = await store.createWithFiles(project.name, project.files);
        if (made === null) {
            // A project that could not be made stops the rest: the next one
            // would most likely fail the same way, and a drop that made
            // eighty of two hundred is worse to sort out than one that
            // stopped and said where.
            error.value = store.error ?? t("projects.new.failed");
            break;
        }
        failed.value.push(...made.results.filter((r) => !r.ok));
        if (first === null) first = made.id;
        done.value += 1;
    }
    // Once, at the end — see `createWithFiles`.
    await store.load();
    busy.value = false;
    if (first !== null) emit("created", first);
    if (!error.value && !failed.value.length) emit("close");
}
</script>

<template>
    <Dialog :open="open" @update:open="(value: boolean) => { if (!value) emit('close'); }">
        <DialogContent class="sm:max-w-lg">
            <DialogHeader>
                <DialogTitle>{{ t("projects.drop.title") }}</DialogTitle>
                <DialogDescription>
                    {{ t("projects.drop.description", { n: files.length }) }}
                </DialogDescription>
            </DialogHeader>

            <div class="grid gap-4">
                <!-- The one question a drop cannot answer by itself. -->
                <div v-if="files.length > 1" class="grid gap-1.5">
                    <Label class="text-xs text-muted-foreground">
                        {{ t("projects.drop.mode") }}
                    </Label>
                    <div class="grid gap-1.5">
                        <button
                            type="button"
                            class="rounded-[10px] border px-3 py-2 text-left text-sm transition-colors"
                            :class="mode === 'each' ? 'border-primary bg-accent' : 'hover:bg-accent/50'"
                            @click="mode = 'each'"
                        >
                            <span class="font-medium">{{ t("projects.drop.modeEach") }}</span>
                            <span class="block text-xs text-muted-foreground">
                                {{ t("projects.drop.modeEachHint", { n: files.length }) }}
                            </span>
                        </button>
                        <button
                            type="button"
                            class="rounded-[10px] border px-3 py-2 text-left text-sm transition-colors"
                            :class="mode === 'one' ? 'border-primary bg-accent' : 'hover:bg-accent/50'"
                            @click="mode = 'one'"
                        >
                            <span class="font-medium">{{ t("projects.drop.modeOne") }}</span>
                            <span class="block text-xs text-muted-foreground">
                                {{ t("projects.drop.modeOneHint") }}
                            </span>
                        </button>
                    </div>
                </div>

                <!-- Only "all in one" has a name to ask for: one project per
                     file is named after its file, which is the whole point of
                     choosing it. -->
                <div v-if="mode === 'one'" class="grid gap-1.5">
                    <Label class="text-xs text-muted-foreground">
                        {{ t("projects.new.name") }}
                    </Label>
                    <Input v-model="name" :placeholder="fallback" />
                </div>

                <!-- What was dropped, so a drop that caught more than it meant
                     to is visible before it is made. -->
                <ul class="text-muted-foreground max-h-28 overflow-auto text-xs">
                    <li v-for="(file, i) in listed" :key="i" class="truncate">
                        {{ file.name }}
                    </li>
                    <li v-if="rest">{{ t("projects.drop.more", { n: rest }) }}</li>
                </ul>

                <p v-if="busy" class="text-muted-foreground text-xs">
                    {{ t("projects.drop.progress", { done, total: plan.length }) }}
                </p>
                <p v-if="failed.length" class="text-sm text-destructive">
                    {{ t("projects.upload.failed", {
                        n: failed.length, error: failed[0].error ?? "" }) }}
                </p>
                <p v-if="error" class="text-sm text-destructive">{{ error }}</p>
            </div>

            <DialogFooter>
                <Button variant="ghost" :disabled="busy" @click="emit('close')">
                    {{ failed.length || error
                        ? t("projects.detail.close")
                        : t("projects.new.cancel") }}
                </Button>
                <Button :disabled="busy || !plan.length" @click="create">
                    <Loader2 v-if="busy" class="mr-1 size-4 animate-spin" />
                    {{ t("projects.drop.create", { n: plan.length }) }}
                </Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>
</template>
