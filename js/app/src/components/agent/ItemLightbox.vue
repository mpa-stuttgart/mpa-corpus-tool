<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { onKeyStroke } from "@vueuse/core";
import { ChevronLeft, ChevronRight, FileText, X } from "@lucide/vue";
import { Button, TooltipButton } from "@/components/ui/button";
import { usePluginsStore } from "@/stores/plugins";

/**
 * One item of an answer, enlarged, with the rest of that answer's items behind
 * the arrow keys — and the only way from an answer to the report it came from.
 *
 * WHAT is in the middle is not this component's business any more. It drew an
 * `<img>`, which was right for exactly as long as the only embeddable thing on
 * the platform was a crop of a PDF page: a crop is a picture, so a picture
 * element showed it. A plugin that contributes a table, a measurement series
 * or a waveform would have been drawn with the one element that cannot show
 * it — and silently, because a type declaring `visual` says the host can
 * OBTAIN a picture of it, not that a picture is the thing.
 *
 * So whoever owns the type draws it (`plugins.embedFor`), and the frame stays
 * here: the backdrop, the counter, the caption, the way back to the source,
 * and the keys. A type nobody claims falls back to the picture, which is still
 * the honest answer for a crop.
 *
 * It was `FigureLightbox` and named after one type, like every other surface
 * that has since been renamed for the same reason.
 */
export interface LightboxItem {
    /** Citation number of the source this item is (drives "open the report"). */
    no: number;
    /** Where the host would fetch a picture of it — empty for an item there is
     *  none of, which is a case only a contributed embed can fill. */
    src: string;
    caption: string;
    /** The address, for whoever owns the type. Absent on an answer stored
     *  before citations carried one, and then the picture is all there is. */
    itemType?: string;
    itemId?: number;
    fileId?: number;
    fileVersion?: number;
    locator?: Record<string, unknown>;
}

const open = defineModel<boolean>("open", { default: false });
const props = withDefaults(defineProps<{ items: LightboxItem[]; start?: number }>(), { start: 0 });
const emit = defineEmits<{ openSource: [no: number] }>();

const { t } = useI18n();
const plugins = usePluginsStore();

const current = ref(0);
// Snap to the clicked item each time the gallery opens.
watch(open, (isOpen) => {
    if (isOpen) {
        const last = Math.max(0, props.items.length - 1);
        current.value = Math.min(Math.max(0, props.start), last);
    }
});

const item = computed(() => props.items[current.value] ?? null);
const hasMany = computed(() => props.items.length > 1);

/** The plugin's component for this item's type, when there is one and the item
 *  carries enough of an address to hand over. Without both, the picture. */
const embed = computed(() => {
    const it = item.value;
    if (!it?.itemType || it.itemId == null || it.fileId == null) return undefined;
    return plugins.embedFor(it.itemType)?.component;
});

/** What an embed is handed: the address, what the corpus says about it, and
 *  the host's own address for a picture of it — which the plugin may add its
 *  own query to (`&dpi=220`) rather than composing a route it does not own. */
const embedItem = computed(() => {
    const it = item.value;
    if (!it) return undefined;
    return {
        fileId: it.fileId as number,
        fileVersion: it.fileVersion,
        type: it.itemType as string,
        id: it.itemId as number,
        locator: it.locator,
        caption: it.caption || undefined,
        mediaUrl: it.src || undefined,
    };
});

function prev() {
    if (props.items.length) current.value = (current.value - 1 + props.items.length) % props.items.length;
}
function next() {
    if (props.items.length) current.value = (current.value + 1) % props.items.length;
}
function close() {
    open.value = false;
}
function openSource() {
    if (item.value) emit("openSource", item.value.no);
    close();
}

onKeyStroke("Escape", () => open.value && close());
onKeyStroke("ArrowLeft", () => open.value && hasMany.value && prev());
onKeyStroke("ArrowRight", () => open.value && hasMany.value && next());
</script>

