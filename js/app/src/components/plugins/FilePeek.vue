<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ExternalLink } from "@lucide/vue";
import type { PluginFocus } from "@mpa/plugin-sdk";
import type { ItemAddress } from "@/lib/citations";
import PluginViewer from "@/components/plugins/PluginViewer.vue";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { TooltipButton } from "@/components/ui/button";
import { docAsFile, loadDocInfo } from "@/lib/reportFile";
import { apiUrl } from "@/lib/apiBase";
import { quietSurface } from "@/plugins/viewerContext";
import { usePluginsStore } from "@/stores/plugins";
import type { FileNode } from "@/stores/projects";

/**
 * The evidence, without leaving the page: a citation click opens the report at
 * its page as an overlay instead of navigating to the workbench — built for
 * surfaces that must stay visible underneath (the comparison, the catalog
 * review).
 *
 * Drawn by whichever plugin claims the file, the same as everywhere else.
 * There is no second reader in this application any more, and that is the
 * point of the overlay too: what a person sees here is exactly what they would
 * see in the workbench, matched terms and all.
 *
 * The surface is a QUIET one. It says where to go — an overlay opened from a
 * citation is opened AT a passage, which is its whole reason for existing — and
 * it takes nothing back: there is no chat behind it to quote into, and the list
 * underneath owns the keyboard.
 */
const props = defineProps<{
    file: string | null;
    /** WHERE in it — the item and the locator its type declared. It was a page
     *  number, which this component turned into an `mpa/page` item with a made
     *  up id so the reader had something to navigate by: a surface of the host
     *  building an address in a shape only one plugin's parts have. */
    item?: ItemAddress | null;
    highlight?: string[];
}>();
const emit = defineEmits<{ close: [] }>();

const { t, locale } = useI18n();
const plugins = usePluginsStore();

const open = computed({
    get: () => !!props.file,
    set: (v: boolean) => {
        if (!v) emit("close");
    },
});

/** The report as a file. A citation READS as a filename and POINTS AT an
 *  address, so the id comes off `item` where there is one and the name is the
 *  fallback — `/api/doc` answers to either (see lib/reportFile). */
const node = ref<FileNode | null>(null);
watch(() => [props.file, props.item?.file_id] as const, async ([file, id]) => {
    node.value = null;
    if (!file) return;
    // A lookup that cannot reach the backend leaves the peek empty, like a
    // file the index does not know: a preview is not the place to explain.
    const info = await loadDocInfo(file, id).catch(() => null);
    // Still the report somebody asked for: an overlay can be closed and
    // reopened on another one while this is in flight.
    if (info && props.file === file) node.value = docAsFile(info) as unknown as FileNode;
}, { immediate: true });

/** Where to go and what to paint there — the address as it came, handed on
 *  unread. A citation with no address opens the file at its start, which is the
 *  true answer for a find that IS the file. */
const focus = computed<PluginFocus | undefined>(() => {
    const file = node.value;
    if (!file) return undefined;
    const at = props.item;
    return {
        item: at?.item_type && at.item_id != null
            ? { fileId: at.file_id ?? file.id, fileVersion: at.file_version,
                type: at.item_type, id: at.item_id, locator: at.locator }
            : undefined,
        terms: props.highlight ?? [],
    };
});

/** Where it sits, in the words of whoever owns the type. */
const place = computed(() =>
    (props.item ? plugins.labelFor(props.item, locale.value) : undefined) ?? "");
const surface = quietSurface(focus);

/** The bytes themselves, in a browser tab. No fragment: where in a file a
 *  fragment points is a property of the format, and this is the door out of the
 *  application to whatever the operating system opens the file with. */
const newTabHref = computed(() =>
    node.value ? apiUrl(`/api/content/${node.value.id}`) : "#");
</script>

<template>
    <Dialog v-model:open="open">
        <DialogContent
            class="flex h-[88vh] w-[min(96vw,64rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-none"
            :show-close-button="true"
        >
            <div class="flex items-center gap-2 border-b px-4 py-2 pr-12">
                <DialogTitle class="min-w-0 truncate text-sm font-medium">
                    {{ file }}
                </DialogTitle>
                <DialogDescription v-if="place" class="text-xs text-muted-foreground">
                    {{ place }}
                </DialogDescription>
                <span class="flex-1" />
                <TooltipButton
                    as="a"
                    :href="newTabHref"
                    target="_blank"
                    rel="noopener"
                    variant="ghost"
                    size="icon-sm"
                    :tooltip="t('report.peek.openExternal')"
                >
                    <ExternalLink class="size-4" />
                </TooltipButton>
            </div>
            <PluginViewer
                :file="node"
                :surface="surface"
                class="min-h-0 flex-1"
            />
        </DialogContent>
    </Dialog>
</template>
