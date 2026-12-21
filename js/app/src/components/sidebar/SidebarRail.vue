<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { FolderTree, Megaphone, MessagesSquare, Moon, Network, Settings, SplitSquareHorizontal, Sun, UserRound, UsersRound, Workflow } from "@lucide/vue";
import { AgentMark } from "@/components/agentIcon";
import SidebarRailButton from "./SidebarRailButton.vue";
import GroupSwitcher from "./GroupSwitcher.vue";
import AuthDialog from "@/components/auth/AuthDialog.vue";
import AccountDialog from "@/components/auth/AccountDialog.vue";
import ChatHistoryDialog from "@/components/agent/ChatHistoryDialog.vue";
import TourMenu from "@/components/tour/TourMenu.vue";
import FeedbackDialog from "@/components/feedback/FeedbackDialog.vue";
import { useSettingsStore } from "@/stores/settings";
import { administersCurrentGroup, canCompare, canSwitchGroup, useAuthStore } from "@/stores/auth";
import { useRunsStatusStore } from "@mpa/corpus-pipeline-editor";
import { useWorkbenchStore } from "@/stores/workbench";
import { useAgent } from "@/composables/useAgent";

const emit = defineEmits<{ openSettings: [] }>();

const { t, n } = useI18n();
const route = useRoute();
const router = useRouter();
const settings = useSettingsStore();
const auth = useAuthStore();
const runsStatus = useRunsStatusStore();
const workbench = useWorkbenchStore();
const agent = useAgent();

// The rail is the one app-wide mount, so it owns the runs-status poll: every
// 15 s, is a run open. Only for whoever runs the group's pipelines, like the
// pipeline pages and the routes behind them — anybody else would poll a
// refusal every fifteen seconds.
watch(
    () => administersCurrentGroup(auth.user),
    (admin) => (admin ? runsStatus.start() : runsStatus.stop()),
    { immediate: true },
);
onUnmounted(() => runsStatus.stop());

/** The pipeline button explains its dot: moving work, braked, waiting for a
 *  person, or merely waiting. The review queue is named FIRST when there is one
 *  and the machine is not moving — it is the only one of the four a person can
 *  act on. */
const runsTooltip = computed(() => {
    const state =
        runsStatus.computing ? t("runs.working")
        : runsStatus.held ? t("runs.halted")
        : runsStatus.reviewsPending
            ? t("runs.reviewWaiting", { n: n(runsStatus.reviewsPending) })
        : runsStatus.open ? t("runs.waiting")
        : null;
    // The button is the pipeline page first and a status light second, so it
    // says what it opens even when there is nothing to report.
    return state ? `${t("pipeline.title")} — ${state}` : t("pipeline.title");
});

/** Whether the workbench (columns) route is showing — the agent lives there. */
const onWorkbench = computed(
    () => route.name === "home" || route.name === "agent" || route.name === "chat",
);

/** Whether any page of the comparison tool is showing — the direct comparison
 *  (`compare`, `compare-run`) and the question catalogues (`compare-catalogs`,
 *  `compare-catalog-plan`, `compare-catalog-run`) are one tool behind one
 *  button, so its lamp answers for all of them. Matched on the shared prefix,
 *  which is what the routes already agree on. */
const onComparison = computed(() => String(route.name ?? "").startsWith("compare"));

/**
 * Three sections, for three kinds of people (2026-10-15): what everybody
 * uses (research, history, the group they read in), what the admin of that
 * group uses (its projects and members), and what the global admin uses (the
 * machine, the accounts and groups, the comparison lab). A section is drawn
 * only for whoever it is for, with a divider before it.
 */
/** The group's section — its projects and members, its pipelines and runs:
 *  its admins, and the global admin. Everybody else reads the corpus where
 *  they research it. */
const showGroupSection = computed(() => administersCurrentGroup(auth.user));
const showAdminSection = computed(() => !!auth.user?.isAdmin);
/** The direct comparison is a group's (2026-12-14): its admins always, its
 *  members once the admins opened it — so it stands in the section everyone
 *  sees, drawn for whoever may use it. */
const showComparison = computed(() => canCompare(auth.user));
/** The editor or the runs page — in the group's scope or the default
 *  pipeline's (`?scope=default`, the admin section's entry). */
const onPipelines = computed(() =>
    route.name === "admin-pipelines" || route.name === "runs");
const onDefaultPipeline = computed(() =>
    onPipelines.value && route.query.scope === "default");

/** Open the conversation column. On the workbench its URL stays synchronized;
 *  from elsewhere, navigate there directly while preserving a loaded chat.
 *
 *  This is navigation, not a hand-over: nothing travels from the rail into the
 *  conversation, and the click gets one calm column arrival of its own. */
