<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { GripVertical, Loader2, Plus, RotateCcw, Trash2, TriangleAlert } from "@lucide/vue";
import { Button } from "../../ui/button";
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
import { Textarea } from "../../ui/textarea";
import { TooltipHint } from "../../ui/tooltip";
import { shortName } from "../../lib/aspects";
import {
    levelName,
    moveTo,
    problems,
    sameLevels,
    stripped,
    type EditableLevel,
} from "../../lib/levels";

/**
 * The analysis levels, edited: what each is called, what it says about itself,
 * and in which order the pickers offer them.
 *
 * A level IS an aspect, so there is nothing to say about what it "stands for",
 * and "Everything" is not in the list — every picker offers it on its own and
 * nothing about it is an operator's to word or to remove. A new level is an
 * aspect the graph serves that has no words yet; the aspects themselves come
 * from the steps that declare them, never from here.
 *
 * Opened wherever aspects are chosen: the scope on the projects page, and in
 * the editor a node's aspect card and the scope preview on the canvas.
 *
 * The order is set by dragging a row. Alt+Arrow moves the focused row as well,
 * for whoever does not use a pointer.
 *
 * A list that ends up the same as the seed's is saved as "nothing configured",
 * so a deployment that went back to the defaults follows the seed of the next
 * release instead of a copy of this one.
 */
const props = defineProps<{
    open: boolean;
    /** Which graph "served" is asked of; the active pipeline when absent. */
    pipelineId?: number | null;
}>();

const emit = defineEmits<{
    (e: "update:open", value: boolean): void;
    (e: "saved"): void;
}>();

const { t, locale } = useI18n();

interface Payload {
    levels: EditableLevel[];
    defaults: EditableLevel[];
    customized: boolean;
    catalog: string[];
}

const loaded = ref<Payload | null>(null);
const draft = ref<EditableLevel[]>([]);
const selected = ref(0);
const busy = ref(false);
const error = ref("");

function query(): string {
    return props.pipelineId == null ? "" : `?pipeline_id=${props.pipelineId}`;
}

async function readDetail(res: Response): Promise<string> {
    try {
        const body = await res.json();
        return typeof body?.detail === "string" ? body.detail : res.statusText;
    } catch {
        return res.statusText;
    }
}

function adopt(payload: Payload): void {
    loaded.value = payload;
    draft.value = payload.levels.map((lv) => ({ ...lv }));
    selected.value = Math.min(selected.value, Math.max(0, draft.value.length - 1));
}

async function load(): Promise<void> {
    busy.value = true;
    error.value = "";
    try {
        const res = await fetch(`/api/admin/aspect-levels${query()}`, { credentials: "include" });
        if (!res.ok) throw new Error(await readDetail(res));
        adopt(await res.json());
    } catch (e) {
        error.value = e instanceof Error ? e.message : String(e);
    } finally {
        busy.value = false;
    }
}

watch(() => props.open, (open) => {
    if (open) {
        selected.value = 0;
        void load();
    }
}, { immediate: true });

const current = computed(() => draft.value[selected.value] ?? null);

const servedSet = computed(() => new Set(loaded.value?.catalog ?? []));

/** Whether a step of the graph the dialog asks about serves this aspect.
 *  Worked out here too, so it answers for the draft and not only for what
 *  was loaded. */
function offered(level: EditableLevel): boolean {
    return servedSet.value.has(level.id);
}

/** Aspects the graph serves that have no level yet — what "add" offers. They
 *  are pickable all the same, by their bare name. */
const unlisted = computed(() => {
    const listed = new Set(draft.value.map((lv) => lv.id));
    return (loaded.value?.catalog ?? []).filter((a) => !listed.has(a));
});

const issues = computed(() => problems(draft.value));
function issuesOf(index: number): string[] {
    return issues.value.filter((p) => p.index === index).map((p) => p.key);
}

const dirty = computed(() => loaded.value !== null && !sameLevels(draft.value, loaded.value.levels));
const isDefault = computed(() => loaded.value !== null && sameLevels(draft.value, loaded.value.defaults));

function add(aspect: string): void {
    draft.value = [...draft.value, {
        id: aspect, name_de: "", name_en: "", hint_de: "", hint_en: "", served: true,
    }];
    selected.value = draft.value.length - 1;
}

function remove(index: number): void {
    draft.value = draft.value.filter((_, i) => i !== index);
    selected.value = Math.min(selected.value, Math.max(0, draft.value.length - 1));
}

/** Move one row and keep the same level selected. */
function place(from: number, to: number): void {
    if (from === to) return;
    const chosen = draft.value[selected.value];
    draft.value = moveTo(draft.value, from, to);
    selected.value = Math.max(0, draft.value.indexOf(chosen));
}

// --- dragging -------------------------------------------------------------------

/** The row being dragged, and the gap it would land in: `slot` n is above
 *  row n, `draft.length` below the last one. */
const dragging = ref<number | null>(null);
const slot = ref<number | null>(null);

