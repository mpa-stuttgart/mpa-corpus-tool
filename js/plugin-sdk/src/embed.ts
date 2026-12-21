/**
 * What one ITEM looks like when it is shown on its own.
 *
 * A viewer draws a FILE, in a column, with a header and a keyboard. This is the
 * other size of the same idea and it had no place in the contract: a single
 * item, enlarged, in the middle of something else — an answer in the chat.
 *
 * The host drew that itself, as an `<img>`, and that was right for exactly as
 * long as the only embeddable thing on the platform was a crop of a PDF page.
 * It is a picture, so a picture element showed it. The moment a plugin
 * contributes something that is a table, a measurement series, a model or a
 * waveform, the host is drawing it with the one element that cannot — and it
 * cannot even know that it is failing, because a type declaring `visual` says
 * the host can OBTAIN a picture, not that a picture is the thing.
 *
 * So whoever owns the type draws it. A plugin that contributes none gets the
 * host's `<img>`, which is still the right answer for a crop.
 */
import type { Component } from "vue";
import type { ItemRef } from "./contribution";

/** One item, as the host hands it to an embed. */
export interface EmbedItem extends ItemRef {
    /**
     * What the corpus says this item IS — the description a vision step wrote,
     * a table's caption. Already on screen beside the embed as its caption, so
     * repeating it is usually wrong; it is here for an embed that wants it as
     * alternative text or as a title.
     */
    caption?: string;
    /**
     * Where the host would fetch a picture of this item
     * (`/api/items/{type}/{id}/media`), when the type says it can be drawn —
     * empty for one that cannot.
     *
     * Given even though a plugin could compose it, because the host is what
     * decides how an item's picture is addressed and a plugin spelling that
     * URL out is a plugin that breaks when the route moves. Add query
     * parameters your own drawer understands (`&dpi=220`) — those are yours.
     */
    mediaUrl?: string;
}

/**
 * A component that shows ONE item, enlarged and on its own.
 *
 * Mounted with a single prop, `item: EmbedItem`, inside a surface that already
 * provides the frame: a backdrop, a caption line, the way back to the source
 * and the keys that move between items. What the component owes is the middle —
 * the thing itself, drawn as large as it is given room for.
 *
 * It must not assume a size. The frame is a flex box and gives it what is
 * left after the bars; `max-height: 100%` on whatever you draw is the whole
 * requirement.
 */
export interface ItemEmbed {
    /** The corpus content types this draws — `pdf/figure`, `sheets/range`. A
     *  MEDIA type is meaningless here: an embed shows a part of a file, not a
     *  file. */
    contentTypes: readonly string[];
    component: Component;
    /** Higher wins when two plugins claim the same type. Ties fall to the
     *  plugin id, so the choice is deterministic rather than whichever module
     *  happened to load first. */
    priority?: number;
}
