<script setup lang="ts">
/**
 * The office reader — a Word document as pages, a presentation as slides, a
 * workbook as sheets, drawn in the browser by `@silurus/ooxml`, with the
 * things the PDF reader does around its pages: go where a citation points,
 * paint what it rests on, search, quote by dragging, download.
 *
 * The analysis does not see what this draws. It divides a Word document at
 * its HEADINGS (pages are this layout's, and nobody else's), a presentation
 * into slides and a workbook into sheets; so a slide or a sheet is gone to by
 * number, and a section is FOUND — by the sentences the citation rests on, or
 * by its own opening words, searched for in the drawn document.
 *
 * Nothing here reaches into the application. `vue`, `vue-i18n` and the colour
 * tokens are shared; the components are this package's own.
 */
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import { onKeyStroke, useEventListener } from "@vueuse/core";
import {
    ChevronDown, ChevronUp, Download, FileX, Loader2, Maximize, Search, X,
    ZoomIn, ZoomOut,
} from "@lucide/vue";
import type { PluginCitation, ViewerContext } from "@mpa/plugin-sdk";
import { usePluginHost } from "./host";
import { mount, type Surface } from "./engines";
import {
    cleanSelection, formatOf, itemsUrl, openingOf, probesFor, renditionOf,
    sectionOfQuote, targetOf, type PartItem, type PartTypes,
} from "./items";
import {
    conversionErrorOf, isEncrypted, loadErrorOf, messages, retries, type LoadError,
} from "./messages";
import Button from "./ui/Button.vue";
import Tooltip from "./ui/Tooltip.vue";
import Input from "./ui/Input.vue";
import ScrollThumb from "./ui/ScrollThumb.vue";

const props = defineProps<{
    /** Everything about this mount: the file, where the host would like the
     *  reader to be, what to paint there, whether it owns the keyboard, and
     *  whether there is anywhere to quote into. */
    view: ViewerContext;
    /** This plugin's type ids, built from the id it was registered under. */
    types: PartTypes;
}>();

const host = usePluginHost();
const { t } = useI18n({ useScope: "local", messages, fallbackLocale: "de" });

const format = computed(() => formatOf(props.view.file.mediaType, props.view.file.name));
const stage = ref<HTMLElement | null>(null);
const surface = shallowRef<Surface | null>(null);
const loading = ref(true);
/** An old file the legacy reader refused is being converted for this reader. */
const converting = ref(false);
const error = ref<LoadError | null>(null);
const position = ref(0);
const total = ref(0);
const sheetNames = ref<readonly string[]>([]);
/** The parts the analysis made of this file, with their text for a Word
 *  document (a section is found and a quote is placed by its words). Empty
 *  while nothing has divided the file — then a citation goes to the file. */
const parts = ref<PartItem[]>([]);

/**
 * The pin to the cited generation can be DROPPED, by a person: a citation into
 * a since-replaced generation answers 409, which is right — a pinned request
 * must fail loudly rather than quietly be something else — and the reader then
 * offers the current bytes as a choice.
 */
const unpinned = ref(false);

// --- loading ------------------------------------------------------------------

let opening = 0;

async function open() {
    const seq = ++opening;
    clearSurface();
    const kind = format.value;
    if (!kind) {
        loading.value = false;
        return;
    }
    void loadParts(kind, seq);
    // An Office 97–2003 file is drawn from the OOXML its conversion made, where
    // there is one: the host answers a rendition it does not have with the
    // file, and says which it served. Without one the library's legacy reader
    // draws the file itself, and only what that reader refuses is converted,
    // now, for this reader (`make`).
    const rendition = renditionOf(props.view.file.mediaType, props.view.file.name);
    const got = await fetchBytes(seq, rendition);
    if (!got) return;
    const made = await drawOrConvert(kind, seq, rendition, got);
    if (!made) return;
    if (seq !== opening) {
        made.destroy();
        return;
    }
    surface.value = made;
    total.value = made.count();
    position.value = made.position();
    sheetNames.value = made.names();
    loading.value = false;
    converting.value = false;
    await goToFocus();
}