function openAgent() {
    workbench.openColumn("agent");
    if (!onWorkbench.value) {
        void router.push(
            agent.chatId.value
                ? { name: "chat", params: { id: agent.chatId.value } }
                : { name: "agent" },
        );
    }
}

const themeIcon = computed(() => (settings.isDark ? Sun : Moon));

const authDialogOpen = ref(false);
const accountDialogOpen = ref(false);
const historyDialogOpen = ref(false);
const feedbackDialogOpen = ref(false);

/** The global admin's page with a tab each: the accounts, the groups, the
 *  feedback and what the installation sets (`PeopleTabs`). */
const ADMIN_PAGES = new Set(["admin-users", "admin-groups", "admin-feedback", "admin-installation"]);

// One button, two destinations: the account menu when signed in, the sign-in
// dialog otherwise. The rail exists only for somebody signed in since
// 2026-10-14 (lib/sessionGate), so the second is a fallback.
function onUserClick() {
    if (auth.isAuthenticated) accountDialogOpen.value = true;
    else authDialogOpen.value = true;
}

const userTooltip = computed(() =>
    auth.isAuthenticated ? (auth.user?.username ?? t("auth.account.title")) : t("auth.signIn"),
);

// A signed-in user shows the first letter of their name; otherwise a neutral icon.
const initial = computed(() => auth.user?.username?.charAt(0).toUpperCase() ?? "");
</script>

