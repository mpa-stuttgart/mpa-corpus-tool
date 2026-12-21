import { computed, type Ref } from "vue";
import type { PluginCitation, PluginFocus, PluginPosition,
              ViewerContext, ViewerFile } from "@mpa/plugin-sdk";
import { addComposerQuote } from "@/composables/useComposer";
import type { ItemAddress } from "@/lib/citations";
import { setQuoteDragData } from "@/lib/dragQuote";
import type { Quote } from "@/lib/quotes";
import { usePluginsStore } from "@/stores/plugins";

/**
 * What ONE mount of a contributed viewer is told, assembled here.
 *
 * The plugin host beside this ({@link makePluginHost}) is built once per plugin
 * and says nothing about where its viewer ends up. This is the other half, and
 * it is per mount, because the surfaces a viewer opens on are not the same
 * surface: the workbench column has a chat to quote into, a header that names
 * the open passage and a notion of which column the keyboard belongs to; the
 * admin document preview has none of the three.
 *
 * That distinction is why `focus`, `showing` and `cite` came off `PluginHost`.
 * There they were wired to the workbench whoever was asking, so a viewer in the
 * admin preview reported its scroll position into a header that was not on
 * screen, and offered to quote into a composer nobody could see.
 */

/** What the host knows about the open file, narrowed to what a viewer needs.
 *  Deliberately not the tree's own node: that shape is the host's and changes
 *  with the host, and a plugin written against it would break on a refactor it
 *  cannot see. */
export function viewerFile(file: {
    id: number;
    name: string;
    filename?: string | null;
    content_type?: string | null;
    content_version?: number | null;
}): ViewerFile {
    return {
        id: file.id,
        version: file.content_version ?? undefined,
        // The stored filename where there is one — it is what a citation has
        // always named and what a download should be called.
        name: file.filename || file.name,
        mediaType: file.content_type ?? "application/octet-stream",
    };
}

export interface ViewerSurface {
    /** Where the host wants the viewer, and what to paint. */
    focus: Readonly<Ref<PluginFocus | undefined>>;
    /** Whether keyboard input belongs to this mount. */
    active: Readonly<Ref<boolean>>;
    /** Where the viewer's report of its position goes. A surface with no
     *  header for it passes nothing and the reports are dropped — which is the
     *  honest arrangement, rather than a viewer believing it is heard. */
    showing?: (at: PluginPosition | undefined) => void;
    /** Whether there is a composer to quote into. */
    quotable: boolean;
}

/**
 * The quote behind a citation — the one place a viewer's answer becomes a
 * passage of ours, whether it was handed over by a click or by a drag.
 *
 * The address is kept WHOLE. It used to be reduced to a filename and a page
 * number, which is the shape of one kind of part: a viewer that cites a sheet
 * or a frame handed over an `itemType` and a `locator` and got back a quote
 * pointing at page `undefined` of its file.
 */
function quoteFrom(citation: PluginCitation, file: ViewerFile): Quote {
    const address: ItemAddress = {
        file_id: citation.fileId ?? file.id,
        file_version: file.version,
        item_type: citation.itemType,
        item_id: citation.itemId,
        locator: citation.locator,
    };
    // Where it sits, in the words of whoever owns the type — the same string
    // the sources list shows for the same place. Only the fallback is a page
    // number, and only for a part that has one.
    const place = usePluginsStore().labelFor(address);
    return {
        kind: "viewer",
        label: place ? `${citation.file}, ${place}` : citation.file,
        file: citation.file,
        place,
        address,
        text: citation.text ?? "",
    };
}

/** Whether this surface takes quotes at all, complaining once where it does
 *  not: a plugin author who ignored `quotable` should find out in development
 *  and not from a person who quoted twenty passages into nowhere. */
function accepts(surface: ViewerSurface, what: string): boolean {
    if (surface.quotable) return true;
    console.warn(`a viewer ${what} on a surface that is not quotable`
        + " — check `view.quotable` before offering it");
    return false;
}

/** The workbench's own answer to all four, for the column that shows a file. */
export function makeViewerContext(file: ViewerFile,
                                  surface: ViewerSurface): ViewerContext {
    return {
        file,
        focus: surface.focus,
        active: surface.active,
        showing(at: PluginPosition | undefined) {
            surface.showing?.(at);
        },
        cite(citation: PluginCitation) {
            // A viewer that offers this where nothing receives it is offering a
            // button that does nothing, so the surface says whether there is
            // anywhere to go — and this refuses rather than dropping it
            // silently, because a plugin author who ignored `quotable` should
            // find out in development and not from a person who quoted twenty
            // passages into nowhere.
            if (!accepts(surface, "cited")) return;
            addComposerQuote(quoteFrom(citation, file));
        },
        dragQuote(event: DragEvent, citation: PluginCitation) {
            // Same gate as `cite`, same reason: where there is no composer,
            // there is nothing for a drop to land in either.
            if (!accepts(surface, "started a quote drag")) return;
            setQuoteDragData(event, quoteFrom(citation, file));
        },
        quotable: surface.quotable,
    };
}

/**
 * A surface a viewer is SHOWN on rather than worked in: the admin preview, the
 * evidence overlay, a panel beside a list.
 *
 * It hears nothing back and takes no quotes, and saying so is the point — a
 * viewer that offered "quote this" here would be offering a button that does
 * nothing. It may still say where to go: an overlay opened from a citation is
 * opened AT a passage, with the terms behind that citation painted, and that is
 * the whole reason for opening it. Reading is not the same as working in it.
 */
export function quietSurface(
    focus?: Readonly<Ref<PluginFocus | undefined>>,
): ViewerSurface {
    return {
        focus: focus ?? computed(() => undefined),
        // Never: something else owns the keyboard on a surface like this — the
        // list behind the overlay, the form beside the panel.
        active: computed(() => false),
        quotable: false,
    };
}
