import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchRange, LoadFailure } from "./ranges";

afterEach(() => vi.unstubAllGlobals());

function streaming(chunks: Uint8Array[], onCancel: () => void): ReadableStream<Uint8Array> {
    let i = 0;
    return new ReadableStream({
        pull(controller) {
            if (i < chunks.length) controller.enqueue(chunks[i++]);
            else controller.close();
        },
        cancel: onCancel,
    });
}

describe("asking the host for a range", () => {
    it("takes a 206 as it is and reads the size off it", async () => {
        const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(new Uint8Array([1, 2, 3]), {
            status: 206, headers: { "Content-Range": "bytes 10-12/500" },
        }));
        vi.stubGlobal("fetch", fetch);
        const got = await fetchRange("/api/content/1", 10, 13);
        expect([...got.bytes]).toEqual([1, 2, 3]);
        expect(got.size).toBe(500);
        expect(fetch.mock.calls[0][1]).toMatchObject({ headers: { Range: "bytes=10-12" } });
    });

    it("reads a whole-file answer only up to the range and lets it go there", async () => {
        const cancel = vi.fn();
        const body = streaming([new Uint8Array(8).fill(1), new Uint8Array(8).fill(2),
                                new Uint8Array(8).fill(3)], cancel);
        vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status: 200 })));
        const got = await fetchRange("/api/content/1", 4, 12);
        expect([...got.bytes]).toEqual([1, 1, 1, 1, 2, 2, 2, 2]);
        expect(cancel).toHaveBeenCalled();
    });

    it("says the host's status, and silence as none", async () => {
        vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status: 409 })));
        await expect(fetchRange("/x", 0, 4)).rejects.toMatchObject({ status: 409 });
        vi.stubGlobal("fetch", vi.fn(async () => {
            throw new DOMException("aborted", "AbortError");
        }));
        const failure = await fetchRange("/x", 0, 4).catch((e) => e);
        expect(failure).toBeInstanceOf(LoadFailure);
        expect(failure.status).toBe(0);
    });

    it("answers past the end with nothing", async () => {
        vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status: 416 })));
        const got = await fetchRange("/x", 100, 200);
        expect(got.bytes.length).toBe(0);
    });
});
