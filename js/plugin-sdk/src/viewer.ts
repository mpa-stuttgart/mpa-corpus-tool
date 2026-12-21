/**
 * What one MOUNT of a viewer is handed.
 *
 * The host object beside this one is the plugin's: who is signed in, which
 * language the page is in, how to address a byte. It is built once per plugin
 * and is the same object wherever that plugin draws.
 *
 * This is the other half, and it is per mount, because the same viewer
 * component is opened in places that are not the same place. The research
 * workbench has a chat to quote into, a header that names the open passage and
 * a notion of which column the keyboard belongs to. The admin document preview
 * has none of the three. A viewer that reported its scroll position into a
 * header that is not on screen, or offered "quote this" where nothing receives
 * it, would be reporting into the void — and that is exactly what happened
 * while `focus`, `showing` and `cite` hung off the plugin: they were wired to
 * the workbench, whoever was asking.
 *
 * So: everything about WHO IS ASKING is here, and it arrives as one prop.
 */
import type { Ref } from "vue";
import type { PluginCitation, PluginFocus, PluginPosition } from "./host";

/**
 * The file being shown, as a viewer needs it.
 *
 * Deliberately not the host's own file object. What the tree holds is the
 * host's business and changes with the host; what a viewer needs is an id to
 * ask for bytes with, a generation to pin them to, a name to put in a header
 * and the kind it is. A plugin written against the host's internal shape would
 * break on a refactor it cannot see.
 */
export interface ViewerFile {
    id: number;
    /** Which generation these bytes are. Pass it to `contentUrl` and a request
     *  for bytes that have since been replaced is REFUSED rather than quietly
     *  answered with the new ones. */
    version?: number;
    /** The leaf name, for a header or a download. */
    name: string;
    /** What the file IS — `application/pdf`, `image/tiff`. */
    mediaType: string;
}

export interface ViewerContext {
    /** What to show. */
    file: ViewerFile;

    /**
     * Where the host would like this viewer to be, and what to paint there.
     *
     * Reactive: a second citation into the same open file changes this without
     * the component being remounted, and a viewer that reads it once will look
     * stuck.
     */
    focus: Readonly<Ref<PluginFocus | undefined>>;

    /**
     * Whether this mount is the one keyboard input belongs to.
     *
     * A workbench with three columns has one that is focused, and a reader
     * that grabbed Ctrl+F from wherever the person was actually typing would
     * be worse than not offering it. False is the safe reading: bind nothing.
     */
    active: Readonly<Ref<boolean>>;

    /**
     * Tell the host what is on screen. `undefined` is a real answer — a viewer
     * scrolled between two parts is honestly at neither, and a guess ends up
     * in a citation.
     *
     * Call it when what is shown changes, not per frame: it feeds a header and
     * a composer, and neither wants sixty updates a second.
     */
    showing(at: PluginPosition | undefined): void;

    /** Hand a passage back to whatever is listening — the chat composer
     *  today. The viewer that found the passage is the thing best placed to
     *  say where it was. */
    cite(citation: PluginCitation): void;

    /**
     * The same passage, handed over by DRAGGING it instead of pressing a
     * button. Call it from a `dragstart` over a selection the viewer can
     * locate; the host attaches the passage to the drag, and a drop on a
     * composer arrives as the quote `cite` would have made.
     *
     * It exists because a selection is the one thing in a browser that drags
     * without anyone asking for it, so this gesture happens whether a viewer
     * serves it or not. Unserved, the browser carries `text/plain` and nothing
     * else: the wording arrives, the file and the place it came from do not,
     * and an answer built on it cannot cite it.
     *
     * The host owns what crosses the drag — a viewer states the same citation
     * it would `cite`, and gets the located version written for it. Governed by
     * `quotable` like `cite`: a surface with no composer takes neither.
     */
    dragQuote(event: DragEvent, citation: PluginCitation): void;

    /**
     * Whether there is anywhere for `cite` to go.
     *
     * False on a surface with no chat. A viewer that offers "quote this" where
     * nothing receives it is offering a button that does nothing, which is
     * worse than a viewer that offers less.
     */
    quotable: boolean;
}

/**
 * The props the host passes a contributed viewer component. One object, so a
 * host that learns to tell a viewer something new does not change every
 * plugin's prop list.
 */
export interface ViewerProps {
    view: ViewerContext;
}
