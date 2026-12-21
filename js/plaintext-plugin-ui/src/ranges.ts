/**
 * Asking the host for a range of a file, and taking only that.
 *
 * The host serves ranges (`/api/content/{id}` answers `206` with
 * `Content-Range`), and a ranged read is asked of the store as a range. It can
 * only do so where it knows the file's size; where it does not, it answers
 * `200` with the whole file — and a reader that then awaited the whole body
 * would hold four hundred megabytes to show forty lines. So a `200` is read
 * as a stream up to the end of the range and let go there.
 */
import { rangeHeader, sizeOf } from "./items";

/** A range that did not arrive: the host's status, or 0 for silence. */
export class LoadFailure extends Error {
    readonly status: number;

    constructor(status: number) {
        super(status ? `the host answered ${status}` : "no answer in time");
        this.status = status;
    }
}

/** How long a range may take to arrive before the reader stops waiting. */
export const STALL_MS = 30_000;

export interface Got {
    bytes: Uint8Array;
    /** The size of the whole file, where the answer says it. */
    size: number | null;
}

function joined(parts: readonly Uint8Array[], total: number): Uint8Array {
    const out = new Uint8Array(total);
    let at = 0;
    for (const part of parts) {
        out.set(part, at);
        at += part.length;
    }
    return out;
}

/** Bytes `[start, end)` of the file at `url`. */
export async function fetchRange(url: string, start: number, end: number,
                                 stallMs = STALL_MS): Promise<Got> {
    const control = new AbortController();
    const timer = setTimeout(() => control.abort(), stallMs);
    try {
        const res = await fetch(url, {
            credentials: "same-origin",
            headers: { Range: rangeHeader(start, end) },
            signal: control.signal,
        });
        // Asked past the end: nothing there, and the file is that long.
        if (res.status === 416) return { bytes: new Uint8Array(0), size: start };
        if (!res.ok) throw new LoadFailure(res.status);
        if (res.status === 206) {
            return { bytes: new Uint8Array(await res.arrayBuffer()),
                     size: sizeOf(res.headers.get("Content-Range")) };
        }
        return await prefix(res, start, end);
    } catch (e) {
        if (e instanceof LoadFailure) throw e;
        throw new LoadFailure(0);
    } finally {
        clearTimeout(timer);
    }
}

/** The range out of a whole-file answer, read no further than its end. */
async function prefix(res: Response, start: number, end: number): Promise<Got> {
    const announced = Number(res.headers.get("Content-Length")) || null;
    if (!res.body) {
        const all = new Uint8Array(await res.arrayBuffer());
        return { bytes: all.slice(start, end), size: all.length };
    }
    const reader = res.body.getReader();
    const parts: Uint8Array[] = [];
    let got = 0;
    let finished = false;
    while (got < end) {
        const { done, value } = await reader.read();
        if (done) {
            finished = true;
            break;
        }
        parts.push(value);
        got += value.length;
    }
    if (!finished) void reader.cancel().catch(() => undefined);
    const all = joined(parts, got);
    return { bytes: all.slice(Math.min(start, got), Math.min(end, got)),
             size: finished ? got : announced };
}
