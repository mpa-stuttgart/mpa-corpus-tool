<script setup lang="ts">
/**
 * The image plugin's viewer: the picture, and what the platform said about it.
 *
 * The smallest useful plugin surface there is, and that is what makes it worth
 * writing: a `.png` in a project needs no reader, no text layer and no
 * navigation — it needs to be shown at a size you can judge, with the
 * description the pipeline produced beside it, and a way to quote it into the
 * chat.
 *
 * Two things here are different from the PDF surface and both are the point:
 *
 *   * **there is no locator**, so there is no page to scroll to and no place
 *     to name. The item IS the file. Everything that would read a locator is
 *     simply absent rather than defaulting to 1;
 *   * **the description comes from the HOST's analysis**, not from this
 *     plugin. `vision.describe` wrote it, `store.figure` projected it, and
 *     `?text=1` reads it back. This plugin contributes no analysis at all —
 *     showing somebody else's statement about your own item is what the
 *     contract is for.
 *
 * What is shared with the host, and what is not, is unchanged from the PDF
 * surface: `vue` and `vue-i18n` through the page's import map, Tailwind over
 * the host's design tokens, and none of the host's components or stores.
 */
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Quote, ZoomIn, ZoomOut } from "@lucide/vue";
import type { ViewerContext } from "@mpa/plugin-sdk";
import { usePluginHost } from "./host";
import {
    clampZoom, DEFAULT_ZOOM, isDrawing, itemsUrl, mediaUrl, SIZES, summarise,
    type PictureItem,
} from "./items";
import { messages } from "./messages";
import Button from "./ui/Button.vue";
import Tooltip from "./ui/Tooltip.vue";

const props = defineProps<{
    /** Everything about this mount: the file, where the host would like the
     *  viewer to be, what to paint there, whether it owns the keyboard and
     *  whether there is anywhere to quote into. */
    view: ViewerContext;
    /** Which of this plugin's types the file was divided into — its picture
     *  or, for an SVG, its drawing — namespaced by the id the deployment
     *  registered it under, never a literal `image/picture`. */
    itemType: string;
}>();

/** A drawing's text is its own words, not a description, so its card and its
 *  toolbar say what it is — and an empty one has not been READ yet rather
 *  than not described. */
const drawing = computed(() => isDrawing(props.itemType));
const kindLabel = computed(() => t(drawing.value ? "drawing" : "picture"));
const emptyText = computed(() =>
    t(drawing.value ? "unreadDrawing" : "undescribed"));

/** Where the host would like this viewer, when it named a place at all. A file
 *  holds one picture today, so this only ever highlights; it is read this way
 *  because a type that later carries regions would not change this component
 *  at all. */
const focused = computed(() => props.view.focus.value?.item ?? null);
const fileId = computed(() => props.view.file.id);

/** The file itself, through the host's one door — and PINNED to the generation
 *  it was opened at, so bytes that have since been replaced fail loudly rather
 *  than being drawn under an address that named the old ones. */
const fileHref = computed(() =>
    host.contentUrl(fileId.value, { version: props.view.file.version }));

const host = usePluginHost();
/** The picture's address from this page: the host may be served under a path,
 *  and an `<img src>` is not a `fetch` the host can place there for us
 *  (ui_sdk 2.5; an older host has no `apiUrl` and is at the root). */
const pictureSrc = (picture: Pick<PictureItem, "id" | "type">) => {
    const path = mediaUrl(picture, maxPx.value);
    return host.apiUrl?.(path) ?? path;
};
const { t } = useI18n({ useScope: "local", messages, fallbackLocale: "de" });

const state = ref<"loading" | "ready" | "failed">("loading");
const pictures = ref<PictureItem[]>([]);
/** The browser could not decode the file's own bytes — only reachable in the
 *  not-yet-analysed branch, where there is no plugin rendering to fall back
 *  on. TIFF and BMP are the two that get here. */
const rawFailed = ref(false);
const zoom = ref(DEFAULT_ZOOM);
const maxPx = computed(() => SIZES[zoom.value]);

/** The rendered figures, so a cited picture can be scrolled to. */
const nodes = new Map<number, HTMLElement>();
function keep(id: number, el: unknown) {
    if (el instanceof HTMLElement) nodes.set(id, el);
    else nodes.delete(id);
}

/**
 * Which answer belongs to which question. Switching files while a slow one is
 * in flight is ordinary here — a file is a click away — and without the token
 * the older answer wins whenever it happens to arrive second.
 */
