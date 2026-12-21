<script setup lang="ts">
import PluginViewer from "./PluginViewer.vue";
import { quietSurface } from "@/plugins/viewerContext";
import { type FileNode } from "@/stores/projects";

/**
 * How a file of a project's tree is shown — in ONE place, because there are
 * two surfaces showing the same trees.
 *
 * There is nothing to decide any more, and that is the point of the file. It
 * used to branch: reports went to the built-in pdf.js reader, everything else
 * to whichever plugin claimed its media type. The two surfaces disagreed about
 * that branch once (the rail asked the type, the projects page did not), so the
 * same PDF opened in the real reader on one screen and in the plugin's viewer
 * on the other, where it showed nothing at all. The reader then moved into the
 * PDF plugin, which left the branch with one side, and the host has since
 * stopped being able to draw a file at all — there is no built-in viewer, and
 * no way for the contract to name one.
 *
 * What remains is worth keeping as a component rather than inlining: whoever
 * adds the next surface that shows a tree gets the same answer without having
 * to know that there is a question.
 */
defineProps<{
    file: FileNode | null;
}>();

/** This surface hears nothing and offers nothing: no header naming the open
 *  passage, no chat to quote into, and no claim on the keyboard. Saying so is
 *  what keeps a viewer from offering a "quote this" that goes nowhere. */
const surface = quietSurface();
</script>

<template>
    <PluginViewer :file="file" :surface="surface" />
</template>