/** Tear down what the previous file drew and show "loading" again. */
function clearSurface() {
    surface.value?.destroy();
    surface.value = null;
    stage.value?.replaceChildren();
    loading.value = true;
    converting.value = false;
    error.value = null;
    position.value = 0;
    total.value = 0;
}

type Kind = NonNullable<typeof format.value>;

/** Mount the bytes on the stage — null once another file is being opened. */
async function draw(kind: Kind, seq: number, data: ArrayBuffer,
                    legacy: boolean): Promise<Surface | null> {
    await nextTick();
    if (seq !== opening || !stage.value) return null;
    return mount(kind, stage.value, data, {
        onPosition: (index, count) => {
            position.value = index;
            total.value = count;
        },
        onError: (e) => console.warn("[office] a part could not be drawn", e),
    }, { legacy });
}

/** Draw what came back; what the legacy reader refuses is converted now, for
 *  this reader, and drawn from the conversion. Null after a failure has been
 *  shown, or once another file is being opened. */
async function drawOrConvert(
    kind: Kind,
    seq: number,
    rendition: string | undefined,
    got: { data: ArrayBuffer; converted: boolean },
): Promise<Surface | null> {
    try {
        return await draw(kind, seq, got.data, !!rendition && !got.converted);
    } catch (e) {
        console.warn("[office] the document could not be drawn", e);
        if (seq !== opening) return null;
        if (isEncrypted(e)) {
            fail("encrypted");
            return null;
        }
        if (!rendition || got.converted) {
            fail("unreadable");
            return null;
        }
        // The legacy reader refused it: converted now, for this reader.
        converting.value = true;
        const conversion = await fetchBytes(seq, rendition, true);
        if (!conversion) return null;
        if (!conversion.converted) {
            fail("unconvertible");
            return null;
        }
        try {
            return await draw(kind, seq, conversion.data, false);
        } catch (again) {
            console.warn("[office] the converted document could not be drawn", again);
            if (seq === opening) fail("unreadable");
            return null;
        }
    }
}

function fail(why: LoadError) {
    loading.value = false;
    converting.value = false;
    error.value = why;
}

/**
 * The file's bytes, or the rendition asked for where the host has it —
 * `converted` says which came back. With `make` the host has the plugin make
 * a rendition it does not have yet (ui_sdk 2.4). Null after a failure has
 * been shown, or once another file is being opened.
 */
async function fetchBytes(seq: number, rendition: string | undefined, make = false):
        Promise<{ data: ArrayBuffer; converted: boolean } | null> {
    try {
        const res = await fetch(host.contentUrl(props.view.file.id, {
            version: unpinned.value ? undefined : props.view.file.version,
            ...(rendition ? { rendition } : {}),
            ...(make ? { make } : {}),
        }), { credentials: "same-origin" });
        if (!res.ok) {
            if (seq === opening) fail(make ? conversionErrorOf(res.status) : loadErrorOf(res.status));
            return null;
        }
        const converted = !!rendition && res.headers.get("X-Content-Rendition") === rendition;
        const data = await res.arrayBuffer();
        return seq === opening ? { data, converted } : null;
    } catch {
        if (seq === opening) fail("generic");
        return null;
    }
}

async function loadParts(kind: "docx" | "pptx" | "xlsx", seq: number) {
    const type = kind === "docx" ? props.types.section
        : kind === "pptx" ? props.types.slide : props.types.sheet;
    try {
        const res = await fetch(itemsUrl(props.view.file.id, type, kind === "docx"),
                                { credentials: "same-origin" });
        const body = res.ok ? await res.json() : { items: [] };
        if (seq === opening) parts.value = body.items ?? [];
    } catch {
        if (seq === opening) parts.value = [];
    }
}

watch([() => props.view.file.id, () => props.view.file.version, unpinned],
      () => void open(), { immediate: true, flush: "post" });
watch(() => props.view.file.id, () => (unpinned.value = false));
onBeforeUnmount(() => {
    opening++;
    surface.value?.destroy();
});