let inFlight = 0;

async function load() {
    const token = ++inFlight;
    state.value = "loading";
    pictures.value = [];
    rawFailed.value = false;
    nodes.clear();
    try {
        const response = await fetch(itemsUrl(fileId.value, props.itemType));
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const body = (await response.json()) as { items?: PictureItem[] };
        if (token !== inFlight) return;
        pictures.value = body.items ?? [];
        state.value = "ready";
    } catch {
        if (token === inFlight) state.value = "failed";
    }
}

onMounted(load);
watch(() => [fileId.value, props.itemType], load);

// Opened from a citation: put that picture where the eye is, once it exists.
watch([state, () => focused.value?.id], async () => {
    if (state.value !== "ready" || !focused.value) return;
    await nextTick();
    nodes.get(focused.value.id)?.scrollIntoView({ block: "start" });
}, { immediate: true });

/**
 * Hand a picture back to whatever is listening — the chat composer today.
 *
 * No `page`. There is none, and passing 1 would put a page number into a
 * citation somebody is going to check against a file that has no pages.
 */
function cite(picture: PictureItem) {
    props.view.cite({
        fileId: props.view.file.id,
        file: props.view.file.name,
        itemType: picture.type,
    });
}
</script>

<template>
    <p v-if="state === 'loading'" class="p-3 text-xs text-muted-foreground">
        {{ t("loading") }}
    </p>
    <p v-else-if="state === 'failed'" class="p-3 text-xs text-destructive">
        {{ t("failed") }}
    </p>
    <!--
        No item yet, which is NOT no file. The bytes were stored on upload and
        the file is `ready`; what has not happened is the analysis, and until
        it does the honest thing to show is the file itself. Saying "not a
        picture in the corpus" here read as a lost upload, on the one screen
        whose job is to show that it is not.

        No zoom and no quoting in this branch: both address an item, and there
        is none — a zoom step asks the plugin for a rendering, and a citation
        names something the corpus can be asked about again later.
    -->
    <div v-else-if="!pictures.length" class="p-3">
        <figure class="overflow-hidden rounded-lg border border-border bg-card">
            <img
                v-if="!rawFailed"
                class="block h-auto w-full"
                :alt="view.file.name"
                :src="fileHref"
                @error="rawFailed = true"
            />
            <figcaption
                class="border-t border-border px-2 py-1.5 text-xs
                       text-muted-foreground"
            >
                {{ rawFailed ? t("rawFailed") : t("notAnalysed") }}
            </figcaption>
        </figure>
    </div>
    <div v-else class="flex flex-col gap-3 p-3">
        <div class="flex items-center gap-1.5">
            <Button
                size="icon"
                :disabled="zoom <= 0"
                :tooltip="t('zoomOut')"
                @click="zoom = clampZoom(zoom - 1)"
            >
                <ZoomOut class="size-3.5" />
            </Button>
            <Button
                size="icon"
                :disabled="zoom >= SIZES.length - 1"
                :tooltip="t('zoomIn')"
                @click="zoom = clampZoom(zoom + 1)"
            >
                <ZoomIn class="size-3.5" />
            </Button>
            <span class="text-xs text-muted-foreground">{{ kindLabel }}</span>
        </div>

        <figure
            v-for="picture in pictures"
            :key="picture.id"
            :ref="(el) => keep(picture.id, el)"
            class="overflow-hidden rounded-lg border border-border bg-card"
            :class="picture.id === focused?.id ? 'ring-2 ring-ring' : ''"
        >
            <img
                v-if="picture.media"
                class="block h-auto w-full"
                loading="lazy"
                :alt="summarise(picture.text) || kindLabel"
                :src="pictureSrc(picture)"
            />
            <p v-else class="px-2 py-6 text-center text-xs text-muted-foreground">
                {{ t("noPicture") }}
            </p>
            <figcaption
                class="flex items-start justify-between gap-2 border-t border-border
                       px-2 py-1.5 text-xs text-muted-foreground"
            >
                <Tooltip :text="picture.text || undefined">
                    <span>
                        {{ summarise(picture.text) || emptyText }}
                        <template v-if="picture.id === focused?.id">
                            · {{ t("cameFrom") }}
                        </template>
                    </span>
                </Tooltip>
                <Button size="sm" @click="cite(picture)">
                    <Quote class="size-3" />
                    {{ t("cite") }}
                </Button>
            </figcaption>
        </figure>
    </div>
</template>
