<script setup lang="ts">
import { computed, onErrorCaptured, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { ViewerSurface } from "@/plugins/viewerContext";
import { makeViewerContext, viewerFile } from "@/plugins/viewerContext";
import { usePluginsStore } from "@/stores/plugins";
import { ScrollThumb } from "@/components/ui/scroll-area";
import { useViewerScroll } from "./useViewerScroll";
import type { FileNode } from "@/stores/projects";

/**
 * The slot a plugin's viewer renders in.
 *
 * A file is selected, the host asks which plugin claims its content type, and
 * that plugin's component renders it. Nothing here knows what any of those
 * types are.
 *
 * What the component is handed is ONE prop, `view` — the file, where the host
 * would like the viewer to be, what to paint there, whether this mount owns the
 * keyboard, and whether there is anywhere to quote into. That last group is the
 * `surface`, and it is a prop rather than something looked up here, because the
 * same component is mounted on surfaces that answer differently: the workbench
 * column has a chat and a header, the admin preview has neither.
 *
 * Two honest empty states, and they say different things. No viewer at all
 * means the deployment has no plugin for this kind of file — a fact about the
 * installation, not a failure. A viewer that THREW while rendering is a broken
 * plugin, and is named as such: without `onErrorCaptured` a plugin component
 * that throws unmounts the whole view above it, and the page a person would use
 * to find out what is wrong disappears with it.
 *
 * Nothing above the viewer. There was a bar here that named the file and, right
 * of it, the VIEWER — "PDF-Leser". Every surface that mounts this already heads
 * itself with the file (the column header names the open document, the projects
 * page heads its panel with name and path), so the left half was the same
 * string twice; and the right half was a whole row spent saying which plugin
 * happens to draw the sheet below it, which is a fact about the installation
 * and not about the report somebody is reading. Where the file had no citation
 * to name a place with, the bar was that row and nothing else.
 */
const props = defineProps<{
    file: FileNode | null;
    /** What this mount can do for the viewer. */
    surface: ViewerSurface;
}>();

const { t } = useI18n();
const plugins = usePluginsStore();
const crashed = ref<string>();
const { box: scroller, content } = useViewerScroll();

const claim = computed(() =>
    props.file && !props.file.is_folder
        ? plugins.viewerFor(props.file.content_type)
        : undefined);

/** Rebuilt when the FILE changes and not on every render: the viewer holds on
 *  to this object, and handing it a new one per frame would be handing it a new
 *  `focus` ref sixty times a second. */
const view = computed(() =>
    props.file ? makeViewerContext(viewerFile(props.file), props.surface) : null);

// A different file is a fresh attempt: the previous crash was about the
// previous file, and keeping it would hide a viewer that works.
watch(() => props.file?.id, () => (crashed.value = undefined));

onErrorCaptured((err) => {
    crashed.value = err instanceof Error ? err.message : String(err);
    return false;      // stop here; the application above stays up
});
</script>

<template>
    <div class="flex min-h-0 flex-1 flex-col">
        <p v-if="!file || file.is_folder" class="p-4 text-sm text-muted-foreground">
            {{ t("plugins.viewer.nothingSelected") }}
        </p>
        <p v-else-if="crashed" class="p-4 text-sm text-destructive">
            {{ t("plugins.viewer.crashed", { plugin: claim?.plugin ?? "", error: crashed }) }}
        </p>
        <p v-else-if="!claim" class="p-4 text-sm text-muted-foreground">
            {{ t("plugins.viewer.noViewer", { type: file.content_type }) }}
        </p>
        <template v-else>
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
