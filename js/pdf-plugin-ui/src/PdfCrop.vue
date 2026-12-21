<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { EmbedItem } from "@mpa/plugin-sdk";
import { cropPictures, cropRatio } from "./items";

/**
 * One crop of a report page, shown enlarged in an answer in the chat.
 *
 * A crop is a picture, so what this draws is a picture — the host's `<img>` was
 * not wrong about that, and it is why this component is short. What it was
 * wrong about is who decides HOW: a crop is drawn on demand from a rectangle
 * and a DPI, and both of those come out of a locator whose shape belongs to
 * this plugin. See `items.ts` for the arithmetic and why it lives there.
 *
 * Two pictures, not one. The sharp one is a different address and therefore a
 * fresh rasterisation, so waiting for it meant an empty frame over a picture
 * the reader had just been looking at. The one from the answer is already in
 * the cache: it goes up immediately and is replaced when the sharp one has
 * decoded, which is a picture that gets sharper rather than a gallery that
 * hangs.
 */
const props = defineProps<{ item: EmbedItem }>();

const pictures = computed(() => cropPictures(props.item.mediaUrl, props.item.locator));
const ratio = computed(() => cropRatio(props.item.locator));

const shown = ref("");
watch(pictures, ({ first, sharp }) => {
    shown.value = first || sharp;
    if (!first || !sharp) return;
    // Swapped on `load`, not on `src`: assigning the sharp address straight to
    // the visible element blanks it until the bytes are in. Guarded against a
    // late arrival for a crop the reader has already paged away from.
    const sharper = new Image();
    sharper.onload = () => {
        if (pictures.value.sharp === sharp) shown.value = sharp;
    };
    sharper.src = sharp;
}, { immediate: true });
</script>

<template>
    <img
        v-if="shown"
        :src="shown"
        :alt="item.caption || ''"
        :style="ratio ? { aspectRatio: ratio } : undefined"
        class="max-h-full max-w-full rounded-md bg-white object-contain shadow-2xl"
    />
</template>
