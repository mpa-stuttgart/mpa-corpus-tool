/**
 * What a picture of this plugin is, once it has come back over the host's API.
 *
 * Pure on purpose, and tested: everything here decides what a person reads or
 * what the browser fetches, and neither wants a mounted component to be
 * checked.
 */

/** One item of this plugin's own content type, as `GET /api/files/{id}/items`
 *  serves it.
 *
 *  `locator` is absent by design and not merely empty: this item IS the file,
 *  so there is no address WITHIN anything. Every other viewer in the platform
 *  reads a locator; this one is the case that proves a viewer does not have
 *  to. */
export interface PictureItem {
    id: number;
    type: string;
    ordinal: number;
    /** Whether the plugin can draw this item. False while the plugin is down,
     *  and then the description is all there is — which is a real thing to
     *  show rather than a broken image icon. */
    media?: boolean;
    /** The projected STATEMENT OF RECORD: what the platform's own
     *  `vision.describe` (and whatever refined it) said about this picture.
     *  Fetched with `?text=1`, empty until the analysis has run. */
    text?: string;
}

/** The media type a file is divided into a DRAWING for rather than a picture:
 *  its labels are letters, so its item carries them as text
 *  (`mpa_image_plugin.svg`). A compressed `.svgz` is recorded under the same
 *  type. */
export const DRAWING_MEDIA_TYPE = "image/svg+xml";

/** Which of this plugin's item types a file of `mediaType` was divided into,
 *  namespaced by the id the deployment registered the plugin under. */
export function itemTypeOf(mediaType: string, pluginId: string): string {
    const kind = mediaType.split(";")[0].trim().toLowerCase();
    return `${pluginId}/${kind === DRAWING_MEDIA_TYPE ? "drawing" : "picture"}`;
}

/** Whether an item type is one of this plugin's drawings. */
export function isDrawing(itemType: string): boolean {
    return itemType.endsWith("/drawing");
}

/** The longest edges the zoom steps through. Coarse on purpose: every step is
 *  a fresh render on the plugin's side, so a continuous zoom would be a request
 *  per pixel. */
export const SIZES = [640, 1024, 1600, 2400] as const;

export const DEFAULT_ZOOM = 1;

export function clampZoom(step: number): number {
    return Math.min(Math.max(step, 0), SIZES.length - 1);
}

/** Where the parts of a file are, asked for by type: this viewer wants ITS
 *  pictures and gets nothing when another plugin read the file, which is the
 *  honest answer rather than somebody else's items drawn as ours.
 *
 *  `text=1` because the description IS the content here. A page viewer asks
 *  without it — a 200-page report's text is a megabyte and the pictures are
 *  the point; a picture's text is one paragraph and is the only thing on the
 *  card besides the picture itself. */
export function itemsUrl(fileId: number, type: string): string {
    return `/api/files/${fileId}/items?type=${encodeURIComponent(type)}&text=1`;
}

/** The picture, addressed by the host and drawn by the plugin. The host's
 *  address carries the file's generation, which is what makes it cacheable and
 *  what makes a request for replaced bytes fail instead of quietly rendering
 *  whatever is there now. */
export function mediaUrl(item: Pick<PictureItem, "id" | "type">,
                         maxPx: number): string {
    return `/api/items/${item.type}/${item.id}/media?max_px=${maxPx}`;
}

/**
 * How a citation into one of our pictures reads: nothing.
 *
 * Returning undefined is a decision, not a gap. A label names a PLACE WITHIN a
 * file — "S. 12", "Blatt Zugversuch" — and there is no place within a
 * photograph. The host then shows the file alone, which is exactly right and
 * is what the manifest also says by declaring no `label` template. A viewer
 * that answered "Bild 1" here would be inventing an ordinal the corpus does
 * not have, in a citation somebody is going to check.
 */
export function pictureLabel(): string | undefined {
    return undefined;
}

/** The first sentence of a description, for the card under a picture. The rest
 *  is in the tooltip: a Schliffbild's description runs to three sentences and
 *  a grid of cards that each show three sentences is a grid of text. */
export function summarise(text: string | undefined, limit = 140): string {
    const clean = (text ?? "").replace(/\s+/g, " ").trim();
    if (clean.length <= limit) return clean;
    return `${clean.slice(0, limit).replace(/\s+\S*$/, "")}…`;
}