function onDragStart(event: DragEvent, index: number): void {
    dragging.value = index;
    if (event.dataTransfer) {
        event.dataTransfer.effectAllowed = "move";
        // Firefox starts no drag without data.
        event.dataTransfer.setData("text/plain", draft.value[index].id);
    }
}

function onDragOver(event: DragEvent, index: number): void {
    if (dragging.value === null) return;
    event.preventDefault();
    const row = event.currentTarget as HTMLElement;
    const box = row.getBoundingClientRect();
    slot.value = event.clientY < box.top + box.height / 2 ? index : index + 1;
}

function onDrop(event: DragEvent): void {
    event.preventDefault();
    if (dragging.value !== null && slot.value !== null) {
        const from = dragging.value;
        // The gap is counted with the dragged row still in place.
        place(from, slot.value > from ? slot.value - 1 : slot.value);
    }
    onDragEnd();
}

function onDragEnd(): void {
    dragging.value = null;
    slot.value = null;
}

/** Whether the drop line shows above row `index` (or below the last). A gap
 *  next to the dragged row would put it where it is, so none shows there. */
function lineAt(index: number): boolean {
    const from = dragging.value;
    return from !== null && slot.value === index && index !== from && index !== from + 1;
}

const rows = ref<HTMLElement[]>([]);

function onRowKey(event: KeyboardEvent, index: number): void {
    if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selected.value = index;
        return;
    }
    if (!event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
    event.preventDefault();
    const to = index + (event.key === "ArrowUp" ? -1 : 1);
    if (to < 0 || to >= draft.value.length) return;
    place(index, to);
    // The row moved; focus follows it to its new place.
    requestAnimationFrame(() => rows.value[to]?.focus());
}

function resetToDefaults(): void {
    if (!loaded.value) return;
    draft.value = loaded.value.defaults.map((lv) => ({ ...lv }));
    selected.value = 0;
}

async function save(): Promise<void> {
    if (issues.value.length) return;
    busy.value = true;
    error.value = "";
    try {
        const res = await fetch(`/api/admin/aspect-levels${query()}`, {
            method: "PUT",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            // The seed's list again is stored as nothing, so the next
            // release's seed is what applies.
            body: JSON.stringify({ levels: isDefault.value ? null : draft.value.map(stripped) }),
        });
        if (!res.ok) throw new Error(await readDetail(res));
        adopt(await res.json());
        emit("saved");
        emit("update:open", false);
    } catch (e) {
        error.value = e instanceof Error ? e.message : String(e);
    } finally {
        busy.value = false;
    }
}
</script>