<template>
    <Teleport to="body">
        <!-- Two roles, because this surface is two things at once. The veil only
             ever fades: it is pinned to the viewport, and scaling it would pull
             its edges off the screen. The item inside rises as it arrives, which
             is what makes the fullscreen view read as opening over the answer
             rather than replacing it. `appear` is what runs the inner one — the
             child has no `v-if` of its own, it arrives with the veil.

             This is the ROLE, not a per-surface animation: `motion-veil` carries
             both directions (motion.css defines the enter- and leave-active
             classes for Vue's <Transition>), so it is also the farewell this
             surface needs — the one fullscreen thing here that is not a reka
             dialog and therefore has no data-state to animate on. -->
        <Transition
            name="motion-veil"
        >
            <div
                v-if="open && item"
                class="fixed inset-0 z-50 flex flex-col bg-black/80 backdrop-blur-sm"
                @click.self="close"
            >
                <!-- Top bar: item counter + close -->
                <div class="flex shrink-0 items-center justify-between gap-2 p-3" @click.self="close">
                    <span
                        v-if="hasMany"
                        class="rounded bg-black/40 px-2 py-1 text-xs tabular-nums text-white/90"
                    >
                        {{ t("agent.figure.counter", { index: current + 1, total: items.length }) }}
                    </span>
                    <span v-else />
                    <TooltipButton
                        variant="ghost"
                        size="icon-sm"
                        class="text-white hover:bg-white/15 hover:text-white"
                        :tooltip="t('actions.close')"
                        side="bottom"
                        @click="close"
                    >
                        <X class="size-5" />
                    </TooltipButton>
                </div>

                <!-- The item itself, with prev/next. Drawn by whoever owns its
                     type; a type nobody claims is drawn as a picture.
                     `appear` is what runs this one: the child has no `v-if` of
                     its own, it arrives with the veil around it. -->
                <Transition name="motion-panel" appear>
                    <div class="relative flex min-h-0 flex-1 items-center justify-center px-4" @click.self="close">
                        <button
                            v-if="hasMany"
                            type="button"
                            class="absolute left-3 z-10 rounded-full bg-black/40 p-2 text-white transition-colors hover:bg-black/60"
                            :aria-label="t('agent.figure.prev')"
                            @click.stop="prev"
                        >
                            <ChevronLeft class="size-6" />
                        </button>
                        <component
                            :is="embed"
                            v-if="embed && embedItem"
                            :key="`${embedItem.type}:${embedItem.id}`"
                            :item="embedItem"
                            class="max-h-full max-w-full"
                        />
                        <img
                            v-else-if="item.src"
                            :src="item.src"
                            :alt="item.caption"
                            class="max-h-full max-w-full rounded-md bg-white object-contain shadow-2xl"
                        />
                        <!-- Neither a plugin nor a picture. Rare and worth saying
                             out loud: the alternative is an empty black rectangle
                             that reads as a broken answer. -->
                        <p v-else class="max-w-md text-center text-sm text-white/70">
                            {{ t("agent.figure.nothingToShow") }}
                        </p>
                        <button
                            v-if="hasMany"
                            type="button"
                            class="absolute right-3 z-10 rounded-full bg-black/40 p-2 text-white transition-colors hover:bg-black/60"
                            :aria-label="t('agent.figure.next')"
                            @click.stop="next"
                        >
                            <ChevronRight class="size-6" />
                        </button>
                    </div>
                </Transition>

                <!-- Bottom bar: caption + the only path to the source page -->
                <div class="flex shrink-0 flex-col items-center gap-3 p-4" @click.self="close">
                    <p v-if="item.caption" class="max-w-2xl text-center text-sm text-white/90">
                        {{ item.caption }}
                    </p>
                    <Button variant="secondary" size="sm" @click="openSource">
                        <FileText class="size-4" />
                        {{ t("agent.figure.openSource") }}
                    </Button>
                </div>
            </div>
        </Transition>
    </Teleport>
</template>