<template>
    <!-- App chrome, not a column — and that is exactly why it is the DESK
         (--sidebar resolves to it): a collapsed column beside it is a sheet,
         with its own edge and a groove of desk around it, so the two cannot
         read as one strip. It wore a surface of its own and a --seam down its
         right edge until 2026-09-01, which put the chrome one step ABOVE the
         page it frames.

         Once it IS the desk, its width is margin — so it carries as little of
         it as it can: 36 px buttons, down from 40. The 6 px around them is the
         SAME inset every sheet on the desk gets, and that is the point: the
         shell adds none of its own in front of the rail (Workbench: `pl-0`),
         so the rail's own padding is the groove to the first sheet, exactly as
         wide as the groove between two sheets and as the frame around them,
         and the first button's top edge lands on the sheet's. -->
    <nav
        :aria-label="t('rail.navigation')"
        data-rail
        data-tour="rail"
        class="flex h-full w-12 shrink-0 flex-col items-center gap-1 bg-sidebar p-1.5"
    >
        <!-- Top group: brand mark (→ default page) + open-agent + history -->
        <SidebarRailButton :tooltip="t('rail.home')" class="mb-1" @click="router.push({ name: 'home' })">
            <img src="/favicon.svg" alt="" class="size-7" />
        </SidebarRailButton>
        <!-- The group the page reads in — only where there is another. -->
        <GroupSwitcher v-if="canSwitchGroup(auth.user)" />
        <!-- Open the agent column — while it is closed, or while off the
             workbench (e.g. the comparison view), to get back to it. -->
        <SidebarRailButton
            v-if="!onWorkbench || !workbench.columns.agent.open"
            data-tour="rail.agent"
            :tooltip="t('rail.openAgent')"
            @click="openAgent"
        >
            <AgentMark />
        </SidebarRailButton>
        <!-- Chat history is a signed-in feature — the button only appears then. -->
        <SidebarRailButton
            v-if="auth.isAuthenticated"
            data-tour="rail.history"
            :tooltip="t('chatHistory.title')"
            @click="historyDialogOpen = true"
        >
            <MessagesSquare />
        </SidebarRailButton>
        <!-- The comparison tool (2026-12-14): two data states of the group
             side by side. A group's, not the machine's: its admins always,
             its members once the admins opened it (`canCompare`), the global
             admin everywhere — so it stands with the agent and the history,
             not in a section only admins see. One button for the whole tool:
             for the global admin the question catalogues and the methods are
             working modes of it (the tabs in its headers), so all of its
             routes light the same lamp. -->
        <SidebarRailButton
            v-if="showComparison"
            data-rail-compare
            :tooltip="t('rail.comparison')"
            :active="onComparison"
            @click="router.push({ name: 'compare' })"
        >
            <SplitSquareHorizontal />
        </SidebarRailButton>
        <!-- The group's section. A slim divider, inset from the rail edges,
             before each section that follows. -->
        <div v-if="showGroupSection" class="my-1 h-px w-6 shrink-0 bg-seam" data-rail-section="group" />

        <!-- The group's projects, its members on a tab of the same page: one
             entry for both (2026-10-15), like a group page that holds its
             projects. -->
        <SidebarRailButton
            v-if="showGroupSection"
            :tooltip="t('projects.title')"
            :active="route.name === 'projects'"
            @click="router.push({ name: 'projects' })"
        >
            <FolderTree />
        </SidebarRailButton>

        <!-- The analysis pipeline — the graph the corpus is analysed with, and
             the live view of it running. ONE button for both, carrying the
             state as a dot.
             There were two, and the second appeared only while a run was open.
             A control that comes and goes cannot be aimed at: it is not where
             it was last time, and its absence looks like the feature is gone
             rather than idle. The state it was carrying is a property of this
             page, so it belongs ON this page's button.
             The group's admins, like both pages it opens: a group analyses
             its holdings with pipelines of its own (2026-10-15). -->
        <SidebarRailButton
            v-if="showGroupSection"
            :tooltip="runsTooltip"
            :active="onPipelines && !onDefaultPipeline"
            @click="router.push({ name: 'admin-pipelines' })"
        >
            <span class="relative flex">
                <Workflow class="size-5 shrink-0" />
                <!-- Two colours for two questions. Blue: the machine is moving
                     work. Amber: work is waiting for a PERSON — a review step,
                     which the worker never runs, so nothing about it ever
                     pulses. Amber wins when the machine is idle, because then
                     it is the only thing there is to do; blue wins while it
                     computes, because a queue that has waited an hour can wait
                     for the slice in flight. No dot at all when there is
                     neither: a dot that is always lit says nothing. -->
                <span
                    v-if="runsStatus.computing || runsStatus.open || runsStatus.reviewsPending"
                    class="absolute -top-1 -right-1 flex size-2"
                    aria-hidden="true"
                >
                    <span
                        v-if="runsStatus.computing"
                        class="absolute hidden h-full w-full rounded-full bg-accent-blue opacity-75 motion-safe:inline-flex motion-safe:animate-ping"
                    />
                    <span
                        class="relative inline-flex size-2 rounded-full"
                        :class="!runsStatus.computing && runsStatus.reviewsPending
                            ? 'bg-accent-amber' : 'bg-accent-blue'"
                    />
                </span>
            </span>
        </SidebarRailButton>

        <!-- The global admin's section. -->
        <div v-if="showAdminSection" class="my-1 h-px w-6 shrink-0 bg-seam" data-rail-section="admin" />

        <!-- The accounts and every group: one page with a tab for each. -->
        <SidebarRailButton
            v-if="showAdminSection"
            :tooltip="t('rail.usersAndGroups')"
            :active="ADMIN_PAGES.has(String(route.name))"
            @click="router.push({ name: 'admin-users' })"
        >
            <UsersRound />
        </SidebarRailButton>

        <!-- The default pipeline (2026-10-25): what every group without a
             pipeline of its own analyses with, and what a group that makes
             its own starts from. The editor and the runs page in its scope,
             whichever group one reads in. -->
        <SidebarRailButton
            v-if="showAdminSection"
            :tooltip="t('rail.defaultPipeline')"
            :active="onDefaultPipeline"
            @click="router.push({ name: 'admin-pipelines', query: { scope: 'default' } })"
        >
            <Network />
        </SidebarRailButton>

        <div class="flex-1" />

        <!-- Bottom group: feedback + help + settings + theme + account. The styleguide
             has no button: it stays reachable at /styleguide for whoever
             builds on the interface, but it is not a surface of the tool. -->
        <!-- The way back into a guided tour, above the gear: the tours it
             lists are about the surfaces, and the switch that silences them is
             a setting — so the help stands with the surfaces and links down to
             the setting, not the other way round. -->
        <!-- Feedback from any page (2026-11-24): a dialog over whatever is
             showing, which sends the place along with the words. A megaphone,
             not a speech bubble: the bubble is the agent's sign (AgentMark). -->
        <SidebarRailButton
            data-rail-feedback
            :tooltip="t('feedback.title')"
            @click="feedbackDialogOpen = true"
        >
            <Megaphone />
        </SidebarRailButton>
        <TourMenu @open-settings="emit('openSettings')" />
        <SidebarRailButton
            :tooltip="t('actions.settings')"
            @click="emit('openSettings')"
        >
            <Settings />
        </SidebarRailButton>
        <SidebarRailButton :tooltip="t('theme.toggle')" @click="settings.toggleTheme()">
            <component :is="themeIcon" />
        </SidebarRailButton>
        <SidebarRailButton :tooltip="userTooltip" @click="onUserClick">
            <span
                v-if="auth.isAuthenticated"
                class="flex size-6 shrink-0 items-center justify-center rounded-full border border-current text-xs font-semibold"
            >
                {{ initial }}
            </span>
            <UserRound v-else />
        </SidebarRailButton>

        <AuthDialog v-model:open="authDialogOpen" />
        <AccountDialog v-model:open="accountDialogOpen" />
        <ChatHistoryDialog v-model:open="historyDialogOpen" />
        <FeedbackDialog v-model:open="feedbackDialogOpen" />
    </nav>
</template>