// --- going where the host wants -------------------------------------------------

/**
 * Step through the occurrences of each probe until one lands where it should.
 * `at` narrows it to one page/slide/sheet; null takes the first anywhere.
 */
async function land(s: Surface, probes: readonly string[], at: number | null) {
    for (const probe of probes) {
        const found = await s.find(probe);
        for (let i = 0; i < found; i++) {
            const where = await s.next();
            if (where === null) break;
            if (at === null || where === at) return true;
        }
    }
    return false;
}

/** Paint the sentences a claim rests on, else the search terms — where the
 *  cited item is, when it is known where that is. */
async function paint(s: Surface, at: number | null) {
    const focus = props.view.focus.value;
    for (const passage of focus?.passages ?? []) {
        if (await land(s, probesFor(passage), at)) return true;
    }
    for (const term of focus?.terms ?? []) {
        if (term.trim().length >= 3 && await land(s, [term.trim()], at)) return true;
    }
    s.clearFind();
    return false;
}

async function goToFocus() {
    const s = surface.value;
    if (!s) return;
    const focus = props.view.focus.value;
    const target = targetOf(focus?.item, props.types);
    if (target?.kind === "slide") {
        await s.go(target.index);
        await paint(s, target.index);
        return;
    }
    if (target?.kind === "sheet") {
        await s.go(target.index);
        // A sheet stays where the occurrence scrolled it: going to the sheet
        // again would put the grid back at A1, away from the cell.
        if (!(await paint(s, target.index))) await s.go(target.index);
        return;
    }
    if (target?.kind === "section") {
        // The sentences of the claim first: they stand in the cited section
        // and say WHERE in it. Then the section's own opening words.
        if (await paint(s, null)) return;
        const section = parts.value.find((p) => p.locator?.section_no === target.number);
        const opening = openingOf(section?.text ?? "");
        if (opening && await land(s, probesFor(opening), null)) return;
        s.clearFind();
        return;
    }
    if (focus?.terms?.length || focus?.passages?.length) await paint(s, null);
}

watch(() => props.view.focus.value, () => {
    if (!loading.value) void goToFocus();
}, { deep: true });
// The parts arrive on their own request; a section focus needs them.
watch(parts, () => {
    if (!loading.value && targetOf(props.view.focus.value?.item, props.types)?.kind === "section") {
        void goToFocus();
    }
});

// --- what is on screen ---------------------------------------------------------

const here = computed(() => {
    if (format.value === "xlsx") {
        return t("position.xlsx", { name: sheetNames.value[position.value] ?? "" });
    }
    return t(format.value === "pptx" ? "position.pptx" : "position.docx",
             { n: position.value + 1 });
});

/** The part on screen, when it is one the analysis made: a slide or a sheet
 *  is the same place in the drawing and in the corpus. A Word page is not a
 *  part of anything, so a Word document reports a label and no item. */
const shownPart = computed(() => {
    const n = position.value + 1;
    if (format.value === "pptx") return parts.value.find((p) => p.locator?.slide_no === n);
    if (format.value === "xlsx") return parts.value.find((p) => p.locator?.sheet_no === n);
    return undefined;
});

watch([position, loading, shownPart], () => {
    if (loading.value || error.value || !format.value) return;
    const part = shownPart.value;
    props.view.showing({
        label: `${props.view.file.name}, ${here.value}`,
        ...(part ? { item: { fileId: props.view.file.id, fileVersion: props.view.file.version,
                             type: part.type, id: part.id, locator: part.locator ?? {} } } : {}),
    });
});

// --- navigation, zoom, search ---------------------------------------------------

function step(delta: number) {
    const s = surface.value;
    if (!s) return;
    const next = Math.min(Math.max(0, position.value + delta), Math.max(0, total.value - 1));
    position.value = next;
    void s.go(next);
}

const searchOpen = ref(false);
const query = ref("");
const searched = ref("");
const matches = ref(0);
const searchInput = ref<InstanceType<typeof Input> | null>(null);

