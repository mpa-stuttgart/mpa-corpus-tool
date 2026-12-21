<script setup lang="ts">
import { RouterView, useRoute } from "vue-router";
import SidebarRail from "@/components/sidebar/SidebarRail.vue";
import NoGroupNotice from "@/components/shell/NoGroupNotice.vue";
import { inNoGroup } from "@/lib/noGroup";
import SettingsDialog from "@/components/settings/SettingsDialog.vue";
import { useAuthStore } from "@/stores/auth";
import { useUiStore } from "@/stores/ui";

/**
 * App shell: the persistent sidebar rail on the left, the routed region on the
 * right ({@link WorkbenchColumns} for `/` and `/chat/:id`, the comparison tool
 * for `/compare`). The settings dialog is a modal opened from the rail.
 */
const ui = useUiStore();

/**
 * The routed region is keyed on WHO is asking.
 *
 * Half of what a page shows is signed-in-only — the bytes of a report, an
 * item's picture, the agent, the chat history, a run — and none of the inputs
 * a page watches change when somebody signs in: the same file id, the same
 * content URL, the same route. So every surface that had been refused went on
 * showing the refusal to a signed-in reader, and the one they actually noticed
 * was the viewer, sitting on "Anmeldung erforderlich" over the report they had
 * just signed in to read.
 *
 * Keying the region is the whole fix, and it is here rather than per surface
 * because there is then no list of surfaces to keep: an identity change
 * re-mounts whatever page is open and it asks its own questions again. Stores
 * survive it on purpose — the layout of the columns, the open conversation, the
 * query somebody typed are what the person was DOING, not answers given to an
 * asker who has since changed.
 *
 * The rail is deliberately outside it: the sign-in dialog lives there, and a
 * dialog that unmounts itself the moment its request succeeds is one that
 * finishes half its work. Its own surfaces load when they open, so they ask
 * under the current asker anyway.
 */
const auth = useAuthStore();
const route = useRoute();
</script>

<template>
    <!-- The shell paints the desk, and everything lies on it: the rail is the
         desk itself, and the routed region is a frame of desk with the route's
         sheets inside it. The frame lives HERE and not in each route — every
         page then starts at the same inset, and a route that forgets it cannot
         quietly go full-bleed and stop looking like the rest. No inset on the
         LEFT: the rail's own padding is already the groove there, and a second
         one behind a rail that is itself desk reads as margin, not as a gap. -->
    <div class="flex h-screen w-screen overflow-hidden bg-desk text-foreground">
        <SidebarRail @open-settings="ui.openSettings()" />

        <main class="relative min-w-0 flex-1 p-1.5 pl-0">
            <!-- In no group, a page that reads in one says so instead
                 (lib/noGroup, 2026-11-06). -->
            <NoGroupNotice v-if="inNoGroup(auth.user, route.meta)" />
            <RouterView v-else :key="`${auth.session}:${auth.place}`" />
        </main>

        <SettingsDialog v-model:open="ui.settingsOpen" />
    </div>
</template>
