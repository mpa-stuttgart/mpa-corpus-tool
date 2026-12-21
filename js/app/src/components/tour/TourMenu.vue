<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { Check, CircleQuestionMark } from "@lucide/vue";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ScrollArea } from "@/components/ui/scroll-area";
import { COLUMN_META } from "@/components/workbench/columns";
import { TOURS, tourKey, type Tour } from "@/lib/tour/tours";
import { canCompare, useAuthStore } from "@/stores/auth";
import { useToursStore } from "@/stores/tours";
import { useWorkbenchStore } from "@/stores/workbench";

/**
 * The way back into a tour: one question mark, at the bottom of the rail.
 *
 * Decided on 2026-09-07 (docs/develop/guided-tours.md, section 5): a whole PAGE
 * carries its help at its head, the workbench carries it here. A workbench
 * column head already holds an icon, a subject, a state, its own controls and
 * always collapse and close — at 440 px minimum width, three of them abreast —
 * so a sixth mark there would be the tightest spot in the tool for the help, in
 * triplicate. The rail is immediately beside them and always visible.
 *
 * Which is why "Here" is not the second-best answer on the workbench but the
 * whole point of it: three open columns become three lines under one button,
 * each named by the column it belongs to, instead of three question marks over
 * three heads.
 */

const emit = defineEmits<{ openSettings: [] }>();

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const tours = useToursStore();
const workbench = useWorkbenchStore();

const open = ref(false);

/** Admin tours are offered to admins, the comparison's to whoever may
 *  compare. Everything else, to everyone.
 *  Stands ABOVE the route watch on purpose: that watch is `immediate`, so it
 *  runs during setup, and a `const` below it is still in its dead zone. */
const offered = computed(() => TOURS.filter((tour) =>
    (!tour.admin || auth.user?.isAdmin) && (!tour.comparer || canCompare(auth.user))));

/** Which surface is on screen, and NOT which address.
 *
 *  A tour is about a surface, so it is the surface that has to change before
 *  one is ended or another offered. The address is a different thing and moves
 *  for reasons that are not a navigation: this application writes what it is
 *  showing into the path and the query, so the pipeline editor puts the graph
 *  it opened into the path as soon as the list arrives, and the run view puts
 *  the run, the step and the result into theirs. Watched by `fullPath`, that
 *  reads as leaving the page — so the tour those two pages start was destroyed
 *  a second later by its own page finishing loading (reported 2026-09-08).
 *
 *  The route NAME is the surface. `?tour=` rides along because it is a request
 *  aimed at this watch and can arrive without any navigation at all. */
const surface = computed(
    () => [String(route.name ?? ""), String(route.query.tour ?? "")] as const,
);

/** The surface the last run of the watch was about, so it can tell a
 *  navigation from a request that arrived on the page it is already on. */
let atSurface = "";

// Leaving a surface ends its tour — and arriving at one starts its tour, if it
// has one nobody has seen. The rail is the one thing mounted on every route,
// which is why both live here.
//
// Without the first half, a navigation the overlay did not block (a session
// that expired, a link followed by keyboard) leaves the dim and the box
// standing over a page they have nothing to say about, and driver.js has no
// reason to take them down. Without the second, every page-scoped tour would
// need its own mount hook inside a view — including two views that belong to
// another package.
watch(
    surface,
    ([name, asked]) => {
        const moved = name !== atSurface;
        atSurface = name;
        if (moved) tours.stop();

        // `?tour=<id>` starts that tour whatever the memory says, so that a
        // link in an email can say "press this and the tool shows you itself".
        // The query is cleared straight away, the way the projects page treats
        // the request that opened it: it described a moment, not the page.
        // `start` ends whatever is running by itself, so a request that arrives
        // without a navigation needs no `stop` of its own.
        if (asked) {
            const { tour: _drop, ...rest } = route.query;
            void router.replace({ query: rest });
            const wanted = offered.value.find((tour) => tour.id === asked);
            if (wanted) void tours.start(wanted.id);
            return;
        }
        if (!moved) return;

        // `offered`, not TOURS: an admin tour must not introduce itself to
        // somebody who cannot see the controls it points at.
        const arrived = offered.value.find(
            (tour) => tour.scope.kind === "route"
                && tour.scope.routes.includes(name),
        );
        // A page with two tours (watching a run, steering it) offers the FIRST
        // one unprompted: the other is the one you go looking for.
        if (arrived) void tours.request(arrived.id);
    },
    { immediate: true },
);

/**
 * What this tour is about, when the answer is not obvious from its own title:
 * on the workbench, which column. "Holdings — Searching the holdings" reads as
 * a place and a task; the title alone reads as a list of unrelated tours.
 */
function place(tour: Tour): string | null {
    if (tour.scope.kind !== "column") return null;
    return t(COLUMN_META[tour.scope.column].titleKey);
}

/** The tours that fit what is on the screen right now, in the order the
 *  columns stand in. */
const here = computed(() =>
    offered.value.filter((tour) => {
        if (tour.scope.kind === "app") return true;
        if (tour.scope.kind === "column") {
            const state = workbench.columns[tour.scope.column];
            return state.open && !state.collapsed;
        }
        return tour.scope.routes.includes(String(route.name ?? ""));
    }),
);

