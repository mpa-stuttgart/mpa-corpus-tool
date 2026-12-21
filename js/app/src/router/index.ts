import { createRouter, createWebHistory } from "vue-router";
import { PipelineEditorView, RunsView } from "@mpa/corpus-pipeline-editor";
import WorkbenchColumns from "@/components/workbench/WorkbenchColumns.vue";
import { administersCurrentGroup, canCompare, useAuthStore } from "@/stores/auth";
import { isStaleBundleError, recoverFromStaleBundle } from "@/lib/staleBundle";
import { comparisonElsewhere } from "@/lib/comparisonElsewhere";

/** The signed-in user, after a pending session check on a cold load. */
async function signedInUser() {
    const auth = useAuthStore();
    if (!auth.ready) await auth.checkAuth();
    return auth.user;
}

/** Admin-only: gated on the SERVER admin flag (is_admin). */
async function adminOnly() {
    if (!(await signedInUser())?.isAdmin) return { name: "home" };
}

/** For the admins of the group one reads in (and the global admin). */
async function groupAdminOnly() {
    if (!administersCurrentGroup(await signedInUser())) return { name: "home" };
}

/** Whoever may compare in the group one reads in (2026-12-14): its admins,
 *  its members once the admins opened it, the global admin. */
async function comparerOnly() {
    if (!canCompare(await signedInUser())) return { name: "home" };
}

/**
 * App routes. The sidebar rail is a persistent shell (see {@link Workbench});
 * only the region to its right is routed.
 *
 * - `home`, `agent` and `chat` share {@link WorkbenchColumns} (the 1–3 column
 *   research view), so switching between them never remounts it — `/agent` opens
 *   the (empty) agent column for a fresh research, `/chat/:id` loads that stored
 *   thread into it, and both the open agent column and an active chat write
 *   themselves back into the URL (two-way sync lives in the component). `/agent`
 *   is therefore a direct link to the agent, `/chat/:id` reopens a conversation.
 * - `compare` is the comparison tool, lazily loaded. Its direct comparison is
 *   a group's (`canCompare`, 2026-12-14); its question catalogues and its
 *   methods report stay the global admin's.
 */
