/**
 * The wordcount plugin's browser module — plain ESM, no build step.
 *
 * Hand-written on purpose. A bundled example would prove that a bundler can be
 * configured; this proves the thing that actually matters, which is that a file
 * the host never compiled can `import { h } from "vue"` and get the host's Vue.
 * The page's import map resolves that specifier to the application's own
 * runtime entry, so the component below is created by the same Vue that created
 * the application — which is what makes `inject`, reactivity and the theme work
 * at all.
 *
 * A real plugin builds with vite and marks `SHARED_EXTERNALS` external. The
 * output is this: bare imports the browser resolves.
 */
import { computed, h, onMounted, ref, watch } from "vue";

/** German is what the corpus is in; the host tells us which one the page is in
 *  and a plugin brings its own catalogue rather than reaching into the host's. */
const TEXT = {
    de: { loading: "Wird geladen …", failed: "Datei nicht lesbar",
          empty: "Keine Absätze", words: "Wörter", cite: "Zitieren",
          total: "{n} Absätze" },
    "en-US": { loading: "Loading …", failed: "File not readable",
               empty: "No paragraphs", words: "words", cite: "Quote",
               total: "{n} paragraphs" },
};

export function register(host) {
    const t = (key) => (TEXT[host.locale.value] ?? TEXT.de)[key] ?? key;

    const ParagraphView = {
        name: "WordcountParagraphs",
        // One prop, and it is about this MOUNT: the file, where the host
        // would like the viewer, what to paint, whether it owns the keyboard,
        // and whether there is anywhere to quote into. The same component is
        // drawn on the workbench, which has a chat and a header, and in the
        // admin preview, which has neither — so a viewer that assumed one of
        // them would be reporting into the void half the time.
        props: { view: { type: Object, required: true } },
        setup(props) {
            const state = ref("loading");
            const paragraphs = ref([]);

            async function load() {
                state.value = "loading";
                try {
                    // The one door to a byte. Same address for the browser, for
                    // this viewer and for the plugin's own analysis — and the
                    // one place where access to the corpus is decided.
                    const res = await fetch(host.contentUrl(props.view.file.id,
                        { version: props.view.file.version }));
                    if (!res.ok) throw new Error(`HTTP ${res.status}`);
                    const text = await res.text();
                    paragraphs.value = text
                        .split("\n\n")
                        .map((part) => part.trim())
                        .filter(Boolean);
                    state.value = "ready";
                } catch {
                    state.value = "failed";
                }
            }

            onMounted(load);
            watch(() => props.view.file.id, load);

            const summary = computed(() =>
                t("total").replace("{n}", String(paragraphs.value.length)));

            return () => {
                if (state.value === "loading")
                    return h("p", { class: "wc-note" }, t("loading"));
                if (state.value === "failed")
                    return h("p", { class: "wc-note wc-failed" }, t("failed"));
                if (!paragraphs.value.length)
                    return h("p", { class: "wc-note" }, t("empty"));
                return h("div", { class: "wc-root" }, [
                    h("p", { class: "wc-note" }, summary.value),
                    ...paragraphs.value.map((text, index) =>
                        h("div", { class: "wc-para", key: index }, [
                            h("p", { class: "wc-text" }, text),
                            h("div", { class: "wc-meta" }, [
                                h("span", `${text.split(/\s+/).length} ${t("words")}`),
                                h("button", {
                                    class: "wc-cite",
                                    // The viewer found the passage, so the
                                    // viewer is what can say where it was —
                                    // including the locator, whose shape only
                                    // this plugin's content type declares.
                                    onClick: () => props.view.cite({
                                        fileId: props.view.file.id,
                                        file: props.view.file.name,
                                        itemType: `${host.plugin.id}/paragraph`,
                                        locator: { index },
                                        text,
                                    }),
                                }, t("cite")),
                            ]),
                        ])),
                ]);
            };
        },
    };

    return {
        viewers: [{
            contentTypes: ["text/plain", `${host.plugin.id}/paragraph`],
            name: { de: "Absätze", "en-US": "Paragraphs" },
            component: ParagraphView,
        }],
    };
}
