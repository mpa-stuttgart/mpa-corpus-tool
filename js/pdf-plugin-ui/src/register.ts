/**
 * The module's one export, called once by the host.
 *
 * Everything a plugin contributes to the interface is decided here, with the
 * host object in hand.
 *
 * The stylesheet is imported here so the build emits it beside the module; the
 * host attaches it by <link> when it loads the plugin.
 */
import "./styles.css";
import { defineComponent, h, provide } from "vue";
import type { PluginContribution, PluginHost, ViewerContext } from "@mpa/plugin-sdk";
import { HOST_KEY } from "./host";
import { pageLabel } from "./items";
import PdfCrop from "./PdfCrop.vue";
import PdfReader from "./PdfReader.vue";

export function register(host: PluginHost): PluginContribution {
    /**
     * The component the host mounts.
     *
     * It exists to do two things the viewer itself should not have to: put the
     * host into the tree, and unpack the one prop the host passes. `view` is
     * per MOUNT — the file, where to go, what to paint, whether this mount owns
     * the keyboard, where a quote goes — because the same component is drawn on
     * the workbench, which has a chat and a header, and in the admin preview,
     * which has neither.
     */
    const viewer = defineComponent({
        name: "PdfPluginReader",
        props: {
            view: { type: Object as () => ViewerContext, required: true },
        },
        setup(props) {
            provide(HOST_KEY, host);
            return () => h(PdfReader, { view: props.view });
        },
    });

    return {
        viewers: [{
            // Two claims.
            //
            // A MEDIA type claims whole files of that kind — this is what makes
            // a report openable at all, and since the host stopped drawing PDFs
            // itself there is nothing underneath it any more.
            //
            // `mpa/page` is a content type in the HOST's namespace and is this
            // plugin's all the same: since 2026-08-24 the engine keeps the
            // table and no longer makes the rows
            // (`content.ContentType.contributed`), and `pdf:extract` is what
            // divides a report into them. The id stays `mpa/` because it is in
            // citations handed out years ago, and an id cannot be renamed —
            // which is exactly why the claim is written out rather than built
            // from `host.plugin.id`: it is not this plugin's namespace to
            // vary, and a second PDF service registered under another id reads
            // the same pages.
            // And `{id}/figure` — the crops, this plugin's since the detection
            // moved here (2026-08-24). Built FROM the plugin id and not
            // written out, which is the opposite of the line above and for the
            // opposite reason: a figure's id is namespaced the ordinary way, so
            // a second service registered as `pdf-neu` owns `pdf-neu/figure`
            // and must not claim `pdf`'s.
            contentTypes: ["application/pdf", "mpa/page",
                           `${host.plugin.id}/figure`],
            name: { de: "PDF-Leser", "en-US": "PDF reader" },
            component: viewer,
            // How a citation into one of OUR pages reads. The host cannot
            // write this line: `page_no` is a field of this plugin's locator,
            // and the host does not read locators.
            label: (item) => pageLabel(item.locator, host.locale.value),
        }],
        // How ONE crop looks when it is shown enlarged and on its own, in an
        // answer in the chat. The host drew that itself, as an `<img>` at
        // whatever resolution the inline thumbnail used — right about a crop
        // being a picture, wrong about the picture: a crop is DRAWN on demand
        // from a rectangle and a DPI, and choosing that DPI means reading the
        // rectangle, which is in a locator whose shape belongs here.
        //
        // Only the crops. `mpa/page` is claimed above as something to READ, in
        // a column, with a search bar and a text layer; a page shown on its own
        // in the middle of an answer is not a thing this plugin offers, and
        // saying so is better than mounting a reader with no room to be one.
        embeds: [{
            contentTypes: [`${host.plugin.id}/figure`],
            component: PdfCrop,
        }],
    };
}