export const router = createRouter({
    history: createWebHistory(import.meta.env.BASE_URL),
    routes: [
        // `corpus`: the page reads in the group one reads in, and somebody in
        // no group gets the notice instead (lib/noGroup, 2026-11-06).
        { path: "/", name: "home", component: WorkbenchColumns, meta: { corpus: true } },
        { path: "/agent", name: "agent", component: WorkbenchColumns, meta: { corpus: true } },
        { path: "/chat/:id", name: "chat", component: WorkbenchColumns, meta: { corpus: true } },
        {
            path: "/compare",
            name: "compare",
            component: () => import("@/components/agent/ComparisonView.vue"),
            beforeEnter: async () => {
                // A deploy can place the comparison on another instance
                // (lib/comparisonElsewhere). Then this entry goes there before
                // any check here: the other instance asks its own. A stored
                // comparison (`/compare/:id`) stays on this instance.
                const elsewhere = comparisonElsewhere();
                if (elsewhere) {
                    window.location.assign(elsewhere);
                    return false;
                }
                // A group's admins, its members once opened to them.
                return comparerOnly();
            },
        },
        {
            // The catalog side of the comparison tool: question catalogs
            // answered overnight by full agent runs per configuration, then
            // reviewed and ranked. The global admin's: a catalogue run spends
            // the shared model services overnight, whichever group asks.
            path: "/compare/catalogs",
            name: "compare-catalogs",
            component: () => import("@/components/eval/EvalView.vue"),
            beforeEnter: adminOnly,
        },
        {
            // The comparison-run planner: the run as a configurable picture —
            // catalog, answering columns, judge, acceptance. Declared before
            // :runId so the static segment wins.
            path: "/compare/catalogs/plan",
            name: "compare-catalog-plan",
            component: () => import("@/components/eval/EvalPlanView.vue"),
            beforeEnter: adminOnly,
        },
        {
            path: "/compare/catalogs/:runId",
            name: "compare-catalog-run",
            component: () => import("@/components/eval/EvalView.vue"),
            beforeEnter: adminOnly,
        },
        {
            // The methods the answers are retrieved from: per run, whether its
            // vectors are really through and what it is made of, and where
            // two methods differ. The third working mode of the tool; static,
            // so declared before /compare/:id like the catalog routes.
            path: "/compare/methods",
            name: "compare-methods",
            component: () => import("@/components/methods/MethodsView.vue"),
            beforeEnter: adminOnly,
        },
        {
            // A stored comparison of the direct side. Declared after the static
            // /compare/catalogs* segments so those keep winning the match; the
            // view loads the addressed comparison into the store.
            path: "/compare/:id",
            name: "compare-run",
            component: () => import("@/components/agent/ComparisonView.vue"),
            beforeEnter: comparerOnly,
        },
        {
            // The runs page: the operational view of the analysis pipelines —
            // which one is computing, per node how far, how fast, what remains.
            // Admin, like the editor and every route behind it: a run shows
            // prompts, failures and the machinery, which is configuration and
            // not the corpus.
            //
            // WHAT is being watched stands in the path: `/runs/2/7` is
            // pipeline 2 in the version of run 7, and the version is left off
            // where it is the one the page opens on anyway. Where inside it
            // (which step, which result) stays in the query — that is a place
            // in the page, not the thing the link is about.
            path: "/runs/:pipeline(\\d+)?/:run(\\d+)?",
            name: "runs",
            component: RunsView,
            beforeEnter: groupAdminOnly,
        },
        {
            // The corpus: projects, their file trees, and what the analysis has
            // made of each file. The Documents page that used to list the same
            // files flat is gone (2026-08-22) — `/admin/documents` now sends
            // people here, because a bookmark should land somewhere, and this
            // is where what it pointed at lives.
            //
            // Since 2026-10-15 the page of the group one reads in: its projects,
            // and for its admins its members on a second tab — reached from the
            // rail's group section.
            path: "/projects",
            alias: ["/admin/projects", "/admin/documents"],
            name: "projects",
            meta: { corpus: true },
            component: () => import("@/components/projects/ProjectsView.vue"),
            // Every signed-in person (2026-10-14): the server lists only the
            // projects they see, and the page draws only the controls their
            // permission on each allows. Signed out, the shell shows the
            // sign-in card in front of it (lib/sessionGate).
        },
        {
            // Every access group: made, renamed, deleted, staffed. The global
            // admin's, a tab of the users page (2026-10-15); a group's admin
            // keeps its members on the projects page.
            path: "/admin/groups",
            name: "admin-groups",
            component: () => import("@/components/groups/GroupsView.vue"),
            beforeEnter: adminOnly,
        },
        {
            // The analysis pipeline editor: the graph the corpus is analysed
            // with, and the live view of it running. Since 2026-10-15 the
            // pipelines of the group one reads in, for its admins.
            path: "/admin/pipelines/:pipeline(\\d+)?",
            name: "admin-pipelines",
            component: PipelineEditorView,
            beforeEnter: groupAdminOnly,
        },
        {
            // User management (list accounts, grant/revoke admin, delete).
            // Gated on the SERVER admin flag (is_admin), like the documents page.
            path: "/admin/users",
            name: "admin-users",
            component: () => import("@/components/users/UserManagementView.vue"),
            beforeEnter: adminOnly,
        },
        {
            // Feedback from the rail's dialog (2026-11-24): the global
            // admin's, a third tab beside the accounts and the groups.
            path: "/admin/feedback",
            name: "admin-feedback",
            component: () => import("@/components/feedback/FeedbackView.vue"),
            beforeEnter: adminOnly,
        },
        {
            // What the installation sets for every group that sets nothing
            // itself (2026-12-01): the holdings of the standard pipeline and
            // the search rings. The global admin's, the fourth tab.
            path: "/admin/installation",
            name: "admin-installation",
            component: () => import("@/components/installation/InstallationView.vue"),
            beforeEnter: adminOnly,
        },
        {
            // What every group uses, side by side (2026-12-16): storage,
            // tokens and pipeline time. The global admin's, the fifth tab.
            path: "/admin/usage",
            name: "admin-usage",
            component: () => import("@/components/usage/UsageView.vue"),
            beforeEnter: adminOnly,
        },
        // The house styleguide: tokens, measurements, primitives, patterns —
        // the reference for anyone building a new surface here or elsewhere.
        //
        // Shipped, not dev-only: the house style is the reference for reports
        // and interfaces beyond this repo too, so it has to be reachable
        // without a checkout and a dev server. Ungated, like the corpus
        // itself — it documents the interface, it does not expose anything.
        // Lazily loaded, so the chunk only ever costs the people who open it.
        //
        // Its text lives in the catalogues under `styleguide`, in both
        // languages, like every other page that ships.
        {
            path: "/styleguide",
            name: "styleguide",
            // Open without an account (lib/sessionGate): it documents the
            // interface and holds nothing of the corpus.
            meta: { public: true },
            component: () => import("@/components/styleguide/StyleguideView.vue"),
        },
        { path: "/:pathMatch(.*)*", redirect: { name: "home" } },
    ],
});

/**
 * A page that outlived its deployment fetches itself again.
 *
 * Most routes above are lazily loaded, and a deployment gives every chunk a new
 * hashed name. A tab opened before it therefore asks for a file that is gone —
 * and that failure lands where nobody sees it: `import()` rejects, vue-router
 * aborts the navigation, and the control the person pressed does nothing. No
 * error, no page, no second try. Whatever code is already in memory keeps
 * working, which is why this arrives as "the comparison button stopped
 * working" rather than "my tab is stale".
 *
 * The repair is the one thing that can work: load the address again, for real
 * (see {@link recoverFromStaleBundle}). The fresh `index.html` names the chunks
 * that exist, and the person lands on the page they asked for.
 */
router.onError((error, to) => {
    if (!isStaleBundleError(error)) return;
    recoverFromStaleBundle(router.resolve(to.fullPath).href);
});