/** Everything there is, in the three tiers of the catalogue. */
const tiers = computed(() =>
    ([1, 2, 3] as const)
        .map((tier) => ({ tier, tours: offered.value.filter((tour) => tour.tier === tier) }))
        .filter((group) => group.tours.length > 0),
);

function run(tour: Tour) {
    open.value = false;
    void tours.start(tour.id);
}
</script>

<template>
    <Popover v-model:open="open">
        <PopoverTrigger as-child>
            <!-- No tooltip, alone among the rail's buttons: every other one
                 goes somewhere and says where on hover, this one opens a
                 surface that names itself. A label that appears under the
                 pointer and is then covered by the thing it announced is one
                 label too many. The accessible name is on the button. -->
            <button
                type="button"
                data-tour="rail.help"
                :aria-label="t('tours.menu.title')"
                class="flex size-9 items-center justify-center rounded-md p-1.5 text-sm
                       outline-hidden ring-ring transition-colors focus-visible:ring-2
                       hover:bg-sidebar-accent hover:text-sidebar-accent-foreground
                       data-[state=open]:bg-sidebar-accent data-[state=open]:text-sidebar-accent-foreground"
            >
                <CircleQuestionMark class="size-[18px] shrink-0" />
            </button>
        </PopoverTrigger>

        <!-- Anchored to the rail, so it opens to the right and hangs from the
             bottom of the screen the way the button does.

             It takes no height of its own: seventeen tours is more than any
             screen has room for, so the LIST carries the cap (below) and the
             box is the head, that, and the foot. `overflow-hidden` only so
             that nothing put in here later can cross the rounded edge. -->
        <PopoverContent
            side="right"
            align="end"
            :collision-padding="8"
            class="w-80 overflow-hidden p-0"
        >
            <div class="border-b px-3 py-2">
                <p class="text-sm font-medium">{{ t("tours.menu.title") }}</p>
                <p class="text-xs text-muted-foreground">{{ t("tours.menu.hint") }}</p>
            </div>

            <!-- The cap is written HERE, on the scroller, and nowhere else.
                 A reka ScrollArea clips in its viewport, and the viewport is
                 `h-full` — so it needs a DEFINITE height on this box to be a
                 percentage of, which is why the same cap on the popover did
                 nothing: `auto` under a `max-height` is indefinite, `100%` falls
                 back to `auto`, and the list walks out of the bottom. The
                 viewport inherits this max-height (see ScrollArea.vue), and a
                 length is definite, so it clips and scrolls.

                 `5.5rem` is the head and the foot, which the list may not eat
                 into; the rest of the screen's offer is the list's, and never
                 more than 26 rem of it. -->
            <ScrollArea class="max-h-[min(26rem,calc(var(--reka-popover-content-available-height,26rem)-5.5rem))]">
                <div class="p-1">
                    <template v-if="here.length">
                        <p class="px-2 pt-1.5 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                            {{ t("tours.menu.here") }}
                        </p>
                        <button
                            v-for="tour in here"
                            :key="`here-${tour.id}`"
                            type="button"
                            class="flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left
                                   transition-colors hover:bg-accent hover:text-accent-foreground"
                            @click="run(tour)"
                        >
                            <span class="min-w-0 flex-1">
                                <span class="block truncate text-sm">
                                    <span v-if="place(tour)" class="text-muted-foreground">
                                        {{ place(tour) }} —
                                    </span>
                                    {{ t(tourKey(tour, 'title')) }}
                                </span>
                                <span class="block text-xs text-muted-foreground">
                                    {{ t(tourKey(tour, 'hint')) }}
                                </span>
                            </span>
                            <!-- A tick, not a grey-out: a tour that has been
                                 seen is exactly the one someone comes back
                                 for. It says "you have had this", not "this is
                                 spent". -->
                            <Check
                                v-if="tours.hasSeen(tour.id)"
                                class="mt-0.5 size-3.5 shrink-0 text-muted-foreground"
                                :aria-label="t('tours.menu.seen')"
                            />
                        </button>
                    </template>

                    <template v-for="group in tiers" :key="group.tier">
                        <p class="px-2 pt-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                            {{ t(`tours.menu.tier.${group.tier}`) }}
                        </p>
                        <button
                            v-for="tour in group.tours"
                            :key="`all-${tour.id}`"
                            type="button"
                            class="flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left
                                   transition-colors hover:bg-accent hover:text-accent-foreground"
                            @click="run(tour)"
                        >
                            <span class="min-w-0 flex-1">
                                <span class="block truncate text-sm">{{ t(tourKey(tour, 'title')) }}</span>
                                <span class="block text-xs text-muted-foreground">
                                    {{ t(tourKey(tour, 'hint')) }}
                                </span>
                            </span>
                            <Check
                                v-if="tours.hasSeen(tour.id)"
                                class="mt-0.5 size-3.5 shrink-0 text-muted-foreground"
                                :aria-label="t('tours.menu.seen')"
                            />
                        </button>
                    </template>
                </div>
            </ScrollArea>

            <div class="border-t px-3 py-2">
                <button
                    type="button"
                    class="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
                    @click="open = false; emit('openSettings')"
                >
                    {{ t("tours.menu.settings") }}
                </button>
            </div>
        </PopoverContent>
    </Popover>
</template>
