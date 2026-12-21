/**
 * The module's one export, called once by the host.
 *
 * Everything this plugin contributes to the interface is decided here, with the
 * host object in hand — which is why every type id is built from
 * `host.plugin.id` and never written out: a deployment may register this plugin
 * under another id, and a literal `office/slide` would then claim somebody
 * else's items.
 *
 * The stylesheet is imported here so the build emits it beside the module; the
 * host attaches it by <link> when it loads the plugin.
 */
import "./styles.css";
import { defineComponent, h, provide } from "vue";
import type { PluginContribution, PluginHost, ViewerContext } from "@mpa/plugin-sdk";
import { HOST_KEY } from "./host";
import { CLAIMED_MEDIA_TYPES, partLabel, partTypes } from "./items";
import OfficeReader from "./OfficeReader.vue";

export function register(host: PluginHost): PluginContribution {
    const types = partTypes(host.plugin.id);

    /**
     * The component the host mounts. It puts the host into the tree and unpacks
     * the one prop the host passes — `view` is per MOUNT, because the same
     * reader is drawn on the workbench (a chat, a header) and in the admin
     * preview (neither).
     */
    const viewer = defineComponent({
        name: "OfficePluginReader",
        props: {
            view: { type: Object as () => ViewerContext, required: true },
        },
        setup(props) {
            provide(HOST_KEY, host);
            return () => h(OfficeReader, { view: props.view, types });
        },
    });

    return {
        viewers: [{
            // The formats as whole files (three, a macro-enabled Word file
            // and the three 97–2003 formats), and every type a citation can
            // point into: the parts and
            // the pictures on them. A citation of a figure opens the slide or
            // the section it is on.
            contentTypes: [
                ...CLAIMED_MEDIA_TYPES,
                types.section, types.slide, types.sheet,
                types.sectionFigure, types.slideFigure,
            ],
            name: { de: "Office-Leser", "en-US": "Office reader" },
            component: viewer,
            // How a citation into one of our items reads. The host cannot write
            // this line: the fields are this plugin's locator, and the host
            // does not read locators.
            label: (item) => partLabel(item.type, item.locator, types, host.locale.value),
        }],
        // No `embeds`: a figure shown on its own in an answer is a picture,
        // and the host draws a type nobody claims as exactly that.
    };
}
