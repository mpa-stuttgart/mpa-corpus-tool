<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Download, Loader2, Plus, RotateCcw, TriangleAlert, Upload, X } from "@lucide/vue";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { TooltipHint } from "@/components/ui/tooltip";
import { useGroupsStore, type RingKind, type RingWarning, type SearchRing, type SearchRings } from "@/stores/groups";
import { KINDS, UTF8_BOM, clashOf, decodeCsv, fromCsv, matches, nextRole, toCsv, withTerm } from "./searchRings";

/**
 * The synonyms and material equivalences a group's search expands a query
 * with (2026-11-30). Query time only: an edit changes the next search and
 * recomputes nothing. A group without rings of its own reads the
 * installation's; editing one makes the whole list the group's own, and
 * "back to the default" gives it up. With `groupId` null this edits the
 * installation's, for the global admin.
 *
 * Saved as it is edited, like the prompts beside it. A ring that holds two
 * values of one vocabulary group is saved and marked: it spells none of them
 * (2026-12-04, `warnings` of the answer).
 */
const props = defineProps<{ groupId: number | null }>();

const { t } = useI18n();
const store = useGroupsStore();

const SAVE_AFTER_MS = 800;

const page = ref<SearchRings | null>(null);
const query = ref("");
const adding = ref<Record<number, string>>({});
const loading = ref(false);
const saving = ref(false);
const saved = ref(false);
const error = ref<string>();
const notice = ref<string>();
const fileInput = ref<HTMLInputElement | null>(null);
const warnings = ref<RingWarning[]>([]);
let timer: ReturnType<typeof setTimeout> | null = null;

const shown = computed(() =>
    (page.value?.rings ?? []).map((ring, index) => ({ ring, index })).filter(({ ring }) => matches(ring, query.value)),
);

async function load(): Promise<void> {
    const id = props.groupId;
    loading.value = true;
    try {
        const got = await store.searchRings(id);
        if (props.groupId !== id) return;
        page.value = got;
        warnings.value = got?.warnings ?? [];
        error.value = got ? undefined : store.error;
    } finally {
        loading.value = false;
    }
}

watch(() => props.groupId, () => {
    void flush();
    page.value = null;
    void load();
}, { immediate: true });

async function save(body?: SearchRings): Promise<void> {
    const sent = body ?? page.value;
    if (!sent) return;
    timer = null;
    saving.value = true;
    try {
        const got = await store.saveSearchRings(props.groupId, sent);
        saved.value = !!got;
        error.value = got ? undefined : store.error;
        if (got) warnings.value = got.warnings ?? [];
        if (got && body) page.value = got;
    } finally {
        saving.value = false;
    }
}

function schedule(): void {
    saved.value = false;
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void save(), SAVE_AFTER_MS);
}

/** What the warning on a ring says; "" for a ring without one. */
function clashText(ring: SearchRing): string {
    const clash = clashOf(ring, warnings.value);
    return clash ? t("groups.rings.clash", { values: clash.values.join(", "), group: clash.group }) : "";
}

async function flush(): Promise<void> {
    if (!timer) return;
    clearTimeout(timer);
    await save();
}

onBeforeUnmount(() => void flush());

/** Every edit goes through here: the list becomes the scope's own. */
function edit(change: (rings: SearchRing[]) => SearchRing[]): void {
    if (!page.value) return;
    page.value = { own: true, rings: change(page.value.rings.map((r) => ({ ...r, members: [...r.members] }))) };
    schedule();
}

function addTerm(index: number): void {
    const raw = adding.value[index] ?? "";
    adding.value[index] = "";
    const ring = page.value?.rings[index];
    // Nothing typed, or a term the ring has: no edit, so an inherited list
    // stays inherited.
    if (!ring || withTerm(ring, raw) === ring) return;
    edit((rings) => rings.map((r, i) => (i === index ? withTerm(r, raw) : r)));
}

function removeTerm(index: number, term: string): void {
    edit((rings) => rings.map((r, i) => (i === index ? { ...r, members: r.members.filter((m) => m.term !== term) } : r)));
}

function turnRole(index: number, term: string): void {
    edit((rings) => rings.map((r, i) => (i === index
        ? { ...r, members: r.members.map((m) => (m.term === term ? { ...m, role: nextRole(m.role) } : m)) }
        : r)));
}

function setKind(index: number, kind: RingKind): void {
    edit((rings) => rings.map((r, i) => (i === index ? { ...r, kind } : r)));
}

function removeRing(index: number): void {
    edit((rings) => rings.filter((_, i) => i !== index));
}

function addRing(): void {
    query.value = "";
    edit((rings) => [...rings, { kind: "synonym", members: [] }]);
}

async function reset(): Promise<void> {
    if (timer) clearTimeout(timer);
    timer = null;
    await save({ own: false, rings: [] });
}