async function search(direction: 1 | -1 = 1) {
    const s = surface.value;
    const wanted = query.value.trim();
    if (!s || !wanted) return;
    if (wanted !== searched.value) {
        searched.value = wanted;
        matches.value = await s.find(wanted);
    }
    if (matches.value) await (direction > 0 ? s.next() : s.prev());
}

function closeSearch() {
    searchOpen.value = false;
    query.value = "";
    searched.value = "";
    matches.value = 0;
    surface.value?.clearFind();
}

watch(searchOpen, (open) => {
    if (open) void nextTick(() => searchInput.value?.focus());
});

onKeyStroke("f", (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey) return;
    if (!props.view.active.value || !surface.value) return;
    e.preventDefault();
    searchOpen.value = true;
    void nextTick(() => searchInput.value?.focus());
});

// --- quoting by dragging --------------------------------------------------------

/**
 * A selection dragged out of the drawn document, handed to the host as a quote.
 * A slide is cited as the slide it is on; a Word passage as the SECTION whose
 * text holds it (`sectionOfQuote`), because a page of this layout is an
 * address nobody else can find — and as the file when no section does.
 */
function citationFor(text: string, at: number): PluginCitation {
    const base = { fileId: props.view.file.id, file: props.view.file.name, text };
    if (format.value === "pptx") {
        const slide = parts.value.find((p) => p.locator?.slide_no === at + 1);
        return { ...base, itemType: props.types.slide, locator: { slide_no: at + 1 },
                 ...(slide ? { itemId: slide.id } : {}) };
    }
    const section = sectionOfQuote(text, parts.value);
    return section
        ? { ...base, itemType: section.type, itemId: section.id,
            locator: section.locator ?? {} }
        : base;
}

useEventListener(document, "dragstart", (event: DragEvent) => {
    const s = surface.value;
    const root = stage.value;
    if (!s || !root || !props.view.quotable) return;
    if ((event.target as Element | null)?.closest?.("[draggable='true']")) return;
    const live = window.getSelection();
    if (!live || live.isCollapsed || live.rangeCount === 0) return;
    if (!root.contains(live.getRangeAt(0).commonAncestorContainer)) return;
    const picked = s.selection() ?? { text: live.toString(), at: s.position() };
    const text = cleanSelection(picked.text);
    if (!text) return;
    // Optional on purpose: `dragQuote` arrived in ui_sdk 2.2.
    props.view.dragQuote?.(event, citationFor(text, picked.at));
});

const downloadUrl = computed(() => host.contentUrl(props.view.file.id, {
    version: props.view.file.version, download: true,
}));
const kind = computed(() => format.value ?? "docx");
</script>

