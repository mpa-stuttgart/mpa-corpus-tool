/**
 * The module's one export, called once by the host.
 *
 * Everything a plugin contributes to the interface is decided here, with the
 * host object in hand — which is why the picture type is built from
 * `host.plugin.id` and never written out: a deployment may register this
 * plugin under another id (a second image service, a staging one), and a
 * literal `image/picture` would then claim somebody else's items.
 *
 * The stylesheet is imported here so the build emits it beside the module; the
 * host attaches it by <link> when it loads the plugin.
 */
import "./styles.css";
import { defineComponent, h, provide } from "vue";
import type { PluginContribution, PluginHost, ViewerContext } from "@mpa/plugin-sdk";
import { HOST_KEY } from "./host";
import { itemTypeOf, pictureLabel } from "./items";
import ImagePictures from "./ImagePictures.vue";

/** The media types this plugin's file types cover — the same list its manifest
 *  claims, and for the same reason: a viewer that offers itself for a format
 *  the plugin cannot decode is an empty frame with a spinner in it. */
export const MEDIA_TYPES = [
    "image/png", "image/jpeg", "image/tiff", "image/bmp", "image/gif",
    "image/svg+xml",
] as const;

export function register(host: PluginHost): PluginContribution {
    const pictureType = `${host.plugin.id}/picture`;
    const drawingType = `${host.plugin.id}/drawing`;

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
        name: "ImagePluginPictures",
        props: {
            view: { type: Object as () => ViewerContext, required: true },
        },
        setup(props) {
            provide(HOST_KEY, host);
            // Which of our two types this file was divided into follows from
            // what the file IS — an SVG into a drawing, a raster into a
            // picture — the same rule the manifest's file types state.
            return () => h(ImagePictures, {
                view: props.view,
                itemType: itemTypeOf(props.view.file.mediaType, host.plugin.id),
            });
        },
    });

    return {
        viewers: [{
            // The media types claim whole files of those kinds; our own content
            // type claims the parts a citation points into.
            contentTypes: [...MEDIA_TYPES, pictureType, drawingType],
            name: { de: "Bild (Plugin)", "en-US": "Picture (plugin)" },
            component: viewer,
            // Above nothing in particular — unlike the PDF surface, there is no
            // built-in reader for these formats to defer to. A positive
            // priority would still be a claim on files another plugin might
            // read better, so this stays at the default.
            priority: 0,
            // Deliberately answers nothing: a label names a PLACE WITHIN a
            // file, and there is no place within a photograph. See
            // `items.pictureLabel` — the manifest says the same by declaring
            // no label template.
            label: () => pictureLabel(),
        }],
    };
}
