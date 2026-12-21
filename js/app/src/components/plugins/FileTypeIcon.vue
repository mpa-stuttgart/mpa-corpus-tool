<script setup lang="ts">
import { computed } from "vue";
import { File, FileText } from "@lucide/vue";
import { usePluginsStore } from "@/stores/plugins";

/**
 * The icon for a file, from whichever plugin claims its type — falling back to
 * the host's own generic ones.
 *
 * The markup is inlined rather than served as an image, and that is the whole
 * point: an inline SVG takes `currentColor`, so a plugin's icon follows the
 * host's theme instead of being a coloured rectangle that goes wrong in dark
 * mode. Inlining means `v-html`, which is why the string is sanitised where the
 * manifest is believed and not here — see `mpa_corpus.svg`. Nothing on this
 * path may put a plugin's markup in the page without having gone through it.
 */
const props = defineProps<{
    contentType?: string | null;
    name?: string | null;
    class?: string;
}>();

const plugins = usePluginsStore();
const icon = computed(() => plugins.iconFor(props.contentType, props.name));
/** Until the registry has loaded — and forever, without plugins — this is what
 *  the tree has always shown. */
const fallback = computed(() =>
    props.contentType === "application/pdf" ? FileText : File);
</script>

<template>
    <span
        v-if="icon"
        :class="props.class"
        class="inline-flex items-center justify-center [&>svg]:h-full [&>svg]:w-full"
        v-html="icon"
    />
    <component :is="fallback" v-else :class="props.class" />
</template>
