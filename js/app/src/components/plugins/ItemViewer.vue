<script setup lang="ts">
import { computed, onErrorCaptured, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { ItemAddress } from "@/lib/citations";
import type { ViewerSurface } from "@/plugins/viewerContext";
import { makeViewerContext } from "@/plugins/viewerContext";
import { usePluginsStore } from "@/stores/plugins";
import { ScrollThumb } from "@/components/ui/scroll-area";
import { useViewerScroll } from "./useViewerScroll";

/**
 * One cited item, shown by whoever owns its kind.
 *
 * The sibling of {@link PluginViewer}: that one is handed a FILE from the tree
 * and asks which plugin opens files of its media type, this one is handed an
 * ADDRESS from a citation and asks which plugin owns that content type. Both
 * end at the same contributed component, which is why a plugin writes one
 * viewer and gets both.
 *
 * Where they differ is what is KNOWN. A file from the tree comes with its name
 * and its media type; a citation comes with an id and a locator, and the rest
 * is the surface's to supply — which is what `file` is for here. A viewer is
 * always opened ON a file, and the cited item reaches it as the `focus` it
 * would have got anyway had the same file been opened from the tree and then
 * navigated. There is no second way in.
 *
 * The empty state matters as much as the render. A citation into a type no
 * installed plugin claims is a fact about the deployment — the plugin was
 * removed, or the corpus was analysed elsewhere — and saying so is the honest
 * answer. Silently showing nothing would read as a broken link.
 */
const props = defineProps<{
    item: ItemAddress;
    /** The file the citation is into, as far as the surface knows it. */
    file: { id: number; name: string; mediaType: string; version?: number };
    surface: ViewerSurface;
}>();

const { t, locale } = useI18n();
const plugins = usePluginsStore();
const crashed = ref<string>();
const { box: scroller, content } = useViewerScroll();

const claim = computed(() => plugins.viewerFor(props.item.item_type));

const view = computed(() => makeViewerContext(
    { id: props.file.id, name: props.file.name,
      mediaType: props.file.mediaType, version: props.file.version },
    props.surface));

// A different item is a fresh attempt: the last crash was about the last one.
watch(() => [props.item.item_type, props.item.item_id], () => (crashed.value = undefined));

onErrorCaptured((err) => {
    crashed.value = err instanceof Error ? err.message : String(err);
    return false;      // stop here; the application above stays up
});
</script>

<template>
    <div class="flex min-h-0 flex-1 flex-col">
        <p v-if="crashed" class="p-4 text-sm text-destructive">
            {{ t("plugins.viewer.crashed", { plugin: claim?.plugin ?? "", error: crashed }) }}
        </p>
        <p v-else-if="!claim" class="p-4 text-sm text-muted-foreground">
            {{ t("plugins.viewer.noViewer", { type: item.item_type ?? "" }) }}
        </p>
        <template v-else>
            <!-- WHERE the citation points, and nothing else. The viewer's own
                 name stood right of it and was a fact about the installation
                 rather than about the passage being read. -->
            <div class="border-b px-3 py-1.5 text-xs text-muted-foreground">
                <span class="truncate">{{ plugins.labelFor(item, locale) ?? item.item_type }}</span>
            </div>
            <!-- A viewer that flows (the pictures of a file) scrolls in this
                 box; a reader scrolls itself and fills it. Either way no
                 operating-system bar: the app's thumb is drawn over it. -->
            <div class="group/scroll relative flex min-h-0 flex-1 flex-col">
                <div ref="scroller" class="scrollbar-none min-h-0 flex-1 overflow-auto">
                    <component :is="claim.component" :view="view" />
                </div>
                <ScrollThumb :target="scroller" :content="content" />
            </div>
        </template>
    </div>
</template>
