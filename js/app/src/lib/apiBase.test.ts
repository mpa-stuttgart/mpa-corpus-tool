import { describe, expect, it } from "vitest";
import { apiPath, apiUrl, basePrefix, installApiBase } from "./apiBase";
import { meansSessionGone } from "./sessionGate";

const BASE = "/mpa-corpus/";

describe("an API path under the page's base", () => {
    it("is the identity at the root", () => {
        expect(basePrefix("/")).toBe("");
        expect(apiUrl("/api/content/7", "/")).toBe("/api/content/7");
    });

    it("is placed under the base, once", () => {
        expect(apiUrl("/api/content/7?download=1", BASE))
            .toBe("/mpa-corpus/api/content/7?download=1");
        expect(apiUrl(apiUrl("/api/x", BASE), BASE)).toBe("/mpa-corpus/api/x");
    });

    it("leaves everything else alone", () => {
        for (const other of ["blob:abc", "data:image/png;base64,", "#",
                             "https://elsewhere/api/x", "/apiary", "/assets/a.js"]) {
            expect(apiUrl(other, BASE)).toBe(other);
        }
    });

    it("is read back in the API's own space", () => {
        expect(apiPath("/mpa-corpus/api/chats?q=1", BASE)).toBe("/api/chats");
        expect(apiPath("http://h/mpa-corpus/api/chats", BASE)).toBe("/api/chats");
        expect(apiPath("/api/chats", BASE)).toBe("/api/chats");
    });
});

describe("the fetch wrapper", () => {
    function recorder() {
        const seen: string[] = [];
        const target = {
            fetch: (async (input: RequestInfo | URL) => {
                seen.push(typeof input === "string" ? input
                    : input instanceof URL ? input.href : input.url);
                return new Response("{}");
            }) as typeof fetch,
        };
        return { seen, target };
    }

    it("places strings, URLs and Requests under the base", async () => {
        const { seen, target } = recorder();
        installApiBase(target, BASE);
        await target.fetch("/api/models");
        await target.fetch("/mpa-corpus/api/content/1");
        await target.fetch("blob:x");
        await target.fetch(new Request("http://localhost/api/agent", { method: "POST" }));
        expect(seen).toEqual([
            "/mpa-corpus/api/models",
            "/mpa-corpus/api/content/1",
            "blob:x",
            "http://localhost/mpa-corpus/api/agent",
        ]);
    });

    it("is not installed at the root", () => {
        const { target } = recorder();
        const before = target.fetch;
        installApiBase(target, "/");
        expect(target.fetch).toBe(before);
    });
});

describe("an expired session under a base", () => {
    it("is still recognised", () => {
        expect(meansSessionGone("/mpa-corpus/api/chats", 401, BASE)).toBe(true);
        expect(meansSessionGone("http://h/mpa-corpus/api/chats", 401, BASE)).toBe(true);
        expect(meansSessionGone("/mpa-corpus/api/auth/login", 401, BASE)).toBe(false);
    });
});