<template>
    <Dialog :open="open" @update:open="emit('update:open', $event)">
        <!-- No focus on open: the first row would open framed as if it were
             an input, and nothing here is typed into first. -->
        <DialogContent
            class="max-h-[90vh] overflow-y-auto sm:max-w-3xl"
            @open-auto-focus.prevent
        >
            <DialogHeader>
                <DialogTitle>{{ t("pipeline.levels.title") }}</DialogTitle>
                <DialogDescription>{{ t("pipeline.levels.intro") }}</DialogDescription>
            </DialogHeader>

            <div v-if="!loaded && busy" class="flex items-center gap-2 text-sm text-foreground/60">
                <Loader2 class="size-4 animate-spin" /> {{ t("pipeline.levels.loading") }}
            </div>

            <div v-else-if="loaded" class="grid gap-4 sm:grid-cols-[14rem_1fr]">
                <!-- The levels in the order the pickers offer them. -->
                <div class="flex flex-col">
                    <ol class="flex flex-col" :aria-label="t('pipeline.levels.order')" @dragover.prevent @drop="onDrop">
                        <li
                            v-for="(level, index) in draft"
                            :key="level.id"
                            class="relative"
                            draggable="true"
                            @dragstart="onDragStart($event, index)"
                            @dragover="onDragOver($event, index)"
                            @dragend="onDragEnd"
                        >
                            <span
                                v-if="lineAt(index)"
                                class="pointer-events-none absolute inset-x-1 -top-px h-0.5 rounded-full bg-accent-blue"
                            />
                            <span
                                v-if="index === draft.length - 1 && lineAt(draft.length)"
                                class="pointer-events-none absolute inset-x-1 -bottom-px h-0.5 rounded-full bg-accent-blue"
                            />
                            <!-- A div and not a button: Firefox starts no drag from
                                 inside a button. -->
                            <TooltipHint :text="t('pipeline.levels.dragHint')" side="right">
                                <div
                                    :ref="(el) => { if (el) rows[index] = el as HTMLElement }"
                                    role="button"
                                    tabindex="0"
                                    class="group flex w-full cursor-grab items-center gap-1.5 rounded-md px-1.5 py-1.5
                                           text-left text-sm transition-colors outline-none
                                           focus-visible:ring-2 focus-visible:ring-accent-blue/40
                                           active:cursor-grabbing"
                                    :class="[
                                        index === selected ? 'bg-accent' : 'hover:bg-accent/50',
                                        dragging === index ? 'opacity-40' : '',
                                    ]"
                                    :aria-current="index === selected ? 'true' : undefined"
                                    @click="selected = index"
                                    @keydown="onRowKey($event, index)"
                                >
                                    <GripVertical class="size-3.5 shrink-0 text-foreground/30 group-hover:text-foreground/60" />
                                    <span class="flex min-w-0 flex-1 flex-col">
                                        <span class="truncate" :class="issuesOf(index).length ? 'text-destructive' : ''">
                                            {{ levelName(level, String(locale)) }}
                                        </span>
                                        <span
                                            v-if="!offered(level)"
                                            class="truncate text-[11px] text-accent-amber-ink"
                                        >{{ t("pipeline.levels.notServed") }}</span>
                                    </span>
                                </div>
                            </TooltipHint>
                        </li>
                    </ol>
                    <p v-if="!draft.length" class="px-1.5 py-1.5 text-xs text-foreground/60">
                        {{ t("pipeline.levels.empty") }}
                    </p>

                    <!-- What the graph serves without words yet. -->
                    <div v-if="unlisted.length" class="mt-3 flex flex-col gap-1.5 border-t pt-3">
                        <span class="text-xs text-foreground/60">{{ t("pipeline.levels.add") }}</span>
                        <div class="flex flex-wrap gap-1.5">
                            <TooltipHint v-for="a in unlisted" :key="a" :text="a">
                                <button
                                    type="button"
                                    class="inline-flex items-center gap-1 rounded-[6px] bg-muted px-2 py-0.5 text-[11px]
                                           text-foreground/70 transition hover:bg-muted/70 hover:text-foreground"
                                    @click="add(a)"
                                ><Plus class="size-3" />{{ shortName(a) }}</button>
                            </TooltipHint>
                        </div>
                    </div>
                </div>

                <!-- The one being edited. -->
                <div v-if="current" class="flex min-w-0 flex-col gap-3">
                    <p class="text-xs text-foreground/60">
                        {{ t("pipeline.levels.aspect") }}
                        <code class="rounded bg-muted px-1 py-0.5 text-[11px] text-foreground">{{ current.id }}</code>
                    </p>
                    <div class="grid gap-3 sm:grid-cols-2">
                        <div class="flex flex-col gap-1.5">
                            <Label for="level-name-de">{{ t("pipeline.levels.nameDe") }}</Label>
                            <Input id="level-name-de" v-model="current.name_de" :placeholder="current.id" />
                        </div>
                        <div class="flex flex-col gap-1.5">
                            <Label for="level-name-en">{{ t("pipeline.levels.nameEn") }}</Label>
                            <Input id="level-name-en" v-model="current.name_en" :placeholder="current.id" />
                        </div>
                        <div class="flex flex-col gap-1.5">
                            <Label for="level-hint-de">{{ t("pipeline.levels.hintDe") }}</Label>
                            <Textarea id="level-hint-de" v-model="current.hint_de" rows="4" />
                        </div>
                        <div class="flex flex-col gap-1.5">
                            <Label for="level-hint-en">{{ t("pipeline.levels.hintEn") }}</Label>
                            <Textarea id="level-hint-en" v-model="current.hint_en" rows="4" />
                        </div>
                    </div>

                    <p v-if="!offered(current)" class="flex items-start gap-1.5 text-xs text-accent-amber-ink">
                        <TriangleAlert class="mt-0.5 size-3.5 shrink-0" />
                        {{ t("pipeline.levels.notServedHint") }}
                    </p>

                    <ul v-if="issuesOf(selected).length" class="text-xs text-destructive">
                        <li v-for="key in issuesOf(selected)" :key="key">
                            {{ t(`pipeline.levels.problem.${key}`) }}
                        </li>
                    </ul>

                    <div class="flex justify-end">
                        <TooltipHint :text="t('pipeline.levels.removeHint')">
                            <Button
                                variant="ghost"
                                size="sm"
                                class="gap-1.5 text-destructive hover:text-destructive"
                                @click="remove(selected)"
                            >
                                <Trash2 class="size-3.5" /> {{ t("pipeline.levels.remove") }}
                            </Button>
                        </TooltipHint>
                    </div>
                </div>
            </div>

            <p v-if="error" class="text-sm text-destructive">{{ error }}</p>

            <DialogFooter class="items-center gap-2 sm:justify-between">
                <TooltipHint :text="t('pipeline.levels.resetHint')">
                    <Button
                        variant="ghost"
                        size="sm"
                        class="gap-1.5"
                        :disabled="!loaded || isDefault"
                        @click="resetToDefaults"
                    >
                        <RotateCcw class="size-3.5" /> {{ t("pipeline.levels.reset") }}
                    </Button>
                </TooltipHint>
                <div class="flex gap-2">
                    <Button variant="outline" size="sm" @click="emit('update:open', false)">
                        {{ t("pipeline.levels.cancel") }}
                    </Button>
                    <Button size="sm" :disabled="busy || !dirty || issues.length > 0" @click="save">
                        <Loader2 v-if="busy" class="size-3.5 animate-spin" />
                        {{ t("pipeline.levels.save") }}
                    </Button>
                </div>
            </DialogFooter>
        </DialogContent>
    </Dialog>
</template>
