/**
 * What a page of this plugin is, once it has come back over the host's API.
 *
 * Pure on purpose, and tested: everything here decides what a person reads
 * ("S. 12") or what the browser fetches (which generation of which page, at
 * which resolution), and neither wants a mounted component to be checked.
 */

/** One item of this plugin's own content type, as `GET /api/files/{id}/items`
 *  serves it. `locator` is OUR shape — the host stored it and never looked
 *  inside, which is why this file is the only place that reads `page_no`. */
export interface PageItem {
    id: number;
    type: string;
    ordinal: number;
    locator?: { page_no?: number } | null;
    /** Whether the plugin can draw this item. False for a page the analysis
     *  recorded but cannot render, and then the caption is all there is. */
    media?: boolean;
}

/** The resolutions the zoom steps through. Coarse on purpose: every step is a
 *  fresh render on the plugin's side, so a continuous zoom would be a request
 *  per pixel. */
export const DPI = [80, 110, 150, 220] as const;

export const DEFAULT_ZOOM = 1;

export function clampZoom(step: number): number {
    return Math.min(Math.max(step, 0), DPI.length - 1);
}

/** Which page this is. The locator is the truth — 1-based, as in the PDF
 *  viewer and in every citation the MPA has ever been handed. `ordinal` is the
 *  fallback for an item written before the locator carried one. */
export function pageNumber(item: Pick<PageItem, "ordinal" | "locator">): number {
    return item.locator?.page_no ?? item.ordinal;
}

/** Where the parts of a file are, asked for by type: this viewer wants ITS
 *  pages and gets nothing when another plugin read the file, which is the
 *  honest answer rather than somebody else's items drawn as ours. */
export function itemsUrl(fileId: number, type: string): string {
    return `/api/files/${fileId}/items?type=${encodeURIComponent(type)}`;
}

/** The picture of a page, addressed by the host and drawn by the plugin. The
 *  host's address carries the file's generation, which is what makes it
 *  cacheable and what makes a request for replaced bytes fail instead of
 *  quietly rendering whatever is there now. */
export function mediaUrl(item: Pick<PageItem, "id" | "type">, dpi: number): string {
    return `/api/items/${item.type}/${item.id}/media?dpi=${dpi}`;
}


/**
 * How a citation into one of our pages reads.
 *
 * Deliberately the same wording as the `label` templates in the manifest
 * (`mpa_pdf_plugin/__init__.py`): the manifest's version is what the MODEL
 * reads in its prompt and what the host falls back to when this module is not
 * loaded, and two spellings of the same page would be a difference nobody can
 * explain to a customer.
 */
export function pageLabel(
    locator: Record<string, unknown> | null | undefined,
    locale = "de",
): string | undefined {
    const page = locator?.page_no;
    if (typeof page !== "number") return undefined;
    return locale === "de" ? `S. ${page}` : `p. ${page}`;
}


// --- One crop, shown enlarged ------------------------------------------------
//
// A crop is not a stored file: it is drawn on demand from the report's bytes, a
// rectangle in PDF points and a DPI (`pdf/figure` is `visual="drawn"`). The
// host's own address for it gets the default, which is sized for a thumbnail in
// a paragraph — right inline, wrong enlarged. Choosing a better number means
// reading the rectangle, and a rectangle lives in a locator whose shape belongs
// to this plugin, so the host cannot and must not.
//
// Pure and tested for the reason everything else in this file is: what comes
// out decides what the browser fetches, and that does not want a mounted
// component to be checked.

/** PDF points per inch — the unit a page rectangle is in. */
export const POINTS_PER_INCH = 72;
/** How wide an enlarged crop should be, in device pixels. Generous, because
 *  the gallery is fullscreen and a soft crop is the failure this is here to
 *  prevent; capped, because the plugin rasterises this on request and a screen
 *  is not a reason to render a poster. */
export const CROP_TARGET_PX = 1600;
export const CROP_MAX_DPI = 400;
export const CROP_MIN_DPI = 72;

/** The rectangle a crop's locator names, in PDF points — undefined for a
 *  locator that carries none, which is an item stored before it did. */
export function cropBox(locator: Record<string, unknown> | null | undefined):
    { width: number; height: number } | undefined {
    const num = (k: string) => {
        const v = locator?.[k];
        return typeof v === "number" && Number.isFinite(v) ? v : undefined;
    };
    const [x0, y0, x1, y1] = [num("x0"), num("y0"), num("x1"), num("y1")];
    if (x0 === undefined || y0 === undefined || x1 === undefined || y1 === undefined) {
        return undefined;
    }
    const width = Math.abs(x1 - x0);
    const height = Math.abs(y1 - y0);
    return width > 0 && height > 0 ? { width, height } : undefined;
}

/** The DPI that makes this crop about {@link CROP_TARGET_PX} wide. Undefined
 *  without a rectangle, and then the host's default stands — which is the
 *  behaviour there was before this existed, not an error. */
export function cropDpi(locator: Record<string, unknown> | null | undefined):
    number | undefined {
    const box = cropBox(locator);
    if (!box) return undefined;
    const wanted = (CROP_TARGET_PX / box.width) * POINTS_PER_INCH;
    return Math.min(CROP_MAX_DPI, Math.max(CROP_MIN_DPI, Math.round(wanted)));
}

/** The host's address for a picture of this crop, at the resolution the crop's
 *  own rectangle asks for. `base` is what the host handed over
 *  (`EmbedItem.mediaUrl`) — composed there, because how an item's picture is
 *  addressed is the host's to change and a plugin spelling out that route is
 *  a plugin that breaks when it moves. */
export function cropUrl(base: string | undefined,
                        locator: Record<string, unknown> | null | undefined,
): string {
    if (!base) return "";
    const dpi = cropDpi(locator);
    if (!dpi) return base;
    return `${base}${base.includes("?") ? "&" : "?"}dpi=${dpi}`;
}

/**
 * The two pictures of one crop: what to paint at once, and what to replace it
 * with once that has loaded.
 *
 * `first` is what the ANSWER already showed — the host's plain address, at the
 * default resolution, sitting in the browser cache from the moment the chat
 * rendered it. `sharp` is the same crop drawn for a fullscreen box, and it is a
 * different URL, so it is a fresh request and a fresh rasterisation: opening
 * the gallery therefore emptied the frame and waited, on a picture that was
 * already on screen a second earlier. Reported as "they need to load again,
 * which takes quite some time".
 *
 * `first` is empty when there is nothing to show early — no base address, or a
 * crop without a rectangle, where the sharp one IS the plain one and swapping
 * would be a second request for the same bytes.
 */
export function cropPictures(base: string | undefined,
                             locator: Record<string, unknown> | null | undefined,
): { first: string; sharp: string } {
    const sharp = cropUrl(base, locator);
    return { first: sharp && sharp !== base ? (base as string) : "", sharp };
}

/** The aspect ratio of a crop as a CSS value, so the gallery can reserve the
 *  box before the bytes arrive instead of jumping when they do. */
export function cropRatio(locator: Record<string, unknown> | null | undefined):
    string | undefined {
    const box = cropBox(locator);
    return box ? `${box.width} / ${box.height}` : undefined;
}
