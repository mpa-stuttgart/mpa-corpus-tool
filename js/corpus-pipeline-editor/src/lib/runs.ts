/**
 * Pure helpers and types for the runs page (`/runs`). Kept out of the
 * component so they can be unit-tested — the test setup has no DOM.
 */
import type { EditorHost } from "../host";
import { apiUrl } from "./apiUrl";

// The module is split along its seams; every name is still imported from here.
export * from "./runModel";
export * from "./runSteps";
export * from "./runSlots";
export * from "./runGraph";

/**
 * The file a failed item sits in, for a look with one's own eyes — at the page
 * where there is one, in the browser's own viewer.
 *
 * By file id, through the one door to a byte. It used to build
 * `/api/pdf?file=<name>`, which was two assumptions: that the thing is a PDF,
 * and that a name identifies a file. Neither holds — a step can fail on a
 * picture or a spreadsheet, and a tree of projects may hold one name twice.
 * `rendition=searchable` asks for the readable copy of a scan and is answered
 * with the file itself where nobody made one.
 *
 * Returns null for an item whose file is not known, so a caller renders no link
 * rather than one that goes nowhere.
 */
/**
 * The link that opens a file a run names: in its project, where the host has
 * an address for that (`EditorHost.fileLink`), else the raw content door.
 * Null only where there is no file at all.
 */
export function openFileHref(host: { fileLink?: EditorHost["fileLink"] },
                             fileId?: number | null,
                             projectId?: number | null): string | null {
    if (fileId == null) return null;
    if (projectId != null && host.fileLink) {
        const there = host.fileLink({ file_id: fileId, project_id: projectId });
        if (there) return there;
    }
    return fileHref(fileId);
}

export function fileHref(fileId?: number | null): string | null {
    if (fileId == null) return null;
    // No `#page=` any more (2026-08-25). The anchor was a PDF convention, and
    // composing it meant this surface knew a part of a file is a page — it
    // took a number the host had read out of somebody else's locator. What a
    // place is CALLED now travels rendered (`place`); where a viewer lands is
    // the viewer's, from the item's own address.
    return apiUrl(`/api/content/${fileId}?rendition=searchable`);
}

/**
 * Is the step stuck on THIS item?
 *
 * Measured against the step's own pace rather than against a fixed number: a
 * figure description takes seconds, an OCR pass over a scanned report takes
 * minutes, and calling either "hanging" at thirty seconds would be nonsense.
 * Four times the measured per-item time, and never before a grace period —
 * without a rate there is nothing to compare against, so only the grace period
 * applies.
 */
export const HANG_GRACE_S = 120;

export function itemHangs(sinceS: number, ratePerMin: number | null): boolean {
    if (!Number.isFinite(sinceS) || sinceS < HANG_GRACE_S) return false;
    if (!ratePerMin || ratePerMin <= 0) return true;
    return sinceS > Math.max(HANG_GRACE_S, (60 / ratePerMin) * 4);
}
