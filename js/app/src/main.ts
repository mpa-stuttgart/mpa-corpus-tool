import { computed, createApp } from "vue";
import { createPinia } from "pinia";
import { EDITOR_HOST, configure as configureEditor, resultLocation }
    from "@mpa/corpus-pipeline-editor";
import type { EditorFileAddress, EditorItemAddress, EditorResultAddress }
    from "@mpa/corpus-pipeline-editor";
import "@mpa/corpus-pipeline-editor/styles.css";
// KaTeX styles for math in rendered answers (lib/markdown.ts); the fonts ship
// in the bundle, so no request ever leaves the house. copy-tex puts a copied
// formula on the clipboard as its TeX, not as KaTeX's MathML and HTML copies.
import "katex/dist/katex.min.css";
import "katex/contrib/copy-tex";
import "./index.css";
import App from "./App.vue";
import DictationButton from "./components/DictationButton.vue";
import { appendDictation } from "./composables/useSpeechInput";
import { useConfigs } from "./composables/useConfigs";
import { installApiBase } from "./lib/apiBase";
import { useModels } from "./composables/useModels";
import { i18n } from "./i18n";
import { onceSignedIn, watchSessionExpiry } from "./lib/sessionGate";
import { router } from "./router";
import { useAdminStore } from "./stores/admin";
import { administersCurrentGroup, useAuthStore } from "./stores/auth";
import { usePluginsStore } from "./stores/plugins";

// Before anything asks the API: under a path (`MPA_BASE_PATH`) every
// `/api/...` this page and its plugins fetch is placed under the base here.
installApiBase();

const app = createApp(App);
const pinia = createPinia();
app.use(pinia);

/**
 * The pipeline editor is a package (@mpa/corpus-pipeline-editor) and does its
 * own work through the engine's routes. Seven things it cannot know are handed
 * over here — and handed over ONCE, so there is one signed-in user, one event
 * stream and one model catalogue in this application, not a second set inside
 * the editor.
 */
const editorHost = {
    // `isAdmin` is the editor's word for "may steer the machine": since
    // 2026-10-15 the admins of the group one reads in run its pipelines.
    user: computed(() => {
        const user = useAuthStore(pinia).user;
        return user && { ...user, isAdmin: administersCurrentGroup(user) };
    }),
    analysis: {
        status: computed(() => useAdminStore(pinia).status),
        // The callback MUST travel through, or the editor's applyStream never
        // runs and its progress numbers freeze on the initial GET.
        watchAnalysis: (onMessage?: (data: Record<string, unknown>) => void) =>
            useAdminStore(pinia).watchAnalysis(onMessage),
    },
    models: useModels,
    // A run was adopted: the composer's retrieval switch is now stale.
    onDataStateChanged: () => void useConfigs().load(true),
    /**
     * Show one stored result where this application shows runs: the runs view,
     * at the address `resultLocation` spells. The editor exports that view and
     * no route for it, so the route NAME is this application's answer — and the
     * address under it is built by the package, so the page that reads it back
     * and the links into it agree by construction.
     */
    openResult: (result: EditorResultAddress) => {
        void router.push({ name: "runs", ...resultLocation(result) });
    },
    /**
     * Show an item where this application shows a file's division: the
     * projects page, on the analysis tab, with the piece revealed.
     *
     * A one-shot query and not a description of the page: the projects page
     * keeps its project, its file and its tab in its own state and puts none
     * of them in the address, so a `file=` left standing there would describe
     * a page that has moved on. It reads these three and drops them, the way
     * the runs view treats `?review=1`.
     */
    /**
     * Where a file a run names is opened: the projects page, the file
     * selected in its project — the one-shot query the reader's "open in its
     * project" uses as well. An href, so the runs page opens it beside itself.
     */
    fileLink: (file: EditorFileAddress) => router.resolve({
        name: "projects",
        query: { project: String(file.project_id), file: String(file.file_id) },
    }).href,
    // The microphone of every other prose field, beside a step's prompt.
    dictation: { button: DictationButton, append: appendDictation },
    revealItem: (item: EditorItemAddress) => {
        void router.push({
            name: "projects",
            query: {
                project: String(item.project_id ?? ""),
                file: String(item.file_id),
                item: `${item.item_type}:${item.item_id}`,
            },
        });
    },
};
configureEditor(editorHost);          // for the editor's stores, which cannot inject
app.provide(EDITOR_HOST, editorHost); // for its components

/**
 * The deployment's plugins contribute to this page too — file-type icons and
 * viewers, from modules the host proxies under its own origin
 * (`/api/plugins/{id}/ui.js`). Started once somebody is signed in — the
 * inventory is behind the session like every other route (lib/sessionGate) —
 * and deliberately NOT awaited: a plugin that is slow to fetch must not hold
 * up the first paint, and one that is broken must not stop the application
 * from being the thing a person uses to find out about it. Everything that
 * reads the registry treats "not there yet" as "not there", which is also
 * what it looks like without plugins.
 */
const auth = useAuthStore(pinia);
onceSignedIn(auth, () => void usePluginsStore(pinia).load(pinia));

// A session that expires while the page is open brings the sign-in card back.
watchSessionExpiry(auth);

app.use(i18n).use(router).mount("#app");