<template>
    <div class="flex h-full min-w-0 flex-col">
        <!-- Position / zoom / search / download, three groups that wrap as a
             unit on a narrow column — the PDF reader's toolbar, for the same
             reasons. -->
        <div
            class="flex shrink-0 flex-wrap items-center justify-center gap-x-3 gap-y-1
                   border-b border-border px-2 py-1.5"
        >
            <div class="flex shrink-0 items-center gap-0.5">
                <Button size="icon" :disabled="!surface || position <= 0"
                        :tooltip="t(`prev.${kind}`)" @click="step(-1)">
                    <ChevronUp class="size-4" />
                </Button>
                <span class="min-w-14 whitespace-nowrap text-center text-xs tabular-nums">
                    {{ surface ? here : "–" }}
                </span>
                <span v-if="surface && kind !== 'xlsx'"
                      class="whitespace-nowrap text-xs text-muted-foreground">
                    {{ t("of", { total }) }}
                </span>
                <Button size="icon" :disabled="!surface || position >= total - 1"
                        :tooltip="t(`next.${kind}`)" @click="step(1)">
                    <ChevronDown class="size-4" />
                </Button>
            </div>

            <div class="flex shrink-0 items-center gap-0.5">
                <Button size="icon" :disabled="!surface" :tooltip="t('zoomOut')"
                        @click="surface?.zoomOut()">
                    <ZoomOut class="size-4" />
                </Button>
                <Button size="icon" :disabled="!surface" :tooltip="t('zoomIn')"
                        @click="surface?.zoomIn()">
                    <ZoomIn class="size-4" />
                </Button>
                <Button size="icon" :disabled="!surface" :tooltip="t('fitWidth')"
                        @click="surface?.fit()">
                    <Maximize class="size-4" />
                </Button>
            </div>

            <div class="flex shrink-0 items-center gap-0.5">
                <Button size="icon" :variant="searchOpen ? 'outline' : 'ghost'"
                        :disabled="!surface" :tooltip="t('openSearch')"
                        @click="searchOpen ? closeSearch() : (searchOpen = true)">
                    <Search class="size-4" />
                </Button>
                <Tooltip :text="t('download')">
                    <a
                        class="inline-flex size-7 items-center justify-center rounded-md
                               text-muted-foreground hover:bg-accent hover:text-accent-foreground"
                        :href="downloadUrl"
                        :download="view.file.name"
                        :aria-label="t('download')"
                    >
                        <Download class="size-4" />
                    </a>
                </Tooltip>
            </div>
        </div>

        <div v-if="searchOpen"
             class="flex shrink-0 items-center gap-1 border-b border-border px-2 py-1">
            <Input
                ref="searchInput"
                v-model="query"
                class="flex-1"
                :placeholder="t('search.placeholder')"
                :aria-label="t('search.placeholder')"
                @keydown.enter.exact.prevent="search(1)"
                @keydown.shift.enter.prevent="search(-1)"
                @keydown.esc.prevent="closeSearch()"
            />
            <span class="whitespace-nowrap px-1 text-xs tabular-nums text-muted-foreground">
                {{ searched ? (matches ? t("search.count", { n: matches }) : t("search.none")) : "" }}
            </span>
            <Button size="icon" :disabled="!matches" :tooltip="t('search.prev')" @click="search(-1)">
                <ChevronUp class="size-4" />
            </Button>
            <Button size="icon" :tooltip="t('search.next')" @click="search(1)">
                <ChevronDown class="size-4" />
            </Button>
            <Button size="icon" :tooltip="t('search.close')" @click="closeSearch()">
                <X class="size-4" />
            </Button>
        </div>

        <!-- The engine mounts into `stage` and owns everything inside it: its
             scroll host, its canvases, its text layer. The stage is here in
             every state at full size, and the other two states are drawn over
             it, so the box the engine measures exists before it is asked to. -->
        <div class="group/scroll relative min-h-0 flex-1 bg-muted/40">
            <div ref="stage" class="mpa-office-stage absolute inset-0" />
            <!-- The engine's column scrolls without the operating system's
                 bar (engines.adoptScroller); this is the one drawn instead. -->
            <ScrollThumb
                v-if="surface?.scroller"
                :target="surface.scroller.box"
                :content="surface.scroller.content"
            />

            <p v-if="!format" class="absolute inset-0 flex items-center justify-center p-6
                                     text-center text-sm text-muted-foreground">
                {{ t("unsupported") }}
            </p>
            <p v-else-if="loading && !error"
               class="absolute inset-0 flex items-center justify-center gap-2
                      text-sm text-muted-foreground">
                <Loader2 class="size-4 animate-spin" />
                {{ converting ? t("converting") : t("loading") }}
            </p>
            <div v-else-if="error"
                 class="absolute inset-0 flex flex-col items-center justify-center gap-2
                        bg-background/80 p-6 text-center text-sm text-muted-foreground">
                <FileX class="size-6" />
                <p>{{ t(`errors.${error}`) }}</p>
                <Button v-if="error === 'stale'" variant="outline" size="sm"
                        @click="unpinned = true">
                    {{ t("errors.openCurrent") }}
                </Button>
                <Button v-else-if="retries(error)"
                        variant="outline" size="sm" @click="open()">
                    {{ t("errors.retry") }}
                </Button>
            </div>
        </div>
    </div>
</template>
