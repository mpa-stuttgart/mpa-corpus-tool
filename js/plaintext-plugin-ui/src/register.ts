/**
 * The module's one export, called once by the host.
 *
 * The section type is built from `host.plugin.id`, never written out: a
 * deployment may register this plugin under another id, and a literal
 * `plaintext/section` would then claim somebody else's items.
 *
 * The stylesheet is imported here so the build emits it beside the module; the
 * host attaches it by <link> when it loads the plugin.
 */
import "./styles.css";
import { defineComponent, h, provide } from "vue";
import type { PluginContribution, PluginHost, ViewerContext } from "@mpa/plugin-sdk";
import { HOST_KEY } from "./host";
import { MEDIA_TYPES, sectionLabel, sectionType } from "./items";
import TextReader from "./TextReader.vue";

export { MEDIA_TYPES };

export function register(host: PluginHost): PluginContribution {
    const section = sectionType(host.plugin.id);

    /** Puts the host into the tree and unpacks the one prop the host passes;
     *  `view` is per mount — the workbench has a chat and a header, the admin
     *  preview has neither. */
    const viewer = defineComponent({
        name: "PlaintextPluginReader",
        props: {
            view: { type: Object as () => ViewerContext, required: true },
        },
        setup(props) {
            provide(HOST_KEY, host);
            return () => h(TextReader, { view: props.view, sectionType: section });
        },
    });

    return {
        viewers: [{
            // The media types claim whole files of those kinds; our own content
            // type claims the parts a citation points into.
            contentTypes: [...MEDIA_TYPES, section],
            name: { de: "Textleser", "en-US": "Text reader" },
            component: viewer,
            priority: 0,
            // The manifest's label template, said again: "Z. 120–158".
            label: (item) => sectionLabel(item.locator, host.locale.value),
        }],
    };
}
