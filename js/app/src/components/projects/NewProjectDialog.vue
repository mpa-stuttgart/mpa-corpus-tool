<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useElementBounding, useWindowSize } from "@vueuse/core";
import { Loader2 } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import {
    Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
    Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { useAuthStore } from "@/stores/auth";
import { preferredGroup, useProjectsStore } from "@/stores/projects";
import AspectRunsPreview from "./AspectRunsPreview.vue";
import AspectScopePicker from "./AspectScopePicker.vue";
import { ALL } from "./aspectLevels";
import { sideFor } from "./sideCard";

/**
 * What kind of project is this going to be?
 *
 * There used to be one kind, so the question did not exist and a name in a
 * field was the whole of it. Since a project can be bound to a directory
 * somewhere else — mirrored, not copied — the kind has to be chosen first, and
 * what is asked next depends on it: a name, or which connected machine and
 * which of the directories IT offers.
 *
 * The controls are the application's own (`ui/select`), including the ones
 * that show what a PLUGIN offers: a native `<select>` renders in the operating
 * system's style, ignores the theme and drops out of the type of the page
 * around it. Where the values come from is not a reason for a control to look
 * foreign.
 *
 * The kinds come from the server (`GET /api/project-sources`) and are not a
 * list in this file. A deployment with no agent connected sees exactly one
 * kind and a field, which is what it had before; a deployment with three
 * agents sees them without this component learning anything about directories.
 */
const props = defineProps<{ open: boolean }>();
const emit = defineEmits<{
    "update:open": [value: boolean];
    created: [id: number];
}>();

const { t } = useI18n();
const store = useProjectsStore();
const auth = useAuthStore();


/** The group the project is created in: since 2026-10-15 the one its maker
 *  reads in (the server offers only that one), so there is nothing to pick.
 *  As a string, as the select that offered several kept it. */
const groupId = ref("");

/** Where "what runs" is asked: through the group the project is made in,
 *  which its admins may ask (2026-10-15); the global admin without a group
 *  picked asks the pipeline itself. `null` while there is no graph. */
const runsAt = computed(() => {
    if (store.aspectPipelineId == null) return null;
    if (groupId.value) return `/api/groups/${groupId.value}/aspects/runs`;
    return auth.user?.isAdmin
        ? `/api/admin/pipelines/${store.aspectPipelineId}/aspect-preview`
        : null;
});

const name = ref("");
const kind = ref("builtin");
const instanceId = ref("");
const rootPath = ref("");
/** The BASE this project is created with — what its files are analysed for.
 *
 *  Asked HERE and not left for afterwards, because a project created with no
 *  answer analyses only the steps no aspect caps, which for a real graph is
 *  close to nothing: the files arrive, the run says done, and the reason is
 *  nowhere on screen. `null` is "not answered", which is what the API stores
 *  when nobody says anything at all. */
const aspects = ref<string[] | null>(null);
/** Whether the regular runs pick the new project up. On unless a share says
 *  otherwise — a default, like the aspects above. */
const analysisEnabled = ref(true);
const busy = ref(false);
const error = ref<string>();

/** "What runs" for the scope below, drawn as a card beside the dialog — inside
 *  it, it was under the fold on a laptop screen. */
const preview = ref<{ aspects: string[]; title: string }>({ aspects: [], title: "" });
const CARD_WIDTH = 288;
/** The header spans the content box; the dialog's own edge is `p-6` further out. */
const DIALOG_PADDING = 24;
const header = ref(null);
const bounds = useElementBounding(header);
const { width: viewportWidth } = useWindowSize();
const side = computed(() => sideFor(
    { left: bounds.left.value - DIALOG_PADDING, right: bounds.right.value + DIALOG_PADDING },
    viewportWidth.value, CARD_WIDTH, 12,
));

const sources = computed(() => store.sources);
const source = computed(() => sources.value.find((s) => s.id === kind.value));
const instances = computed(() => source.value?.instances ?? []);
const instance = computed(() =>
    instances.value.find((i) => i.instance_id === instanceId.value),
);
const roots = computed(() => instance.value?.roots ?? []);
const root = computed(() => roots.value.find((r) => r.path === rootPath.value));

/** What this platform would be allowed to do in the chosen directory, in the
 *  words a person uses for it. Read-only is the normal answer and is said
 *  plainly rather than left blank — "nothing listed here" and "nobody has
 *  looked yet" would otherwise look the same. */
const allowed = computed(() => {
    const write = root.value?.write ?? [];
    if (!write.length) return t("projects.access.readOnlyHint");
    return t("projects.access.allows", {
        what: write.map((w) => t(`projects.access.permission.${w}`)).join(", "),
    });
});

/** A directory that is already a project must not become a second one over the
 *  same files. It stays visible — hiding it would make a person look for a
 *  directory they can see on the machine and cannot find here — and it cannot
 *  be chosen. */
function taken(offer: { bound_project_id?: number | null }): boolean {
    return Boolean(offer.bound_project_id);
}

/** The empty string is a real answer here — it is the agent's root itself, the
 *  whole share rather than one directory in it — and it is also what reka's
 *  Select reserves for "nothing chosen"; an item carrying it throws. So the
 *  control speaks a sentinel and the request gets the real path. */
const ROOT_PATH = ".";
const rootChoice = computed({
    get: () => (rootPath.value === "" ? ROOT_PATH : rootPath.value),
    set: (value: string) => (rootPath.value = value === ROOT_PATH ? "" : value),
});

/** A mirrored project is named after the directory unless somebody says
 *  otherwise — typing the folder's own name again is not a decision. */
const suggestion = computed(() => {
    if (kind.value === "builtin") return "";
    return root.value?.label ?? "";
});

const ready = computed(() => {
    if (!name.value.trim() && !suggestion.value) return false;
    if (!groupId.value) return false;
    if (kind.value === "builtin") return true;
    if (!instanceId.value || !root.value) return false;
    return !taken(root.value);
});

watch(
    () => props.open,
    (open) => {
        if (!open) return;
        error.value = undefined;
        // Everything, unless a share says otherwise: a project nobody
        // configures should be analysed, not silently skipped.
        aspects.value = [ALL];
        analysisEnabled.value = true;
        groupId.value = String(preferredGroup(store.creatableGroups)?.id ?? "");
        void store.loadSources();
    },
);

// What a SHARE says its projects are for is a default here and nothing more:
// the machine holding the files is the only place that can answer before the
// project exists, and afterwards the base belongs to the project (the same rule
// `adopt_offers` follows for an auto-created one). So it fills the control in
// and a person can still change it before pressing create.
watch(root, (chosen) => {
    if (chosen?.aspects) aspects.value = [...chosen.aspects];
    if (chosen) analysisEnabled.value = chosen.analysis_enabled !== false;
});

// Choosing a kind, or a machine, resets what hangs off it — an instance id
// from another plugin is not a valid answer to this question.
watch(kind, () => {
    instanceId.value = instances.value[0]?.instance_id ?? "";
});
watch(instanceId, () => {
    rootPath.value = (roots.value.find((r) => !taken(r)) ?? roots.value[0])?.path ?? "";
});

async function create(): Promise<void> {
    busy.value = true;
    error.value = undefined;
    const id = await store.create(
        name.value.trim() || suggestion.value,
        undefined,
        kind.value === "builtin"
            ? undefined
            : { plugin: kind.value, instance: instanceId.value, path: rootPath.value },
        aspects.value ?? undefined,
        kind.value === "builtin" ? true : analysisEnabled.value,
        Number(groupId.value),
    );
    busy.value = false;
    if (id === null) {
        error.value = store.error ?? t("projects.new.failed");
        return;
    }
    name.value = "";
    emit("created", id);
    emit("update:open", false);
}
</script>

<template>
    <Dialog :open="open" @update:open="emit('update:open', $event)">
        <DialogContent class="max-h-[90dvh] grid-rows-[auto_minmax(0,1fr)_auto] sm:max-w-lg">
            <DialogHeader ref="header">
                <DialogTitle>{{ t("projects.new.title") }}</DialogTitle>
                <DialogDescription>{{ t("projects.new.description") }}</DialogDescription>
            </DialogHeader>

            <ScrollArea class="-mx-6 min-h-0">
            <div class="grid gap-4 px-6">
                <!-- The kind. One row each, with what it means underneath:
                     "mirrored, not copied" is the whole decision. -->
                <div class="grid gap-1.5">
                    <Label class="text-xs text-muted-foreground">
                        {{ t("projects.new.kind") }}
                    </Label>
                    <div class="grid gap-1.5">
                        <button
                            v-for="s in sources"
                            :key="s.id"
                            type="button"
                            class="rounded-[10px] border px-3 py-2 text-left text-sm transition-colors"
                            :class="s.id === kind ? 'border-primary bg-accent' : 'hover:bg-accent/50'"
                            @click="kind = s.id"
                        >
                            <span class="font-medium">{{ s.name }}</span>
                            <span class="block text-xs text-muted-foreground">
                                {{ s.hint }}
                            </span>
                        </button>
                    </div>
                </div>

                <!-- What a connector needs: which machine, and which of the
                     directories it offers. Never a free-text path — what may
                     be bound is what the agent listed. -->
                <template v-if="source && source.kind === 'connector'">
                    <div class="grid gap-1.5">
                        <Label class="text-xs text-muted-foreground">
                            {{ t("projects.new.instance") }}
                        </Label>
                        <Select v-model="instanceId">
                            <SelectTrigger class="w-full" :aria-label="t('projects.new.instance')">
                                <SelectValue :placeholder="t('projects.new.instance')" />
                            </SelectTrigger>
                            <SelectContent>
                                <SelectItem
                                    v-for="i in instances"
                                    :key="i.instance_id"
                                    :value="i.instance_id"
                                >
                                    {{ i.name }}{{ i.uploads ? "" : ` · ${t("projects.new.readOnly")}` }}
                                </SelectItem>
                            </SelectContent>
                        </Select>
                    </div>
                    <div class="grid gap-1.5">
                        <Label class="text-xs text-muted-foreground">
                            {{ t("projects.new.directory") }}
                        </Label>
                        <Select v-model="rootChoice">
                            <SelectTrigger class="w-full" :aria-label="t('projects.new.directory')">
                                <SelectValue :placeholder="t('projects.new.directory')" />
                            </SelectTrigger>
                            <SelectContent>
                                <SelectItem
                                    v-for="r in roots"
                                    :key="r.path"
                                    :value="r.path || ROOT_PATH"
                                    :disabled="taken(r)"
                                >
                                    {{ r.label }}
                                    <span v-if="taken(r)" class="text-muted-foreground">
                                        · {{ t("projects.new.alreadyBound") }}
                                    </span>
                                    <span v-else-if="r.declined" class="text-muted-foreground">
                                        · {{ t("projects.new.declined") }}
                                    </span>
                                    <span
                                        v-else-if="r.create === 'auto'"
                                        class="text-muted-foreground"
                                    >
                                        · {{ t("projects.new.auto") }}
                                    </span>
                                </SelectItem>
                            </SelectContent>
                        </Select>
                        <!-- What the holder allows here, before anybody binds
                             it: the same list the tree's controls come from,
                             and the reason two menu entries will be missing. -->
                        <p class="text-muted-foreground text-xs">{{ allowed }}</p>
                    </div>
                </template>

                <div class="grid gap-1.5">
                    <Label class="text-xs text-muted-foreground">
                        {{ t("projects.new.name") }}
                    </Label>
                    <Input v-model="name" :placeholder="suggestion || t('projects.newPlaceholder')" />
                </div>

                <!-- What these files will be analysed FOR. The last question
                     and not an afterthought: a project created without an
                     answer looks finished and computes almost nothing. -->
                <div v-if="store.aspectCatalog.length" class="grid gap-1.5">
                    <Label class="text-xs text-muted-foreground">
                        {{ t("projects.scope.titleProject") }}
                    </Label>
                    <div class="rounded-[10px] border px-3 py-2">
                        <AspectScopePicker
                            :levels="store.aspectLevels"
                            :catalog="store.aspectCatalog"
                            :own="aspects"
                            variant="project"
                            :analysis-enabled="analysisEnabled"
                            @update="aspects = $event"
                            @update:analysis="analysisEnabled = $event"
                            @preview="preview = $event"
                        />
                        <div v-if="side === 'below' && runsAt != null" class="mt-3 border-t pt-2">
                            <AspectRunsPreview
                                :endpoint="runsAt"
                                :aspects="preview.aspects"
                                :title="preview.title"
                            />
                        </div>
                    </div>
                </div>

                <p v-if="error" class="text-sm text-destructive">{{ error }}</p>
            </div>
            </ScrollArea>

            <!-- Beside the dialog, level with its top, so what the chosen scope
                 runs is on screen next to the choice rather than below it. -->
            <div
                v-if="store.aspectCatalog.length && side !== 'below' && runsAt != null"
                class="bg-background absolute top-0 w-72 rounded-lg border shadow-lg"
                :class="side === 'right' ? 'left-full ml-3' : 'right-full mr-3'"
            >
                <ScrollArea class="max-h-[90dvh]">
                    <div class="p-4">
                        <AspectRunsPreview
                            :endpoint="runsAt"
                            :aspects="preview.aspects"
                            :title="preview.title"
                        />
                    </div>
                </ScrollArea>
            </div>

            <DialogFooter>
                <Button variant="ghost" @click="emit('update:open', false)">
                    {{ t("projects.new.cancel") }}
                </Button>
                <Button :disabled="!ready || busy" @click="create">
                    <Loader2 v-if="busy" class="mr-1 size-4 animate-spin" />
                    {{ t("projects.new.create") }}
                </Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>
</template>
