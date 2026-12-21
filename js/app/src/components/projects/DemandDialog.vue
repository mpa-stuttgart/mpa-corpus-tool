<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2 } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import {
    Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";

/**
 * Compute one thing about one report, now — a demand.
 *
 * The other half of the aspect design, and deliberately not the same mechanism.
 * Granting an aspect is standing configuration about FILES and it widens: the
 * whole branch of every file the grant reaches goes into the backlog. That is
 * right for "this project is here for its figures" and wrong for the question a
 * person standing in front of one report has, which is always about a thing —
 * the figures of THIS report, the text of THIS page.
 *
 * So this asks for a thing, computes the chain to it, and stops. It never
 * widens (not the other pages, not the step's backlog, not downstream) and it
 * recomputes nothing below. What it produces is, for the standing pipeline,
 * finished work under the ordinary keys — so pressing it twice is a SELECT the
 * second time, and this dialog does not have to remember anything.
 *
 * Two steps, because the first one can be expensive. The preview says how much
 * is open and WHICH MODELS are not resident; only then is there a button that
 * spends. A resident model answers in seconds, a cold one costs up to the whole
 * cold-start budget of the cluster, and paying that without asking is not a
 * choice a person made.
 */
const props = defineProps<{
    open: boolean;
    /** The report. `null` closes the dialog — it has nothing to be about. */
    fileId: number | null;
    fileName?: string;
}>();
const emit = defineEmits<{
    "update:open": [value: boolean];
    /** Something was computed: the caller reloads what it shows. */
    served: [items: number];
}>();

const { t } = useI18n();

/** The engine's three words (`mpa_corpus.demand.WHATS`), not a fourth
 *  vocabulary: the agent's tool and this control ask the same thing, and which
 *  content types they mean is resolved once against the graph. */
const WHATS = ["page_texts", "figures", "figure_texts"] as const;
type What = (typeof WHATS)[number];

const what = ref<What>("page_texts");
/** Empty means the whole report, which is a real and much more expensive
 *  answer — so it is said in words beside the field rather than implied. */
const page = ref("");
const preview = ref<{
    items: number;
    unknown: boolean;
    cold: string[];
    steps: { node_id: string; kind: string; items: number; final: boolean }[];
} | null>(null);
const busy = ref(false);
const working = ref(false);
const error = ref<string>();
const done = ref<number | null>(null);

const body = computed(() => ({
    what: what.value,
    file_id: props.fileId,
    page: page.value.trim() ? Number(page.value.trim()) : null,
}));

async function post(url: string, extra: object = {}): Promise<unknown> {
    const res = await fetch(url, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body.value, ...extra }),
    });
    const data = await res.json().catch(() => null);
    if (!res.ok) {
        const detail = (data as { detail?: unknown } | null)?.detail;
        throw new Error(
            typeof detail === "string"
                ? t(`projects.demand.reason.${detail}`)
                : t("projects.demand.failed"),
        );
    }
    return data;
}

async function ask(): Promise<void> {
    if (props.fileId === null) return;
    busy.value = true;
    error.value = undefined;
    preview.value = null;
    done.value = null;
    try {
        preview.value = (await post("/api/admin/demand/preview")) as typeof preview.value;
    } catch (e) {
        error.value = e instanceof Error ? e.message : String(e);
    } finally {
        busy.value = false;
    }
}

async function run(): Promise<void> {
    working.value = true;
    error.value = undefined;
    try {
        // `accept_cold` only where the preview actually said a model is cold, so
        // the flag is an answer to a question that was asked and not a
        // permanent opt-out the surface carries around.
        const out = (await post("/api/admin/demand", {
            accept_cold: Boolean(preview.value?.cold.length),
        })) as { items: number };
        done.value = out.items;
        emit("served", out.items);
    } catch (e) {
        error.value = e instanceof Error ? e.message : String(e);
    } finally {
        working.value = false;
    }
}

// Every change of the question invalidates the answer. Leaving a stale price on
// screen beside a changed question is the one thing this dialog must not do.
watch([what, page], () => {
    preview.value = null;
    done.value = null;
});
watch(
    () => props.open,
    (open) => {
        if (!open) return;
        preview.value = null;
        done.value = null;
        error.value = undefined;
        page.value = "";
    },
);
</script>

<template>
    <Dialog :open="open" @update:open="emit('update:open', $event)">
        <DialogContent class="sm:max-w-lg">
            <DialogHeader>
                <DialogTitle>{{ t("projects.demand.title") }}</DialogTitle>
                <DialogDescription>
                    {{ t("projects.demand.description", { file: fileName ?? "" }) }}
                </DialogDescription>
            </DialogHeader>

            <div class="grid gap-4">
                <div class="grid gap-1.5">
                    <Label class="text-muted-foreground text-xs">
                        {{ t("projects.demand.what") }}
                    </Label>
                    <div class="grid gap-1.5">
                        <button
                            v-for="w in WHATS"
                            :key="w"
                            type="button"
                            class="rounded-[10px] border px-3 py-2 text-left text-sm transition-colors"
                            :class="w === what ? 'border-primary bg-accent' : 'hover:bg-accent/50'"
                            @click="what = w"
                        >
                            <span class="font-medium">
                                {{ t(`projects.demand.option.${w}`) }}
                            </span>
                            <span class="text-muted-foreground block text-xs">
                                {{ t(`projects.demand.optionHint.${w}`) }}
                            </span>
                        </button>
                    </div>
                </div>

                <div class="grid gap-1.5">
                    <Label class="text-muted-foreground text-xs">
                        {{ t("projects.demand.page") }}
                    </Label>
                    <Input
                        v-model="page"
                        inputmode="numeric"
                        :placeholder="t('projects.demand.wholeFile')"
                    />
                </div>

                <!-- The price, and it is two facts. `unknown` says the count is
                     a FLOOR: how many crops cutting a page will find is not
                     knowable before the page is cut, so nothing here invents a
                     total. -->
                <div v-if="preview" class="rounded-[10px] border px-3 py-2 text-sm">
                    <p v-if="!preview.items">{{ t("projects.demand.nothingOpen") }}</p>
                    <template v-else>
                        <p>
                            {{ preview.unknown
                                ? t("projects.demand.atLeast", { n: preview.items })
                                : t("projects.demand.exactly", { n: preview.items }) }}
                        </p>
                        <p
                            v-if="preview.cold.length"
                            class="text-muted-foreground mt-1 text-xs"
                        >
                            {{ t("projects.demand.cold", {
                                models: preview.cold.join(", ") }) }}
                        </p>
                    </template>
                </div>

                <p v-if="done !== null" class="text-sm">
                    {{ t("projects.demand.done", { n: done }) }}
                </p>
                <p v-if="error" class="text-destructive text-sm">{{ error }}</p>
            </div>

            <DialogFooter>
                <Button variant="ghost" @click="emit('update:open', false)">
                    {{ t("projects.demand.close") }}
                </Button>
                <Button variant="outline" :disabled="busy || fileId === null" @click="ask">
                    <Loader2 v-if="busy" class="mr-1 size-4 animate-spin" />
                    {{ t("projects.demand.check") }}
                </Button>
                <!-- Offered only after the price is on screen, and only when
                     there is something to do. This is the button that spends. -->
                <Button
                    :disabled="!preview || !preview.items || working"
                    @click="run"
                >
                    <Loader2 v-if="working" class="mr-1 size-4 animate-spin" />
                    {{ preview?.cold.length
                        ? t("projects.demand.runCold")
                        : t("projects.demand.run") }}
                </Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>
</template>