function exportCsv(): void {
    if (!page.value) return;
    const url = URL.createObjectURL(new Blob([UTF8_BOM, toCsv(page.value.rings)], { type: "text/csv;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = props.groupId === null ? "search-rings.csv" : `search-rings-group-${props.groupId}.csv`;
    a.click();
    URL.revokeObjectURL(url);
}

async function importCsv(event: Event): Promise<void> {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = "";
    if (!file) return;
    const { rings, skipped } = fromCsv(decodeCsv(await file.arrayBuffer()));
    notice.value = t("groups.rings.imported", { rings: rings.length, skipped });
    if (timer) clearTimeout(timer);
    await save({ own: true, rings });
}
</script>

<template>
    <section class="grid gap-3" data-search-rings>
        <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="grid min-w-0 flex-1 gap-1">
                <h3 class="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                    {{ groupId === null ? t("groups.rings.installationTitle") : t("groups.rings.title") }}
                    <Loader2 v-if="loading || saving" class="size-3.5 animate-spin" />
                    <span v-else-if="saved" class="font-normal" data-rings-saved>{{ t("groups.rings.saved") }}</span>
                </h3>
                <p class="text-sm text-muted-foreground">
                    {{ groupId === null ? t("groups.rings.installationIntro") : t("groups.rings.intro") }}
                </p>
            </div>
            <Badge v-if="page" :variant="page.own ? 'secondary' : 'outline'" class="shrink-0" data-rings-own>
                {{ page.own ? t("groups.rings.own") : groupId === null ? t("groups.rings.shipped") : t("groups.rings.inherited") }}
            </Badge>
        </div>

        <p v-if="error" class="text-sm text-destructive" role="alert">{{ error }}</p>
        <p v-if="notice" class="text-xs text-muted-foreground">{{ notice }}</p>

        <template v-if="page">
            <div class="flex flex-wrap items-center gap-2">
                <Input v-model="query" class="h-8 max-w-56 text-sm" :placeholder="t('groups.rings.find')" />
                <Button variant="outline" size="sm" @click="addRing">
                    <Plus class="size-3.5" />
                    {{ t("groups.rings.add") }}
                </Button>
                <Button variant="ghost" size="sm" @click="exportCsv">
                    <Download class="size-3.5" />
                    {{ t("groups.rings.export") }}
                </Button>
                <Button variant="ghost" size="sm" @click="fileInput?.click()">
                    <Upload class="size-3.5" />
                    {{ t("groups.rings.import") }}
                </Button>
                <input ref="fileInput" type="file" accept=".csv,text/csv" class="hidden" @change="importCsv" />
                <Button v-if="page.own" variant="ghost" size="sm" class="ml-auto" @click="reset">
                    <RotateCcw class="size-3.5" />
                    {{ t("groups.rings.reset") }}
                </Button>
            </div>

            <p class="text-xs text-muted-foreground">{{ t("groups.rings.roles") }}</p>

            <ul class="divide-y rounded-[10px] border" data-rings-list>
                <li v-if="!shown.length" class="px-3 py-2 text-sm text-muted-foreground">
                    {{ t("groups.rings.none") }}
                </li>
                <li
                    v-for="{ ring, index } in shown"
                    :key="index"
                    class="flex flex-wrap items-center gap-1.5 px-3 py-2"
                    :data-ring="index"
                >
                    <div class="inline-flex shrink-0 rounded-full bg-muted p-0.5">
                        <button
                            v-for="kind in KINDS"
                            :key="kind"
                            type="button"
                            class="rounded-full px-2 py-0.5 text-xs"
                            :class="ring.kind === kind ? 'bg-background shadow-sm' : 'text-muted-foreground'"
                            :aria-pressed="ring.kind === kind"
                            @click="setKind(index, kind)"
                        >
                            {{ t(`groups.rings.kinds.${kind}`) }}
                        </button>
                    </div>
                    <span
                        v-for="m in ring.members"
                        :key="m.term"
                        class="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs"
                        :class="m.role === 'both' ? '' : 'border-dashed'"
                        :data-role="m.role"
                    >
                        <TooltipHint :text="t(`groups.rings.role.${m.role}`)">
                            <button type="button" class="inline-flex items-center gap-1" @click="turnRole(index, m.term)">
                                <span>{{ m.term }}</span>
                                <span v-if="m.role !== 'both'" class="text-muted-foreground">
                                    {{ t(`groups.rings.mark.${m.role}`) }}
                                </span>
                            </button>
                        </TooltipHint>
                        <button
                            type="button"
                            class="text-muted-foreground hover:text-foreground"
                            :aria-label="t('groups.rings.removeTerm', { term: m.term })"
                            @click="removeTerm(index, m.term)"
                        >
                            <X class="size-3" />
                        </button>
                    </span>
                    <Input
                        v-model="adding[index]"
                        class="h-7 w-36 text-xs"
                        :placeholder="t('groups.rings.addTerm')"
                        @keydown.enter.prevent="addTerm(index)"
                        @blur="addTerm(index)"
                    />
                    <Button
                        variant="ghost"
                        size="sm"
                        class="ml-auto"
                        :aria-label="t('groups.rings.removeRing')"
                        @click="removeRing(index)"
                    >
                        <X class="size-3.5" />
                    </Button>
                    <p
                        v-if="clashOf(ring, warnings)"
                        class="flex w-full items-center gap-1.5 text-xs text-accent-amber-ink"
                        data-ring-clash
                    >
                        <TriangleAlert class="size-3.5 shrink-0" />
                        {{ clashText(ring) }}
                    </p>
                </li>
            </ul>
        </template>
    </section>
</template>
