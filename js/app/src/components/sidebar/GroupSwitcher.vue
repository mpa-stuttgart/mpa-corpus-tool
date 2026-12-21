<script setup lang="ts">
import { computed, ref, useTemplateRef } from "vue";
import { unrefElement } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { Check } from "@lucide/vue";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ScrollArea } from "@/components/ui/scroll-area";
import { currentGroupOf, useAuthStore, type AuthContext } from "@/stores/auth";
import { enterGroup } from "@/lib/groupSwitch";

/**
 * The group the page reads in (2026-10-15), at the head of the rail.
 *
 * The main page never reads across groups: the holdings, a search, the agent
 * and the history are one group's. Most people are in one group, and for them
 * there is nothing to choose — the rail draws this only where there is a
 * second group to go to (`canSwitchGroup`). A switch moves the page into the
 * other group without loading it anew (`lib/groupSwitch`); the projects page,
 * the editor and the runs page stay what they are, anything else starts on
 * the home page, since an open chat belongs to the group it began in.
 */

const { t } = useI18n();
const route = useRoute();
const auth = useAuthStore();

const open = ref(false);
/** The tooltip's own wish; it shows only while the popover is closed, which
 *  names the group itself and would cover it. */
const tip = ref(false);
const current = computed(() => currentGroupOf(auth.user));
/** The button, handed to the popover as its reference: inside `<Tooltip>`
 *  the trigger registers itself as the TOOLTIP's anchor (the nearest popper
 *  context wins), and a popover without an anchor is placed off-screen. */
const trigger = useTemplateRef("trigger");
const anchor = computed(() => unrefElement(trigger) ?? undefined);

/** Two letters for the button: the first of the first two words, counting
 *  only letters and digits ("Werkstoffprüfung (Test)" is "WT"). */
const label = computed(() =>
    current.value ? t("rail.group.current", { name: current.value.name }) : t("rail.group.switch"));

const initials = computed(() => {
    const words = (current.value?.name ?? "").split(/\s+/)
        .map((w) => w.replace(/[^\p{L}\p{N}]/gu, "")).filter(Boolean);
    return words.slice(0, 2).map((w) => w.charAt(0).toUpperCase()).join("") || "?";
});

function roleLabel(group: AuthContext): string | null {
    // The global admin is the admin of every group; a mark on every row says
    // nothing.
    if (auth.user?.isAdmin) return null;
    return group.role === "member" ? null : t(`groups.roles.${group.role}`);
}

/** The pages that are the same page in every group; the editor and the
 *  runs page open on the new group's primary pipeline, not on an id. */
const STAYS = new Set(["projects", "admin-pipelines", "runs"]);

async function enter(group: AuthContext): Promise<void> {
    open.value = false;
    const name = typeof route.name === "string" && STAYS.has(route.name) ? route.name : "home";
    await enterGroup(group.id, { name });
}
</script>

<template>
    <Popover v-model:open="open">
        <!-- The button shows only initials, so it says the group's name like
             every rail button says its place — but only while the popover is
             closed: open, the popover names the group itself and would cover
             the label. The popover takes the button as its `reference`
             (`anchor`), since the trigger under the tooltip anchors the
             tooltip only. The open state is its own attribute: both triggers
             write `data-state` onto the one button. -->
        <Tooltip :open="tip && !open" @update:open="tip = $event">
            <TooltipTrigger as-child>
                <PopoverTrigger
                    ref="trigger"
                    data-group-switcher
                    :aria-label="label"
                    :data-open="open"
                    class="flex size-9 items-center justify-center rounded-md text-sm
                           outline-hidden ring-ring transition-colors focus-visible:ring-2
                           hover:bg-sidebar-accent hover:text-sidebar-accent-foreground
                           data-[open=true]:bg-sidebar-accent data-[open=true]:text-sidebar-accent-foreground"
                >
                    <!-- The size of the brand mark above it and in its blue: it
                         names where one is, not one more place to go, and the
                         neutral tile of the first draft read as a stray letter. -->
                    <span
                        class="flex size-7 shrink-0 items-center justify-center rounded-md bg-accent-blue/12
                               text-xs font-semibold tracking-tight text-accent-blue-ink ring-1 ring-inset ring-accent-blue/30"
                    >
                        {{ initials }}
                    </span>
                </PopoverTrigger>
            </TooltipTrigger>
            <TooltipContent side="right" align="center">
                {{ label }}
            </TooltipContent>
        </Tooltip>
        <PopoverContent :reference="anchor" side="right" align="start" :collision-padding="8" class="w-64 overflow-hidden p-0">
            <div class="border-b px-3 py-2">
                <p class="text-sm font-medium">{{ t("rail.group.switch") }}</p>
                <p class="text-xs text-muted-foreground">{{ t("rail.group.hint") }}</p>
            </div>
            <ScrollArea class="max-h-[min(22rem,calc(var(--reka-popover-content-available-height,22rem)-4rem))]">
                <ul class="p-1">
                    <li v-for="g in auth.user?.contexts ?? []" :key="g.id">
                        <button
                            type="button"
                            class="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm
                                   transition-colors hover:bg-accent hover:text-accent-foreground"
                            :data-group-context="g.id"
                            @click="enter(g)"
                        >
                            <span class="min-w-0 flex-1 truncate">{{ g.name }}</span>
                            <span v-if="roleLabel(g)" class="shrink-0 text-xs text-muted-foreground">
                                {{ roleLabel(g) }}
                            </span>
                            <Check
                                class="size-3.5 shrink-0"
                                :class="g.id === auth.user?.group ? '' : 'invisible'"
                                aria-hidden="true"
                            />
                        </button>
                    </li>
                </ul>
            </ScrollArea>
        </PopoverContent>
    </Popover>
</template>
